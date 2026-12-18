"""Local multi-format document extraction (PDF, DOCX, TXT, MD, HTML, CSV)."""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup
from docx import Document as DocxDocument
import pdfplumber
from pypdf import PdfReader


@dataclass
class ExtractedBlock:
    block_type: str  # heading | text | table | caption | reference
    content: str
    page_number: int | None = None
    section_title: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ExtractedDocument:
    title: str
    author: str
    page_count: int
    ocr_used: bool
    metadata: dict[str, Any]
    blocks: list[ExtractedBlock]


def _clean_text(text: str) -> str:
    return re.sub(r"[ \t]+", " ", text.replace("\r\n", "\n")).strip()


def extract_pdf(file_path: Path) -> ExtractedDocument:
    reader = PdfReader(str(file_path))
    meta_raw = reader.metadata or {}
    title = str(meta_raw.get("/Title") or file_path.stem).strip() or file_path.stem
    author = str(meta_raw.get("/Author") or "").strip()
    page_count = len(reader.pages)
    blocks: list[ExtractedBlock] = []
    current_section = ""
    non_empty_pages = 0

    with pdfplumber.open(str(file_path)) as pdf:
        for idx, page in enumerate(pdf.pages, start=1):
            txt = _clean_text(page.extract_text() or "")
            if txt:
                non_empty_pages += 1
                for para in re.split(r"\n{2,}", txt):
                    p_clean = para.strip()
                    if not p_clean:
                        continue
                    lines = p_clean.splitlines()
                    if len(lines) == 1 and 3 <= len(lines[0]) <= 90 and not lines[0].endswith("."):
                        current_section = lines[0]
                        blocks.append(ExtractedBlock("heading", p_clean, page_number=idx, section_title=current_section))
                    else:
                        blocks.append(ExtractedBlock("text", p_clean, page_number=idx, section_title=current_section))

            tables = page.extract_tables() or []
            for t_idx, table in enumerate(tables):
                rows = [" | ".join((cell or "").strip() for cell in row) for row in table if row]
                t_text = "\n".join(rows).strip()
                if t_text:
                    blocks.append(
                        ExtractedBlock(
                            "table",
                            t_text,
                            page_number=idx,
                            section_title=current_section,
                            metadata={"table_index": t_idx},
                        )
                    )

    needs_ocr = page_count > 0 and non_empty_pages == 0
    return ExtractedDocument(
        title=title,
        author=author,
        page_count=page_count,
        ocr_used=False,
        metadata={"needs_ocr": needs_ocr, "non_empty_pages": non_empty_pages},
        blocks=blocks,
    )


