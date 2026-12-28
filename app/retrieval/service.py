"""Plan and execute tenant-scoped retrieval."""

import re
import logging
from functools import lru_cache
from typing import Literal, Protocol
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.collection import Collection
from app.models.content import Chunk, Document, DocumentVersion
from app.retrieval.fusion import reciprocal_rank_fusion

logger = logging.getLogger(__name__)

Strategy = Literal["auto", "dense", "bm25", "hybrid"]
DEFAULT_FILTERS = ["record_type", "status", "priority", "environment", "sla_plan"]
BGE_PREFIX = "Represent this sentence for searching relevant passages: "
TECHNICAL_ID = re.compile(r"\b(?:[A-Z][A-Z0-9]{1,15}-\d+|0x[0-9a-fA-F]{4,}|[A-Z]{2,}\d{3,})\b")


def plan_search(query: str, requested: Strategy, config: dict) -> tuple[str, str]:
    if requested != "auto":
        return requested, "request"
    configured = config.get("strategy", "auto")
    if configured in {"dense", "bm25", "hybrid"}:
        return configured, "collection configuration"
    if TECHNICAL_ID.fullmatch(query.strip()):
        return "bm25", "query is a technical identifier"
    return "hybrid", "default semantic and keyword search"


class Reranker(Protocol):
    def scores(self, query: str, passages: list[str]) -> list[float]: ...


class CrossEncoderReranker:
    def __init__(self, model_name: str):
        import torch
        from sentence_transformers import CrossEncoder

        self.model = CrossEncoder(model_name, device="cuda" if torch.cuda.is_available() else "cpu")

    def scores(self, query: str, passages: list[str]) -> list[float]:
        return [float(score) for score in self.model.predict(
            [(query, passage) for passage in passages], show_progress_bar=False
        )]


@lru_cache(maxsize=2)
def get_reranker(model_name: str) -> Reranker:
    return CrossEncoderReranker(model_name)


@lru_cache(maxsize=2)
def get_query_model(model_name: str):
    import torch
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(model_name, device="cuda" if torch.cuda.is_available() else "cpu")


def retrieve(db: Session, collection: Collection, query: str, top_k: int,
             filters: dict[str, str], requested: Strategy) -> tuple[list[dict], dict]:
    config = collection.config.get("retrieval", {})
    allowed = config.get("filter_fields", DEFAULT_FILTERS)
    if any(not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", key) or key not in allowed for key in filters):
        raise ValueError("Unsupported metadata filter")
    strategy, reason = plan_search(query, requested, config)
    candidates = min(100, max(top_k, int(config.get("candidate_count", top_k * 5))))
    rank_constant = int(config.get("rrf_k", 60))
    if rank_constant < 1:
        raise ValueError("rrf_k must be positive")
    statement = (
        select(Chunk, DocumentVersion, Document)
        .join(DocumentVersion, Chunk.document_version_id == DocumentVersion.id)
        .join(Document, DocumentVersion.document_id == Document.id)
        .where(Chunk.tenant_id == collection.tenant_id, Chunk.collection_id == collection.id,
               Document.tenant_id == collection.tenant_id, Document.collection_id == collection.id,
               Document.status == "active", Document.current_version == DocumentVersion.version)
    )
    for key, value in filters.items():
        statement = statement.where(Document.source_metadata[key].as_string() == value)

    rows = {}
    dense_ids, sparse_ids = [], []
    dense_scores, sparse_scores = {}, {}
    if strategy in {"dense", "hybrid"}:
        model = get_query_model(collection.embedding_model)
        query_text = BGE_PREFIX + query if collection.embedding_model.startswith("BAAI/bge-") else query
        vector = model.encode([query_text], normalize_embeddings=True, show_progress_bar=False)[0].tolist()
        distance = Chunk.embedding.cosine_distance(vector)
        for chunk, version, document, dist in db.execute(
            statement.add_columns(distance).order_by(distance).limit(candidates)
        ):
            key = str(chunk.id)
            rows[key] = (chunk, version, document)
            dense_ids.append(key)
            dense_scores[key] = 1.0 - float(dist)

    if strategy in {"bm25", "hybrid"}:
        from app.indexing.opensearch import search_chunks

        hits = search_chunks(tenant_id=str(collection.tenant_id), collection_id=str(collection.id),
                             query=query, top_k=candidates, filters=filters)
        valid_ids = []
        for hit in hits:
            try:
                valid_ids.append(UUID(hit["chunk_id"]))
            except (KeyError, ValueError, TypeError):
                continue
        if valid_ids:
            for chunk, version, document in db.execute(statement.where(Chunk.id.in_(valid_ids))):
                rows[str(chunk.id)] = (chunk, version, document)
        for hit in hits:
            key = hit.get("chunk_id")
            if key in rows and key not in sparse_scores:
                sparse_ids.append(key)
                sparse_scores[key] = hit["bm25_score"]

    if strategy == "hybrid":
        ranking = reciprocal_rank_fusion([dense_ids, sparse_ids], rank_constant=rank_constant)
    elif strategy == "dense":
        ranking = [(key, dense_scores[key]) for key in dense_ids]
    else:
        ranking = [(key, sparse_scores[key]) for key in sparse_ids]

    reranker_name = config.get("reranker")
    if reranker_name and ranking:
        scores = get_reranker(reranker_name).scores(query, [rows[key][0].text for key, _ in ranking])
        if len(scores) != len(ranking):
            raise RuntimeError("Reranker returned an unexpected score count")
        ranking = sorted(zip((key for key, _ in ranking), scores), key=lambda item: -item[1])
    threshold = config.get("min_score")
    if threshold is not None:
        ranking = [(key, score) for key, score in ranking if score >= float(threshold)]
    results = []
    for key, score in ranking[:top_k]:
        chunk, version, document = rows[key]
        results.append(dict(source_id=document.source_id, version=version.version,
                            title=str(chunk.chunk_metadata.get("title", "")), text=chunk.text,
                            score=score, metadata=chunk.chunk_metadata))
    score_type = "cross_encoder" if reranker_name else {
        "dense": "cosine_similarity", "bm25": "bm25", "hybrid": "rrf"
    }[strategy]
    logger.info("retrieval_complete", extra={"strategy": strategy, "reason": reason})
    return results, {"strategy": strategy, "reason": reason, "reranker": reranker_name,
                     "score_type": score_type}
