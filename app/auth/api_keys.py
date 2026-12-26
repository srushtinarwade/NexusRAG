import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import UUID

from fastapi import Depends, HTTPException, status
from fastapi.security import APIKeyHeader
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.identity import ApiKey

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


@dataclass(frozen=True)
class Principal:
    tenant_id: UUID
    api_key_id: UUID
    scopes: frozenset[str]


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def create_raw_api_key() -> str:
    return f"nrk_{secrets.token_urlsafe(32)}"


def get_current_principal(
    raw_key: str | None = Depends(api_key_header),
    db: Session = Depends(get_db),
) -> Principal:
    if not raw_key:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="API key required")

    record = db.scalar(select(ApiKey).where(ApiKey.key_hash == hash_api_key(raw_key)))
    now = datetime.now(timezone.utc)
    if (
        record is None
        or record.revoked_at is not None
        or record.tenant.status != "active"
        or (record.expires_at is not None and record.expires_at <= now)
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid API key")

    return Principal(
        tenant_id=record.tenant_id,
        api_key_id=record.id,
        scopes=frozenset(record.scopes),
    )


def require_scope(scope: str):
    def dependency(principal: Principal = Depends(get_current_principal)) -> Principal:
        if scope not in principal.scopes and "*" not in principal.scopes:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient API key scope")
        return principal

    return dependency

