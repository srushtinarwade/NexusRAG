from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.api_keys import Principal, require_scope
from app.db.session import get_db
from app.models.collection import Collection
from app.retrieval.service import Strategy, retrieve

router = APIRouter(tags=["retrieval"])


class SearchRequest(BaseModel):
    collection_id: UUID
    query: str = Field(min_length=1, max_length=4000)
    top_k: int = Field(default=3, ge=1, le=20)
    filters: dict[str, str] = Field(default_factory=dict)
    strategy: Strategy = "auto"

    @field_validator("query")
    @classmethod
    def query_must_not_be_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Query cannot be blank")
        return value.strip()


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
    retrieval: dict[str, Any]


@router.post("/search", response_model=SearchResponse)
def search(
    body: SearchRequest,
    principal: Principal = Depends(require_scope("retrieval:query")),
    db: Session = Depends(get_db),
) -> SearchResponse:
    collection = db.scalar(select(Collection).where(
        Collection.id == body.collection_id, Collection.tenant_id == principal.tenant_id,
        Collection.status == "active",
    ))
    if collection is None:
        raise HTTPException(status_code=404, detail="Collection not found")
    try:
        results, details = retrieve(db, collection, body.query, body.top_k, body.filters, body.strategy)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Retrieval provider is unavailable") from exc
    return SearchResponse(collection_id=collection.id, results=results, retrieval=details)
