# NexusRAG

NexusRAG is a standalone, configurable retrieval service. Applications can use the same versioned API with their own tenant and collections.

## Current milestone

Phase 3: tenant/API-key authentication, versioned dataset ingestion, PostgreSQL with pgvector for dense retrieval, and OpenSearch BM25 for keyword retrieval. The search endpoint combines both ranked lists with Reciprocal Rank Fusion (RRF).

## Requirements

- Python 3.11 or newer
- Docker Desktop with enough memory for PostgreSQL, OpenSearch, and the embedding model

## Run locally

```powershell
Copy-Item .env.example .env
docker compose up -d postgres opensearch
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev,parquet,embeddings]"
# This laptop's NVIDIA setup uses a CUDA-enabled PyTorch wheel:
python -m pip install torch==2.8.0 --index-url https://download.pytorch.org/whl/cu126
alembic upgrade head
python scripts/create_tenant.py resolveiq-demo
python scripts/prepare_ameau_dataset.py --download
python scripts/prepare_ameau_dataset.py --ingest
uvicorn app.main:app --reload
```

The tenant command prints an API key once. Keep it private and use it in the `X-API-Key` header. The ingestion command creates the `resolveiq-incidents` collection for that tenant and indexes new chunks in both pgvector and OpenSearch. Unchanged tickets are skipped.

If the PostgreSQL corpus was ingested before OpenSearch was added, rebuild the sparse index once:

```powershell
python scripts/rebuild_opensearch_index.py
```

The embedding model downloads the first time ingestion runs. CPU-only PyTorch also works; the CUDA wheel above is for using this laptop's NVIDIA GPU.

OpenSearch is configured as a single-node local development service with its security plugin disabled. Do not expose this configuration to an untrusted network or reuse it as a production deployment configuration.

## Initial endpoints

- `GET /health` — process health.
- `GET /ready` — PostgreSQL connectivity.
- `POST /v1/collections` — create a collection for the authenticated tenant.
- `GET /v1/collections` — list only the authenticated tenant's collections.
- `POST /v1/search` — tenant-scoped dense + BM25 hybrid retrieval, fused with RRF.
- `GET /docs` — interactive API documentation.

## Search behavior

1. The query embedding retrieves semantically similar chunks from pgvector.
2. OpenSearch BM25 retrieves keyword-relevant chunks from title and passage text.
3. Both candidate lists are filtered by the authenticated tenant and collection.
4. RRF combines ranks without comparing incompatible cosine and BM25 score scales.
5. Candidate IDs are revalidated against PostgreSQL's current document version and metadata filters before results are returned.

The response `score` is the fused RRF score, not a cosine similarity or raw BM25 score.

## Design documents

- [High-level design](docs/architecture.md)
- [Implementation phases](docs/roadmap.md)
