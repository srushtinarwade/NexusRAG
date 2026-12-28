"""Shared file ingestion and PostgreSQL-backed background worker."""

import argparse
import base64
import csv
import hashlib
import io
import json
import logging
import re
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.db.session import get_engine, get_session_factory
from app.models.collection import Collection
from app.models.content import Chunk, Document, DocumentVersion, IngestionJob
from app.models.identity import utc_now

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class NormalizedDocument:
    source_id: str
    title: str
    content: str
    content_hash: str
    metadata: dict[str, Any]
    source_type: str = "file"

    def to_dict(self) -> dict[str, Any]:
        from dataclasses import asdict

        return asdict(self)


def clean_text(value: str) -> str:
    value = value.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    return "\n\n".join(
        re.sub(r"[ \t]+", " ", part).strip()
        for part in re.split(r"\n\s*\n", value)
        if part.strip()
    )


def content_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def parse_file(file: dict[str, Any]) -> list[NormalizedDocument]:
    """Parse one uploaded file. CSV rows become separate documents."""
    filename = file["filename"]
    extension = filename.rsplit(".", 1)[-1].lower()
    data = base64.b64decode(file["content_base64"], validate=True)
    source_id = file["source_id"]
    title = file.get("title") or filename
    metadata = {**file.get("metadata", {}), "filename": filename}

    def document(identifier: str, name: str, content: str, extra: dict) -> NormalizedDocument:
        cleaned = clean_text(content)
        if not cleaned:
            raise ValueError("Empty document")
        return NormalizedDocument(
            identifier, name, cleaned, content_hash(cleaned),
            {**metadata, **extra, "title": name}, extension
        )

    if extension == "csv":
        rows = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
        fields = file.get("fields") or {}
        id_field, text_field = fields.get("id"), fields.get("text")
        title_field = fields.get("title")
        if not id_field or not text_field or not rows.fieldnames:
            raise ValueError("CSV requires id and text field mappings")
        if any(field not in rows.fieldnames for field in (id_field, text_field, title_field) if field):
            raise ValueError("CSV field mapping refers to a missing column")
        documents = []
        seen = set()
        for row in rows:
            row_id = (row.get(id_field) or "").strip()
            if not row_id or row_id in seen:
                raise ValueError("CSV IDs must be present and unique")
            seen.add(row_id)
            identifier = f"{source_id}#{row_id}"
            if len(identifier) > 500:
                raise ValueError("CSV source ID is too long")
            documents.append(document(
                identifier, (row.get(title_field) if title_field else None) or title,
                row.get(text_field) or "", {"row_id": row_id},
            ))
        if not documents:
            raise ValueError("CSV contains no records")
        return documents
    if extension == "txt":
        return [document(source_id, title, data.decode("utf-8-sig"), {})]
    if extension == "pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        pages = [page.extract_text() or "" for page in reader.pages]
        return [document(source_id, title, "\n\n".join(pages), {"page_count": len(pages)})]
    if extension == "docx":
        from docx import Document as WordDocument

        word = WordDocument(io.BytesIO(data))
        parts = [paragraph.text for paragraph in word.paragraphs if paragraph.text.strip()]
        for table in word.tables:
            parts.extend(" | ".join(cell.text for cell in row.cells) for row in table.rows)
        return [document(source_id, title, "\n\n".join(parts), {})]
    raise ValueError("Supported file formats are TXT, CSV, PDF and DOCX")


