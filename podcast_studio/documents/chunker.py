"""Section- and page-aware document chunker."""

from __future__ import annotations

import uuid
from typing import Any

from podcast_studio.documents.loaders import ExtractedDocument


def chunk_extracted_document(
    doc_id: str,
    extracted: ExtractedDocument,
    max_chars: int = 1600,
    overlap_chars: int = 200,
) -> list[dict[str, Any]]:
    """Group extracted blocks into source-attributed chunks."""
    chunks: list[dict[str, Any]] = []
    cur_parts: list[str] = []
    cur_len = 0
    cur_section = ""
    cur_page: int | None = None
    cur_type = "text"

    def flush() -> None:
        nonlocal cur_parts, cur_len
        text = "\n\n".join(cur_parts).strip()
        if not text:
            cur_parts = []
            cur_len = 0
            return
        chunks.append(
            {
                "id": f"chk_{uuid.uuid4().hex[:12]}",
                "document_id": doc_id,
                "chunk_index": len(chunks),
                "section_title": cur_section,
                "page_number": cur_page,
                "chunk_type": cur_type,
                "content": text,
                "token_estimate": max(1, len(text) // 4),
                "metadata": {"doc_title": extracted.title, "author": extracted.author},
            }
        )
        tail = text[-overlap_chars:] if overlap_chars > 0 and len(text) > overlap_chars else ""
        cur_parts = [tail] if tail else []
        cur_len = len(tail)

    for block in extracted.blocks:
        if block.block_type == "heading":
            if cur_len > max_chars // 3:
                flush()
            cur_section = block.section_title or block.content
            if block.page_number is not None:
                cur_page = block.page_number
            continue

        if cur_page is None and block.page_number is not None:
            cur_page = block.page_number

        if block.block_type == "table":
            if cur_parts:
                flush()
            cur_type = "table"
            cur_section = block.section_title or cur_section
            cur_page = block.page_number or cur_page
            cur_parts = [block.content]
            cur_len = len(block.content)
            flush()
            cur_type = "text"
            continue

        if cur_len + len(block.content) > max_chars and cur_parts:
            flush()
        cur_section = block.section_title or cur_section
        cur_page = block.page_number or cur_page
        cur_parts.append(block.content)
        cur_len += len(block.content)

    if cur_parts:
        flush()

    return chunks
