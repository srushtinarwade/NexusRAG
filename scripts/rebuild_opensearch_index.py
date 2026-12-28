"""Rebuild the OpenSearch BM25 index from current PostgreSQL chunk versions.

Run after starting PostgreSQL and OpenSearch:
    python scripts/rebuild_opensearch_index.py
"""

from __future__ import annotations

from sqlalchemy import select

from app.core.config import get_settings
from app.db.session import get_session_factory
from app.indexing.opensearch import get_opensearch_client, index_chunks
from app.models.content import Chunk, Document, DocumentVersion


def main() -> None:
    settings = get_settings()
    client = get_opensearch_client()
    if client.indices.exists(index=settings.opensearch_index):
        client.indices.delete(index=settings.opensearch_index)

    # ensure_index is called by index_chunks; an empty corpus creates the index below.
    statement = (
        select(Chunk, DocumentVersion, Document)
        .join(DocumentVersion, Chunk.document_version_id == DocumentVersion.id)
        .join(Document, DocumentVersion.document_id == Document.id)
        .where(
            Document.status == "active",
            Document.current_version == DocumentVersion.version,
            Chunk.tenant_id == Document.tenant_id,
            Chunk.collection_id == Document.collection_id,
        )
        .order_by(Chunk.tenant_id, Chunk.collection_id, Document.source_id, Chunk.chunk_index)
    )

    with get_session_factory()() as db:
        rows = db.execute(statement).all()
        records = []
        for chunk, version, document in rows:
            records.append(
                {
                    "tenant_id": str(chunk.tenant_id),
                    "collection_id": str(chunk.collection_id),
                    "chunk_id": str(chunk.id),
                    "source_id": document.source_id,
                    "version": version.version,
                    "chunk_index": chunk.chunk_index,
                    "title": str(chunk.chunk_metadata.get("title", "")),
                    "text": chunk.text,
                    "metadata": chunk.chunk_metadata,
                }
            )

    indexed = index_chunks(records)
    print(f"OpenSearch index rebuilt: {indexed} chunks indexed.")


if __name__ == "__main__":
    main()