def split_document(document: NormalizedDocument, config: dict) -> list[str]:
    """Keep paragraphs together where possible and bound every chunk's length."""
    size = int(config.get("max_chars", 1800))
    overlap = int(config.get("overlap_chars", 180))
    if size < 200 or size > 12000 or overlap < 0 or overlap >= size // 2:
        raise ValueError("Invalid chunk size or overlap")
    prefix = f"{document.title[:100]}\n\n"
    available = size - len(prefix)
    overlap = min(overlap, available // 2)
    paragraphs = document.content.split("\n\n")
    chunks, current = [], ""
    for paragraph in paragraphs:
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if len(paragraph) > available:
            if current:
                chunks.append(current)
                current = ""
            start = 0
            while start < len(paragraph):
                end = min(start + available, len(paragraph))
                if end < len(paragraph):
                    boundary = paragraph.rfind(" ", start + available // 2, end)
                    if boundary > start:
                        end = boundary
                chunks.append(paragraph[start:end].strip())
                if end == len(paragraph):
                    break
                start = max(start + 1, end - overlap)
            continue
        candidate = f"{current}\n\n{paragraph}" if current else paragraph
        if len(candidate) > available:
            chunks.append(current)
            current = paragraph
        else:
            current = candidate
    if current:
        chunks.append(current)
    return [prefix + chunk for chunk in chunks]


class EmbeddingProvider(Protocol):
    def encode(self, texts: list[str], batch_size: int) -> list[list[float]]: ...


class SentenceTransformerProvider:
    def __init__(self, model_name: str):
        import torch
        from sentence_transformers import SentenceTransformer

        device = "cuda" if torch.cuda.is_available() else "cpu"
        self.model = SentenceTransformer(model_name, device=device)

    def encode(self, texts: list[str], batch_size: int) -> list[list[float]]:
        return self.model.encode(
            texts, batch_size=batch_size, normalize_embeddings=True, show_progress_bar=False
        ).tolist()


@lru_cache(maxsize=2)
def embedding_provider(model_name: str) -> EmbeddingProvider:
    return SentenceTransformerProvider(model_name)


def index_record(chunk: Chunk, version: int, source_id: str) -> dict:
    return {
        "tenant_id": str(chunk.tenant_id), "collection_id": str(chunk.collection_id),
        "chunk_id": str(chunk.id), "source_id": source_id, "version": version,
        "chunk_index": chunk.chunk_index, "title": chunk.chunk_metadata.get("title", ""),
        "text": chunk.text, "metadata": chunk.chunk_metadata,
    }


def process_document(
    db: Session, collection: Collection, document: NormalizedDocument, batch_size: int,
    prepared: tuple[list[str], list[list[float]]] | None = None,
) -> bool:
    """Store a version and synchronize its chunks. Return True for an unchanged document."""
    from app.indexing.opensearch import index_chunks

    # Serialize writes to the same source on PostgreSQL, including first insertion.
    if db.get_bind().dialect.name == "postgresql":
        lock_key = int.from_bytes(
            hashlib.sha256(f"{collection.id}:{document.source_id}".encode()).digest()[:8],
            "big", signed=True,
        )
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_key})
    existing = db.scalar(select(Document).where(
        Document.tenant_id == collection.tenant_id, Document.collection_id == collection.id,
        Document.source_id == document.source_id,
    ).with_for_update())
    unchanged = bool(
        existing and existing.status == "active" and existing.content_hash == document.content_hash
        and existing.source_metadata == document.metadata
    )
    if unchanged:
        version_number = existing.current_version
        version_id = db.scalar(select(DocumentVersion.id).where(
            DocumentVersion.document_id == existing.id, DocumentVersion.version == version_number
        ))
        chunks = list(db.scalars(select(Chunk).where(Chunk.document_version_id == version_id)).all())
    else:
        texts = prepared[0] if prepared else split_document(document, collection.config.get("chunking", {}))
        if not texts:
            raise ValueError("Document has no searchable text")
        if collection.embedding_dimensions != 768:
            raise ValueError("The current vector column requires 768 dimensions")
        vectors = prepared[1] if prepared else embedding_provider(collection.embedding_model).encode(texts, batch_size)
        if len(vectors) != len(texts) or any(len(vector) != 768 for vector in vectors):
            raise ValueError("Unexpected embedding dimensions")
        version_number = existing.current_version + 1 if existing else 1
        if existing is None:
            existing = Document(
                tenant_id=collection.tenant_id, collection_id=collection.id,
                source_id=document.source_id, source_type=document.source_type,
                content_hash=document.content_hash, current_version=version_number,
                source_metadata=document.metadata, status="active",
            )
            db.add(existing)
            db.flush()
        else:
            existing.content_hash = document.content_hash
            existing.current_version = version_number
            existing.source_metadata = document.metadata
            existing.status = "active"
            existing.updated_at = utc_now()
        version = DocumentVersion(
            document_id=existing.id, tenant_id=collection.tenant_id, collection_id=collection.id,
            version=version_number, content_hash=document.content_hash, content=document.content,
        )
        db.add(version)
        db.flush()
        chunks = [
            Chunk(
                tenant_id=collection.tenant_id, collection_id=collection.id,
                document_version_id=version.id, chunk_index=index, text=part,
                content_hash=content_hash(part), embedding_model=collection.embedding_model,
                chunk_metadata={**document.metadata, "title": document.title}, embedding=vector,
            )
            for index, (part, vector) in enumerate(zip(texts, vectors))
        ]
        db.add_all(chunks)
        db.flush()
    records = [index_record(chunk, version_number, document.source_id) for chunk in chunks]
    db.commit()
    # Reindex unchanged documents too, so retry repairs a failed sparse index write.
    index_chunks(records)
    return unchanged


