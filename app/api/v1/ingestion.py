"""Submit and manage tenant-scoped ingestion jobs and documents."""

import base64
import hashlib
import json
import re
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.api_keys import Principal, require_scope
from app.db.session import get_db
from app.models.collection import Collection
from app.models.content import Document, IngestionJob
from app.models.identity import utc_now

router = APIRouter(tags=["ingestion"])
MAX_FILE_BYTES = 10 * 1024 * 1024


class IngestionFile(BaseModel):
    source_id: str = Field(min_length=1, max_length=450)
    filename: str = Field(min_length=1, max_length=200)
    title: str | None = Field(default=None, max_length=200)
    content_base64: str = Field(min_length=1, max_length=14_000_000)
    metadata: dict[str, str] = Field(default_factory=dict, max_length=30)
    fields: dict[str, str] = Field(default_factory=dict)

    @field_validator("filename")
    @classmethod
    def supported_file(cls, value: str) -> str:
        if "." not in value or value.rsplit(".", 1)[-1].lower() not in {"txt", "csv", "pdf", "docx"}:
            raise ValueError("Supported formats are TXT, CSV, PDF and DOCX")
        return value

    @field_validator("content_base64")
    @classmethod
    def valid_content(cls, value: str) -> str:
        try:
            decoded = base64.b64decode(value, validate=True)
        except ValueError as exc:
            raise ValueError("File content must be valid base64") from exc
        if not decoded or len(decoded) > MAX_FILE_BYTES:
            raise ValueError("File must contain between 1 byte and 10 MiB")
        return value

    @field_validator("metadata")
    @classmethod
    def safe_metadata(cls, value: dict[str, str]) -> dict[str, str]:
        if any(not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,63}", key) or len(item) > 512
               for key, item in value.items()):
            raise ValueError("Metadata keys or values are invalid")
        return value


class JobCreate(BaseModel):
    collection_id: UUID
    files: list[IngestionFile] = Field(min_length=1, max_length=100)
    request_id: str | None = Field(default=None, min_length=1, max_length=100)


class JobRead(BaseModel):
    id: UUID
    collection_id: UUID
    status: str
    total_records: int
    processed_records: int
    failed_records: int
    errors: list[dict[str, Any]]


def job_response(job: IngestionJob) -> JobRead:
    return JobRead(**{name: getattr(job, name) for name in JobRead.model_fields})


def get_job(job_id: UUID, tenant_id: UUID, db: Session) -> IngestionJob:
    job = db.scalar(select(IngestionJob).where(
        IngestionJob.id == job_id, IngestionJob.tenant_id == tenant_id
    ))
    if job is None:
        raise HTTPException(status_code=404, detail="Ingestion job not found")
    return job


@router.post("/ingestion/jobs", response_model=JobRead, status_code=status.HTTP_202_ACCEPTED)
def submit_job(
    body: JobCreate,
    principal: Principal = Depends(require_scope("ingestion:write")),
    db: Session = Depends(get_db),
) -> JobRead:
    collection = db.scalar(select(Collection).where(
        Collection.id == body.collection_id, Collection.tenant_id == principal.tenant_id,
        Collection.status == "active",
    ))
    if collection is None:
        raise HTTPException(status_code=404, detail="Collection not found")
    if len({file.source_id for file in body.files}) != len(body.files):
        raise HTTPException(status_code=422, detail="Source IDs must be unique within a job")
    if sum(len(file.content_base64) for file in body.files) > 28_000_000:
        raise HTTPException(status_code=413, detail="Combined files exceed the 20 MiB limit")
    payload = {"files": [file.model_dump() for file in body.files]}
    fingerprint = {**payload, "request_id": body.request_id}
    digest = hashlib.sha256(json.dumps(fingerprint, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    lookup = select(IngestionJob).where(
        IngestionJob.tenant_id == principal.tenant_id,
        IngestionJob.collection_id == collection.id, IngestionJob.request_hash == digest,
    )
    existing = db.scalar(lookup)
    if existing:
        return job_response(existing)
    job = IngestionJob(
        tenant_id=principal.tenant_id, collection_id=collection.id, source="file_upload",
        request_hash=digest, payload=payload, status="queued", total_records=len(body.files),
    )
    db.add(job)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = db.scalar(lookup)
        if existing is None:
            raise
        return job_response(existing)
    return job_response(job)


@router.get("/ingestion/jobs/{job_id}", response_model=JobRead)
def read_job(
    job_id: UUID,
    principal: Principal = Depends(require_scope("ingestion:read")),
    db: Session = Depends(get_db),
) -> JobRead:
    return job_response(get_job(job_id, principal.tenant_id, db))


@router.post("/ingestion/jobs/{job_id}/retry", response_model=JobRead, status_code=202)
def retry_job(
    job_id: UUID,
    principal: Principal = Depends(require_scope("ingestion:write")),
    db: Session = Depends(get_db),
) -> JobRead:
    job = get_job(job_id, principal.tenant_id, db)
    if job.status not in {"failed", "completed_with_errors"} or not job.payload:
        raise HTTPException(status_code=409, detail="Job cannot be retried")
    job.status, job.finished_at = "queued", None
    db.commit()
    return job_response(job)


@router.delete("/collections/{collection_id}/documents/{document_id}", status_code=204)
def delete_document(
    collection_id: UUID,
    document_id: UUID,
    principal: Principal = Depends(require_scope("ingestion:write")),
    db: Session = Depends(get_db),
):
    from app.indexing.opensearch import delete_document_chunks

    document = db.scalar(select(Document).where(
        Document.id == document_id, Document.collection_id == collection_id,
        Document.tenant_id == principal.tenant_id,
    ).with_for_update())
    if document is None:
        raise HTTPException(status_code=404, detail="Document not found")
    document.status, document.updated_at = "deleted", utc_now()
    source_id, version = document.source_id, document.current_version
    db.commit()
    try:
        delete_document_chunks(str(principal.tenant_id), str(collection_id), source_id, version)
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Document hidden; index cleanup needs retry") from exc
