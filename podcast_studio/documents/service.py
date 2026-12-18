"""Document Library ingestion, storage, and hybrid search service."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any

import httpx
import numpy as np

from podcast_studio.core.config import Settings
from podcast_studio.core.security import sanitize_filename, validate_document_extension
from podcast_studio.db.repositories import StudioRepository
from podcast_studio.documents.chunker import chunk_extracted_document
from podcast_studio.documents.loaders import ExtractedBlock, ExtractedDocument, extract_document


class DocumentService:
    """Handles document uploads, extraction, chunking, and retrieval."""

    def __init__(self, settings: Settings, repo: StudioRepository) -> None:
        self.settings = settings
        self.repo = repo

    def save_and_ingest(
        self,
        filename: str,
        raw_bytes: bytes,
        collection_id: str | None = None,
        mime_type: str = "",
    ) -> dict[str, Any]:
        if len(raw_bytes) > self.settings.max_upload_bytes:
            raise ValueError(f"File exceeds {self.settings.max_upload_bytes // (1024*1024)} MB upload limit")
        ext = validate_document_extension(filename)
        safe_name = sanitize_filename(filename)
        doc_id = f"doc_{uuid.uuid4().hex[:10]}"
        doc_dir = self.settings.documents_dir / doc_id
        doc_dir.mkdir(parents=True, exist_ok=True)
        raw_path = doc_dir / safe_name
        raw_path.write_bytes(raw_bytes)
        sha256 = hashlib.sha256(raw_bytes).hexdigest()

        doc = self.repo.insert_document(
            {
                "id": doc_id,
                "collection_id": collection_id or None,
                "filename": safe_name,
                "title": Path(safe_name).stem,
                "mime_type": mime_type,
                "file_ext": ext,
                "file_size": len(raw_bytes),
                "sha256": sha256,
                "file_path": str(raw_path),
                "status": "processing",
            }
        )

        try:
            extracted = extract_document(raw_path)
            if extracted.metadata.get("needs_ocr"):
                extracted = self._run_pdf_ocr_fallback(raw_path, extracted)
            extracted_path = doc_dir / "extracted.json"
            extracted_payload = {
                "title": extracted.title,
                "author": extracted.author,
                "page_count": extracted.page_count,
                "ocr_used": extracted.ocr_used,
                "metadata": extracted.metadata,
                "blocks": [asdict(b) for b in extracted.blocks],
            }
            extracted_path.write_text(json.dumps(extracted_payload, indent=2), encoding="utf-8")

            chunks = chunk_extracted_document(doc_id, extracted)
            self.repo.replace_document_chunks(doc_id, chunks)

            doc = self.repo.update_document(
                doc_id,
                title=extracted.title,
                author=extracted.author,
                page_count=extracted.page_count,
                ocr_used=extracted.ocr_used,
                extracted_json_path=str(extracted_path),
                metadata={**extracted.metadata, "chunk_count": len(chunks)},
                status="ready",
                error_message=None,
            )
            return doc  # type: ignore[return-value]
        except Exception as exc:
            self.repo.update_document(doc_id, status="failed", error_message=str(exc))
            raise

    def _run_pdf_ocr_fallback(self, raw_path: Path, extracted: ExtractedDocument) -> ExtractedDocument:
        """Use RapidOCR inside the Python 3.12 ML worker if a PDF has no selectable text."""
        try:
            port = self.settings.snac_worker_port
            health_url = f"http://127.0.0.1:{port}/health"
            try:
                ok = httpx.get(health_url, timeout=2.0).status_code == 200
            except Exception:
                ok = False
            if not ok:
                subprocess.run(["podman", "rm", "-f", "podcast-ml-worker"], capture_output=True)
                subprocess.run(
                    [
                        "podman",
                        "run",
                        "-d",
                        "--rm",
                        "--userns=keep-id",
                        "--security-opt",
                        "label=disable",
                        "--name",
                        "podcast-ml-worker",
                        "-p",
                        f"127.0.0.1:{port}:8090",
                        "-v",
                        f"{self.settings.data_dir}:/data:rw",
                        "-v",
                        f"{self.settings.models_dir}:/models:rw",
                        self.settings.ml_worker_image,
                    ],
                    check=True,
                    capture_output=True,
                )
                import time

                for _ in range(40):
                    try:
                        if httpx.get(health_url, timeout=1.5).status_code == 200:
                            break
                    except Exception:
                        pass
                    time.sleep(1.0)

            rel = raw_path.resolve().relative_to(self.settings.data_dir.resolve())
            resp = httpx.post(
                f"http://127.0.0.1:{port}/ocr/pdf",
                json={"pdf_path": f"/data/{rel.as_posix()}"},
                timeout=300.0,
            )
            resp.raise_for_status()
            ocr_pages = resp.json().get("ocr_pages", [])
            blocks = [
                ExtractedBlock("text", p["text"], page_number=p["page_number"], section_title=f"Page {p['page_number']} (OCR)")
                for p in ocr_pages
                if p.get("text", "").strip()
            ]
            if blocks:
                return ExtractedDocument(
                    title=extracted.title,
                    author=extracted.author,
                    page_count=extracted.page_count,
                    ocr_used=True,
                    metadata={**extracted.metadata, "needs_ocr": False, "ocr_pages": len(blocks)},
                    blocks=blocks,
                )
        except Exception:
            pass
        return extracted

    def search_chunks(
        self,
        query: str,
        document_ids: list[str] | None = None,
        limit: int = 12,
    ) -> list[dict[str, Any]]:
        """Retrieve relevant chunks via FTS5 BM25 (+ cosine vector similarity when embeddings exist)."""
        # Clean query into safe FTS5 OR tokens
        tokens = re.findall(r"[a-zA-Z0-9]{2,}", query)
        fts_hits: list[dict[str, Any]] = []
        if tokens:
            fts_query = " OR ".join(tokens[:16])
            try:
                fts_hits = self.repo.search_chunks_fts(fts_query, document_ids=document_ids, limit=limit)
            except Exception:
                fts_hits = []

        if fts_hits:
            return fts_hits

        # Fallback: return leading chunks from requested documents so small/broad queries always have source context
        fallback: list[dict[str, Any]] = []
        target_ids = document_ids or [d["id"] for d in self.repo.list_documents()[:5]]
        for did in target_ids:
            fallback.extend(self.repo.get_document_chunks(did)[: max(2, limit // max(1, len(target_ids)))])
        return fallback[:limit]

    @staticmethod
    def cosine_rank(query_vec: list[float], chunks: list[dict[str, Any]], top_k: int = 10) -> list[dict[str, Any]]:
        q = np.array(query_vec, dtype=np.float32)
        q_norm = float(np.linalg.norm(q)) or 1.0
        scored: list[tuple[float, dict[str, Any]]] = []
        for ch in chunks:
            blob = ch.get("embedding_blob")
            if not blob:
                continue
            v = np.frombuffer(blob, dtype=np.float32)
            v_norm = float(np.linalg.norm(v)) or 1.0
            score = float(np.dot(q, v) / (q_norm * v_norm))
            scored.append((score, ch))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [{**ch, "vector_score": sc} for sc, ch in scored[:top_k]]
