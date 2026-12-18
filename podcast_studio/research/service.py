"""Research & source-attribution engine (Document-Only and Supplementary modes)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from podcast_studio.db.repositories import StudioRepository
from podcast_studio.documents.service import DocumentService


class ResearchService:
    """Builds verifiable source evidence bundles from uploaded documents."""

    def __init__(self, repo: StudioRepository, doc_service: DocumentService) -> None:
        self.repo = repo
        self.doc_service = doc_service

    def build_evidence_bundle(
        self,
        episode: dict[str, Any],
        max_chunks: int = 18,
    ) -> dict[str, Any]:
        doc_ids: list[str] = episode.get("document_ids") or []
        query = " ".join(
            part for part in (episode.get("title", ""), episode.get("topic_prompt", ""), episode.get("script_directions", "")) if part
        ).strip()

        evidence_cards: list[dict[str, Any]] = []
        source_docs: dict[str, dict[str, Any]] = {}
        for did in doc_ids:
            doc = self.repo.get_document(did)
            if doc:
                source_docs[did] = doc

        if doc_ids:
            chunks = self.doc_service.search_chunks(query or episode.get("title", "summary"), document_ids=doc_ids, limit=max_chunks)
            for idx, ch in enumerate(chunks, start=1):
                doc = source_docs.get(ch["document_id"], {})
                evidence_cards.append(
                    {
                        "ref_id": f"S{idx}",
                        "document_id": ch["document_id"],
                        "document_title": doc.get("title", ch.get("metadata", {}).get("doc_title", "Document")),
                        "page_number": ch.get("page_number"),
                        "section": ch.get("section_title", ""),
                        "chunk_type": ch.get("chunk_type", "text"),
                        "excerpt": ch["content"],
                        "claim_type": "documented_fact",
                    }
                )

        bundle = {
            "episode_id": episode["id"],
            "research_mode": episode.get("research_mode", "document_only"),
            "documents": [
                {
                    "id": d["id"],
                    "title": d["title"],
                    "author": d.get("author", ""),
                    "page_count": d.get("page_count", 0),
                }
                for d in source_docs.values()
            ],
            "evidence_cards": evidence_cards,
        }

        out_path = Path(episode["episode_dir"]) / "research" / "research.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(bundle, indent=2), encoding="utf-8")
        return bundle
