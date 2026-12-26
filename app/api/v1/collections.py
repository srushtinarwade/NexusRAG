from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.api_keys import Principal, require_scope
from app.db.session import get_db
from app.models.collection import Collection
from app.schemas.collections import CollectionCreate, CollectionRead

router = APIRouter(prefix="/collections", tags=["collections"])


@router.post("", response_model=CollectionRead, status_code=status.HTTP_201_CREATED)
def create_collection(
    body: CollectionCreate,
    principal: Principal = Depends(require_scope("collections:write")),
    db: Session = Depends(get_db),
) -> Collection:
    collection = Collection(
        tenant_id=principal.tenant_id,
        name=body.name,
        description=body.description,
        config=body.config,
    )
    db.add(collection)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="Collection name already exists for this tenant") from exc
    db.refresh(collection)
    return collection


@router.get("", response_model=list[CollectionRead])
def list_collections(
    principal: Principal = Depends(require_scope("collections:read")),
    db: Session = Depends(get_db),
) -> list[Collection]:
    statement = select(Collection).where(Collection.tenant_id == principal.tenant_id)
    return list(db.scalars(statement).all())

