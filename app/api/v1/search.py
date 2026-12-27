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
RRF_K = 60
CANDIDATE_MULTIPLIER = 5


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

    candidate_limit = min(body.top_k * CANDIDATE_MULTIPLIER, 100)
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

    dense_rows = db.execute(
        statement.order_by(distance).limit(candidate_limit)
    ).all()

    try:
        from app.indexing.opensearch import search_chunks

        sparse_hits = search_chunks(
            tenant_id=str(principal.tenant_id),
            collection_id=str(collection.id),
            query=body.query,
            top_k=candidate_limit,
            filters=body.filters,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="OpenSearch BM25 retrieval is unavailable",
        ) from exc

    sparse_ids = []
    for hit in sparse_hits:
        try:
            sparse_ids.append(UUID(hit["chunk_id"]))
        except (KeyError, ValueError, TypeError):
            continue

    sparse_rows = []
    if sparse_ids:
        sparse_rows = db.execute(statement.where(Chunk.id.in_(sparse_ids))).all()

    rows_by_chunk_id = {}
    for row in [*dense_rows, *sparse_rows]:
        chunk, document_version, document, _distance = row
        rows_by_chunk_id[str(chunk.id)] = (chunk, document_version, document)

    # Reciprocal Rank Fusion combines ranks, not raw cosine/BM25 score scales.
    fused_scores: dict[str, float] = {}
    for rank, row in enumerate(dense_rows, start=1):
        chunk_id = str(row[0].id)
        fused_scores[chunk_id] = fused_scores.get(chunk_id, 0.0) + 1.0 / (RRF_K + rank)

    for rank, hit in enumerate(sparse_hits, start=1):
        chunk_id = hit.get("chunk_id")
        if chunk_id in rows_by_chunk_id:
            fused_scores[chunk_id] = fused_scores.get(chunk_id, 0.0) + 1.0 / (RRF_K + rank)

    ranked_ids = sorted(
        fused_scores,
        key=lambda chunk_id: fused_scores[chunk_id],
        reverse=True,
    )[: body.top_k]

    results = []
    for chunk_id in ranked_ids:
        chunk, document_version, document = rows_by_chunk_id[chunk_id]
        results.append(
            SearchHit(
                source_id=document.source_id,
                version=document_version.version,
                title=str(chunk.chunk_metadata.get("title", "")),
                text=chunk.text,
                score=fused_scores[chunk_id],
                metadata=chunk.chunk_metadata,
            )
        )

    return SearchResponse(collection_id=collection.id, results=results)