def process_documents(
    db: Session, collection: Collection, job: IngestionJob,
    documents: list[NormalizedDocument], batch_size: int = 8,
) -> int:
    """Process documents independently while embedding small groups together."""
    job_id = job.id
    skipped = 0
    for start in range(0, len(documents), 16):
        group = documents[start:start + 16]
        prepared = {}
        try:
            existing = {
                doc.source_id: doc for doc in db.scalars(select(Document).where(
                    Document.tenant_id == collection.tenant_id, Document.collection_id == collection.id,
                    Document.source_id.in_([item.source_id for item in group]),
                ))
            }
            changed = [
                item for item in group if item.source_id not in existing
                or existing[item.source_id].status != "active"
                or existing[item.source_id].content_hash != item.content_hash
                or existing[item.source_id].source_metadata != item.metadata
            ]
            parts = [split_document(item, collection.config.get("chunking", {})) for item in changed]
            flat = [part for chunks in parts for part in chunks]
            if flat:
                vectors = embedding_provider(collection.embedding_model).encode(flat, batch_size)
                if len(vectors) != len(flat):
                    raise ValueError("Embedding count mismatch")
                offset = 0
                for item, chunks in zip(changed, parts):
                    prepared[item.source_id] = (chunks, vectors[offset:offset + len(chunks)])
                    offset += len(chunks)
        except Exception:
            # A failed batch is retried per document so one bad record does not block others.
            db.rollback()
            prepared = {}
        for item in group:
            try:
                unchanged = process_document(db, collection, item, batch_size, prepared.get(item.source_id))
                skipped += int(unchanged)
                job = db.get(IngestionJob, job_id)
                job.processed_records += 1
            except Exception as exc:
                db.rollback()
                job = db.get(IngestionJob, job_id)
                job.failed_records += 1
                job.errors = [*job.errors, {"source_id": item.source_id, "error_type": type(exc).__name__}][:50]
            db.commit()
    return skipped


def run_job(db: Session, job: IngestionJob, batch_size: int = 8) -> None:
    collection = db.get(Collection, job.collection_id)
    if collection is None or collection.tenant_id != job.tenant_id:
        raise ValueError("Collection not found")
    files = (job.payload or {}).get("files", [])
    job.status, job.started_at, job.finished_at = "running", utc_now(), None
    job.total_records = job.processed_records = job.failed_records = 0
    job.errors = []
    job_id = job.id
    db.commit()
    documents = []
    errors = []
    seen = set()
    for file in files:
        try:
            parsed = parse_file(file)
            if any(item.source_id in seen for item in parsed):
                raise ValueError("Duplicate source ID")
            documents.extend(parsed)
            seen.update(item.source_id for item in parsed)
        except Exception as exc:
            errors.append({"source_id": file["source_id"], "stage": "parse", "error_type": type(exc).__name__})
    job.total_records = len(documents) + len(errors)
    job.failed_records = len(errors)
    job.errors = errors[:50]
    db.commit()
    process_documents(db, collection, job, documents, batch_size)
    job.status = "completed" if job.failed_records == 0 else "completed_with_errors"
    job.finished_at = utc_now()
    if job.status == "completed":
        job.payload = None
    db.commit()


def work_once() -> bool:
    """Claim a job with a session lock that survives the commits made during ingestion."""
    engine = get_engine()
    with engine.connect() as lock_connection:
        candidates = lock_connection.execute(
            select(IngestionJob.id).where(
                IngestionJob.payload.is_not(None),
                IngestionJob.status.in_(["queued", "running"]),
            ).order_by(IngestionJob.created_at).limit(100)
        ).scalars().all()
        lock_connection.commit()
        for job_id in candidates:
            key = int.from_bytes(job_id.bytes[:8], "big", signed=True)
            locked = lock_connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": key})
            lock_connection.commit()
            if not locked:
                continue
            try:
                with get_session_factory()() as db:
                    job = db.get(IngestionJob, job_id)
                    if job.status in {"queued", "running"} and job.payload:
                        try:
                            run_job(db, job)
                        except Exception as exc:
                            db.rollback()
                            job = db.get(IngestionJob, job_id)
                            job.status = "failed"
                            job.errors = [{"stage": "worker", "error_type": type(exc).__name__}]
                            job.finished_at = utc_now()
                            db.commit()
                return True
            finally:
                lock_connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
                lock_connection.commit()
    return False


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the NexusRAG ingestion worker")
    parser.add_argument("--once", action="store_true", help="Process at most one queued job")
    args = parser.parse_args()
    while True:
        worked = work_once()
        if args.once:
            break
        if not worked:
            time.sleep(3)
