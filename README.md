# NexusRAG

NexusRAG is a standalone, configurable retrieval service. Applications can use the same versioned API with their own tenant and collections.

## Current milestone

Phase 2 ingestion is implemented for local use. It supports file uploads, background jobs, versioned documents and indexing in PostgreSQL and OpenSearch. The existing search endpoint also supports dense and keyword retrieval.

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

## Phase 2 file ingestion

Start the services and apply migrations as shown above. Run the worker in a separate terminal from the API.

```powershell
python -m app.ingestion.pipeline
```

Submit a job to `POST /v1/ingestion/jobs` with an API key carrying `ingestion:write`. The request includes a collection ID and files with stable source IDs, filenames and base64 encoded contents. For example, the JSON body can look like this.

```json
{
  "collection_id": "00000000-0000-0000-0000-000000000001",
  "files": [
    {
      "source_id": "support-guide",
      "filename": "guide.txt",
      "content_base64": "SGVsbG8=",
      "metadata": {"source_uri": "https://example.com/guide"}
    }
  ]
}
```

CSV files require `fields` with `id` and `text` column names, and optionally `title`. Each row becomes a document. PDF and DOCX files use their extracted text. Scanned PDFs require OCR before upload. Each file is limited to 10 MiB.

Read progress with `GET /v1/ingestion/jobs/{job_id}` using `ingestion:read`. Retry a failed job with `POST /v1/ingestion/jobs/{job_id}/retry`. Repeating an identical submission returns the existing job. Supply a new `request_id` when deliberately resubmitting the same files after deletion.

Use `DELETE /v1/collections/{collection_id}/documents/{document_id}` with `ingestion:write` to hide a document and remove its indexed chunks. The database retains its version history. Retry deletion if index cleanup fails.

Collection configuration can set `chunking` to an object such as `{"max_chars": 1800, "overlap_chars": 180}`. The initial vector storage supports 768 dimensions. The worker uses the available GPU or falls back to CPU.

The file API preserves supplied metadata. The synthetic dataset adapter separately applies its PII sidecars. Review other documents for sensitive information before uploading them. Uploaded contents are stored in PostgreSQL while jobs are pending or failed and cleared from the job payload after successful processing.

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

The response includes `retrieval.score_type` to identify the score used for ranking.

## Phase 3 retrieval options

`POST /v1/search` accepts an optional `strategy` of `auto`, `dense`, `bm25` or `hybrid`. Auto uses BM25 for a query consisting solely of a technical ID and hybrid search for other queries. The response includes the selected strategy, reason and score type.

Set collection configuration under `retrieval` to override defaults. For example, use `{"retrieval":{"strategy":"hybrid","candidate_count":30,"rrf_k":60,"filter_fields":["priority","status"]}}`.

To enable a cross-encoder, set `reranker` to `cross-encoder/ms-marco-MiniLM-L-6-v2` in that configuration. Its model downloads on first use. Optional `min_score` applies after ranking and uses the returned score type. Calibrate it separately for each strategy and reranker.

## Design documents

- [High-level design](docs/architecture.md)
- [Implementation phases](docs/roadmap.md)