def extract_docx(file_path: Path) -> ExtractedDocument:
    doc = DocxDocument(str(file_path))
    props = doc.core_properties
    title = (props.title or file_path.stem).strip() or file_path.stem
    author = (props.author or "").strip()
    blocks: list[ExtractedBlock] = []
    current_section = ""

    for para in doc.paragraphs:
        txt = _clean_text(para.text)
        if not txt:
            continue
        style_name = (para.style.name if para.style else "") or ""
        if style_name.lower().startswith("heading"):
            current_section = txt
            blocks.append(ExtractedBlock("heading", txt, section_title=current_section))
        else:
            blocks.append(ExtractedBlock("text", txt, section_title=current_section))

    for t_idx, table in enumerate(doc.tables):
        rows = [" | ".join(cell.text.strip().replace("\n", " ") for cell in row.cells) for row in table.rows]
        t_text = "\n".join(r for r in rows if r.strip())
        if t_text:
            blocks.append(
                ExtractedBlock("table", t_text, section_title=current_section, metadata={"table_index": t_idx})
            )

    return ExtractedDocument(
        title=title,
        author=author,
        page_count=max(1, len(blocks) // 12),
        ocr_used=False,
        metadata={"format": "docx"},
        blocks=blocks,
    )


def extract_markdown_or_text(file_path: Path) -> ExtractedDocument:
    raw = file_path.read_text(encoding="utf-8", errors="replace")
    lines = raw.splitlines()
    title = file_path.stem
    blocks: list[ExtractedBlock] = []
    current_section = ""
    buf: list[str] = []

    def flush_buf() -> None:
        if buf:
            content = "\n".join(buf).strip()
            if content:
                blocks.append(ExtractedBlock("text", content, section_title=current_section))
            buf.clear()

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("#"):
            flush_buf()
            heading = stripped.lstrip("#").strip()
            if title == file_path.stem and stripped.startswith("# "):
                title = heading
            current_section = heading
            blocks.append(ExtractedBlock("heading", heading, section_title=current_section))
        elif not stripped:
            flush_buf()
        else:
            buf.append(line)
    flush_buf()

    return ExtractedDocument(
        title=title,
        author="",
        page_count=1,
        ocr_used=False,
        metadata={"format": file_path.suffix.lower().lstrip(".")},
        blocks=blocks,
    )


def extract_html(file_path: Path) -> ExtractedDocument:
    raw = file_path.read_text(encoding="utf-8", errors="replace")
    soup = BeautifulSoup(raw, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    title = (soup.title.string.strip() if soup.title and soup.title.string else "") or file_path.stem
    blocks: list[ExtractedBlock] = []
    current_section = ""

    for el in soup.find_all(["h1", "h2", "h3", "h4", "p", "li", "table"]):
        if el.name in ("h1", "h2", "h3", "h4"):
            txt = _clean_text(el.get_text(" ", strip=True))
            if txt:
                current_section = txt
                blocks.append(ExtractedBlock("heading", txt, section_title=current_section))
        elif el.name == "table":
            rows = []
            for tr in el.find_all("tr"):
                cells = [_clean_text(c.get_text(" ", strip=True)) for c in tr.find_all(["th", "td"])]
                if any(cells):
                    rows.append(" | ".join(cells))
            if rows:
                blocks.append(ExtractedBlock("table", "\n".join(rows), section_title=current_section))
        else:
            txt = _clean_text(el.get_text(" ", strip=True))
            if txt:
                blocks.append(ExtractedBlock("text", txt, section_title=current_section))

    return ExtractedDocument(
        title=title,
        author="",
        page_count=1,
        ocr_used=False,
        metadata={"format": "html"},
        blocks=blocks,
    )


def extract_csv(file_path: Path) -> ExtractedDocument:
    raw = file_path.read_text(encoding="utf-8", errors="replace")
    reader = csv.reader(io.StringIO(raw))
    rows = list(reader)
    blocks: list[ExtractedBlock] = []
    if rows:
        header = " | ".join(rows[0])
        batch: list[str] = []
        for idx, r in enumerate(rows[1:], start=1):
            batch.append(" | ".join(r))
            if len(batch) >= 25:
                blocks.append(
                    ExtractedBlock(
                        "table",
                        f"Columns: {header}\n" + "\n".join(batch),
                        section_title=f"Rows {idx - len(batch) + 1}-{idx}",
                    )
                )
                batch = []
        if batch:
            blocks.append(
                ExtractedBlock(
                    "table",
                    f"Columns: {header}\n" + "\n".join(batch),
                    section_title=f"Rows {len(rows) - len(batch)}-{len(rows) - 1}",
                )
            )

    return ExtractedDocument(
        title=file_path.stem,
        author="",
        page_count=1,
        ocr_used=False,
        metadata={"format": "csv", "row_count": len(rows)},
        blocks=blocks,
    )


def extract_document(file_path: Path) -> ExtractedDocument:
    ext = file_path.suffix.lower()
    if ext == ".pdf":
        return extract_pdf(file_path)
    if ext == ".docx":
        return extract_docx(file_path)
    if ext in (".txt", ".md", ".markdown"):
        return extract_markdown_or_text(file_path)
    if ext in (".html", ".htm"):
        return extract_html(file_path)
    if ext == ".csv":
        return extract_csv(file_path)
    raise ValueError(f"Unsupported extension: {ext}")
