"""OpenSearch adapter for tenant-scoped BM25 chunk indexing and retrieval."""

from __future__ import annotations

from functools import lru_cache
from typing import Any
from urllib.parse import urlparse

from opensearchpy import OpenSearch, helpers

from app.core.config import get_settings


@lru_cache(maxsize=1)
def get_opensearch_client() -> OpenSearch:
    settings = get_settings()
    parsed = urlparse(settings.opensearch_url)
    auth = None
    if settings.opensearch_username and settings.opensearch_password:
        auth = (settings.opensearch_username, settings.opensearch_password)

    return OpenSearch(
        hosts=[
            {
                "host": parsed.hostname or "localhost",
                "port": parsed.port or (443 if parsed.scheme == "https" else 80),
                "scheme": parsed.scheme or "http",
            }
        ],
        http_auth=auth,
        use_ssl=parsed.scheme == "https",
        verify_certs=parsed.scheme == "https",
        ssl_assert_hostname=parsed.scheme == "https",
        ssl_show_warn=False,
        timeout=30,
        max_retries=3,
        retry_on_timeout=True,
    )


def ensure_index() -> str:
    """Create the shared chunk index if it does not already exist."""
    settings = get_settings()
    client = get_opensearch_client()
    index_name = settings.opensearch_index

    if client.indices.exists(index=index_name):
        return index_name

    client.indices.create(
        index=index_name,
        body={
            "settings": {
                "number_of_shards": 1,
                "number_of_replicas": 0,
                "similarity": {"default": {"type": "BM25"}},
            },
            "mappings": {
                "dynamic": "strict",
                "dynamic_templates": [
                    {
                        "metadata_strings": {
                            "path_match": "metadata.*",
                            "match_mapping_type": "string",
                            "mapping": {"type": "keyword", "ignore_above": 512},
                        }
                    }
                ],
                "properties": {
                    "tenant_id": {"type": "keyword"},
                    "collection_id": {"type": "keyword"},
                    "chunk_id": {"type": "keyword"},
                    "source_id": {"type": "keyword"},
                    "version": {"type": "integer"},
                    "chunk_index": {"type": "integer"},
                    "title": {"type": "text", "fields": {"keyword": {"type": "keyword"}}},
                    "text": {"type": "text"},
                    "metadata": {"type": "object", "dynamic": True},
                },
            },
        },
    )
    return index_name


def index_chunks(records: list[dict[str, Any]]) -> int:
    """Idempotently index chunk records; the PostgreSQL UUID is the OpenSearch ID."""
    if not records:
        return 0

    index_name = ensure_index()
    actions = [
        {
            "_op_type": "index",
            "_index": index_name,
            "_id": record["chunk_id"],
            "_source": record,
        }
        for record in records
    ]
    success, errors = helpers.bulk(
        get_opensearch_client(),
        actions,
        raise_on_error=False,
        stats_only=False,
    )
    if errors:
        raise RuntimeError(f"OpenSearch failed to index {len(errors)} chunk(s)")

    # Keep only the current indexed version for each updated source document.
    scopes = {
        (record["tenant_id"], record["collection_id"], record["source_id"], record["version"])
        for record in records
    }
    stale_version_clauses = [
        {
            "bool": {
                "must": [
                    {"term": {"tenant_id": tenant_id}},
                    {"term": {"collection_id": collection_id}},
                    {"term": {"source_id": source_id}},
                ],
                "filter": [{"range": {"version": {"lt": version}}}],
            }
        }
        for tenant_id, collection_id, source_id, version in scopes
    ]
    for start in range(0, len(stale_version_clauses), 100):
        get_opensearch_client().delete_by_query(
            index=index_name,
            body={"query": {"bool": {
                "should": stale_version_clauses[start:start + 100], "minimum_should_match": 1
            }}},
            conflicts="proceed",
            refresh=True,
        )
    return success


def delete_document_chunks(tenant_id: str, collection_id: str, source_id: str, version: int) -> None:
    """Remove indexed versions through the deleted version, allowing safe retries."""
    client = get_opensearch_client()
    index_name = get_settings().opensearch_index
    if not client.indices.exists(index=index_name):
        return
    client.delete_by_query(index=index_name, refresh=True, conflicts="proceed", body={
        "query": {"bool": {"filter": [
            {"term": {"tenant_id": tenant_id}}, {"term": {"collection_id": collection_id}},
            {"term": {"source_id": source_id}}, {"range": {"version": {"lte": version}}},
        ]}}
    })


def search_chunks(
    *,
    tenant_id: str,
    collection_id: str,
    query: str,
    top_k: int,
    filters: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Run BM25 search with mandatory tenant and collection filters."""
    index_name = ensure_index()
    filter_clauses: list[dict[str, Any]] = [
        {"term": {"tenant_id": tenant_id}},
        {"term": {"collection_id": collection_id}},
    ]
    for key, value in (filters or {}).items():
        filter_clauses.append({"term": {f"metadata.{key}": value}})

    response = get_opensearch_client().search(
        index=index_name,
        body={
            "size": top_k,
            "query": {
                "bool": {
                    "must": [
                        {
                            "multi_match": {
                                "query": query,
                                "fields": ["title^2", "text"],
                                "type": "best_fields",
                            }
                        }
                    ],
                    "filter": filter_clauses,
                }
            },
        },
    )
    return [
        {
            **hit["_source"],
            "bm25_score": float(hit["_score"] or 0.0),
        }
        for hit in response["hits"]["hits"]
    ]


def ping_opensearch() -> bool:
    """Return whether the configured OpenSearch cluster responds to a ping."""
    return bool(get_opensearch_client().ping())
