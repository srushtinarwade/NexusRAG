from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from app.db.base import Base
from app.models.identity import utc_now


class Collection(Base):
    __tablename__ = "collections"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_collection_tenant_name"),
        UniqueConstraint("id", "tenant_id", name="uq_collection_id_tenant"),
    )

    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(
        Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str | None] = mapped_column(String(1000))
    config: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    embedding_model: Mapped[str] = mapped_column(
        String(300), default="BAAI/bge-base-en-v1.5", nullable=False
    )
    embedding_dimensions: Mapped[int] = mapped_column(Integer, default=768, nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    tenant = relationship("Tenant", back_populates="collections")

