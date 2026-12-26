from functools import lru_cache
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.api_keys import Principal, require_scope
from app.db.session import get_db
from app.models.collection import Collection
from app.models.content import Chunk, Document, DocumentVersion

router = APIRouter(tags=["retrieval"])
SUPPORTED_FILTERS = {"record_type", "status", "priority", "environment", "sla_plan"}
BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


class SearchRequest(BaseModel):
    collection_id: UUID
    query: str = Field(min_length=1, max_length=4000)
    top_k: int = Field(default=3, ge=1, le=20)
    filters: dict[str, str] = Field(default_factory=dict)

    @field_validator("query")
    @classmethod
    def query_must_not_be_blank(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Query cannot be blank")
        return cleaned


class SearchHit(BaseModel):
    source_id: str
    version: int
    title: str
    text: str
    score: float
    metadata: dict[str, Any]


class SearchResponse(BaseModel):
    collection_id: UUID
    results: list[SearchHit]


@lru_cache(maxsize=4)
def _load_embedding_model(model_name: str):
    import torch
    from sentence_transformers import SentenceTransformer

    device = "cuda" if torch.cuda.is_available() else "cpu"
    return SentenceTransformer(model_name, device=device)


@router.post("/search", response_model=SearchResponse)
def search(
    body: SearchRequest,
    principal: Principal = Depends(require_scope("retrieval:query")),
    db: Session = Depends(get_db),
) -> SearchResponse:
    collection = db.scalar(
        select(Collection).where(
            Collection.id == body.collection_id,
            Collection.tenant_id == principal.tenant_id,
            Collection.status == "active",
        )
    )
    if collection is None:
        raise HTTPException(status_code=404, detail="Collection not found")

    unsupported = sorted(set(body.filters) - SUPPORTED_FILTERS)
    if unsupported:
        raise HTTPException(
            status_code=422,
            detail=f"Unsupported metadata filter: {unsupported[0]}",
        )

    query_text = body.query
    if collection.embedding_model.startswith("BAAI/bge-"):
        query_text = f"{BGE_QUERY_PREFIX}{query_text}"
    try:
        model = _load_embedding_model(collection.embedding_model)
        query_vector = model.encode(
            [query_text],
            normalize_embeddings=True,
            show_progress_bar=False,
        )[0]
        query_vector = query_vector.tolist() if hasattr(query_vector, "tolist") else list(query_vector)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Embedding provider is unavailable",
        ) from exc

    distance = Chunk.embedding.cosine_distance(query_vector)
    statement = (
        select(Chunk, DocumentVersion, Document, distance.label("distance"))
        .join(DocumentVersion, Chunk.document_version_id == DocumentVersion.id)
        .join(Document, DocumentVersion.document_id == Document.id)
        .where(
            Chunk.tenant_id == principal.tenant_id,
            Chunk.collection_id == collection.id,
            Document.tenant_id == principal.tenant_id,
            Document.collection_id == collection.id,
            Document.status == "active",
            Document.current_version == DocumentVersion.version,
        )
    )
    for key, value in body.filters.items():
        statement = statement.where(Document.source_metadata[key].as_string() == value)

    rows = db.execute(statement.order_by(distance).limit(body.top_k)).all()
    return SearchResponse(
        collection_id=collection.id,
        results=[
            SearchHit(
                source_id=document.source_id,
                version=document_version.version,
                title=str(chunk.chunk_metadata.get("title", "")),
                text=chunk.text,
                score=1.0 - float(chunk_distance),
                metadata=chunk.chunk_metadata,
            )
            for chunk, document_version, document, chunk_distance in rows
        ],
    )
