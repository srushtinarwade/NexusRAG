# NexusRAG

NexusRAG is a standalone, configurable retrieval service. ResolveIQ is the first planned client; other applications can use the same versioned API with their own tenant and collections.

## Current milestone

Phase 3 start: tenant/API-key authentication, versioned dataset ingestion, PostgreSQL with pgvector, and tenant-scoped dense search. BM25 and hybrid retrieval are the next search milestone.

## Requirements

- Python 3.11 or newer
- Docker Desktop

## Run locally

```powershell
Copy-Item .env.example .env
docker compose up -d postgres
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

The tenant command prints an API key once. Keep it private and use it in the `X-API-Key` header. The ingestion command creates the `resolveiq-incidents` collection for that tenant and skips unchanged tickets on later runs. The embedding model downloads the first time ingestion runs. CPU-only PyTorch also works; the CUDA wheel above is for using this laptop's NVIDIA GPU.

## Initial endpoints

- `GET /health` — process health.
- `GET /ready` — database connectivity.
- `POST /v1/collections` — create a collection for the authenticated tenant.
- `GET /v1/collections` — list only the authenticated tenant's collections.
- `POST /v1/search` — retrieve relevant chunks from one of the authenticated tenant's collections.
- `GET /docs` — interactive API documentation.

## Design documents

- [High-level design](docs/architecture.md)
- [Implementation phases](docs/roadmap.md)

Hybrid search and evaluation endpoints will arrive in later phases.

