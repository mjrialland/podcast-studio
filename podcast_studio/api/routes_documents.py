"""Document Library and Collections API endpoints."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

from podcast_studio.api.deps import StudioContainer, get_container, require_auth

router = APIRouter(prefix="/api/documents", tags=["documents"], dependencies=[Depends(require_auth)])


class CollectionPayload(BaseModel):
    name: str
    description: str = ""


@router.get("/collections")
async def list_collections(studio: StudioContainer = Depends(get_container)) -> dict[str, Any]:
    return {"collections": studio.repo.list_collections()}


@router.post("/collections")
async def create_collection(
    body: CollectionPayload,
    studio: StudioContainer = Depends(get_container),
) -> dict[str, Any]:
    cid = f"col_{uuid.uuid4().hex[:8]}"
    col = studio.repo.upsert_collection(cid, body.name.strip(), body.description.strip())
    return {"collection": col}


@router.delete("/collections/{collection_id}")
async def delete_collection(collection_id: str, studio: StudioContainer = Depends(get_container)) -> dict[str, Any]:
    ok = studio.repo.delete_collection(collection_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Collection not found")
    return {"deleted": True}


@router.get("")
async def list_documents(
    collection_id: str | None = None,
    studio: StudioContainer = Depends(get_container),
) -> dict[str, Any]:
    return {"documents": studio.repo.list_documents(collection_id=collection_id)}


@router.post("/upload")
async def upload_document(
    file: UploadFile = File(...),
    collection_id: str | None = Form(default=None),
    studio: StudioContainer = Depends(get_container),
) -> dict[str, Any]:
    if not file.filename:
        raise HTTPException(status_code=400, detail="Missing filename")
    raw = await file.read()
    try:
        doc = studio.extra["document_service"].save_and_ingest(
            filename=file.filename,
            raw_bytes=raw,
            collection_id=collection_id or None,
            mime_type=file.content_type or "",
        )
        return {"document": doc}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Document ingestion failed: {exc}")


@router.get("/{doc_id}")
async def get_document(doc_id: str, studio: StudioContainer = Depends(get_container)) -> dict[str, Any]:
    doc = studio.repo.get_document(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    chunks = studio.repo.get_document_chunks(doc_id)
    # Strip binary blobs before JSON serialization
    safe_chunks = [{k: v for k, v in c.items() if k != "embedding_blob"} for c in chunks]
    return {"document": doc, "chunks": safe_chunks}


@router.delete("/{doc_id}")
async def delete_document(doc_id: str, studio: StudioContainer = Depends(get_container)) -> dict[str, Any]:
    ok = studio.repo.delete_document(doc_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Document not found")
    return {"deleted": True, "doc_id": doc_id}
