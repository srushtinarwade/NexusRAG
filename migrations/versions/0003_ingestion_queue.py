"""Persist file ingestion requests for background processing."""

from alembic import op
import sqlalchemy as sa

revision = "0003_ingestion_queue"
down_revision = "0002_ingestion"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("ingestion_jobs", sa.Column("request_hash", sa.String(64), nullable=True))
    op.add_column("ingestion_jobs", sa.Column("payload", sa.JSON(), nullable=True))
    op.create_unique_constraint(
        "uq_ingestion_collection_request", "ingestion_jobs", ["collection_id", "request_hash"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_ingestion_collection_request", "ingestion_jobs", type_="unique")
    op.drop_column("ingestion_jobs", "payload")
    op.drop_column("ingestion_jobs", "request_hash")
