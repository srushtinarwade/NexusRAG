# NexusRAG 2.0 — High-Level Design

## 1. Product boundary

NexusRAG is a standalone, configurable retrieval service. It ingests and indexes knowledge, searches it, and returns evidence with source details. Client applications own their business workflows.

ResolveIQ is the first client. It sends a summarized ServiceNow ticket to NexusRAG, uses returned evidence with Gemini, and handles the ServiceNow response. NexusRAG does not contain ResolveIQ workflow logic and does not need to generate an answer for this first integration.

## 2. High-level architecture

```mermaid
flowchart LR
    subgraph Clients
        R[ResolveIQ]
        C[Other client applications]
    end

    subgraph NexusRAG
        API[FastAPI v1]
        AUTH[Authentication and tenant access]
        RET[Retrieval service]
        ING[Ingestion service and workers]
        PLAN[Configurable retrieval planner]
        FUSE[Rank fusion, reranking, context selection]
    end

    subgraph Data stores
        PG[(PostgreSQL metadata)]
        VEC[(pgvector dense index)]
        OS[(OpenSearch BM25 index)]
        OBJ[(Object storage, later)]
        REDIS[(Redis job coordination, when needed)]
    end

    R --> API
    C --> API
    API --> AUTH
    AUTH --> RET
    AUTH --> ING
    RET --> PLAN
    PLAN --> VEC
    PLAN --> OS
    VEC --> FUSE
    OS --> FUSE
    FUSE --> RET
    RET --> PG
    ING --> PG
    ING --> VEC
    ING --> OS
    ING -. optional async coordination .-> REDIS
    ING -. later .-> OBJ
```

## 3. Component responsibilities

| Component | Responsibility |
|---|---|
| FastAPI `/v1` API | Validates requests and exposes collection, document, ingestion, retrieval, evaluation, and health operations. |
| Auth and tenant access | Derives tenant identity from credentials and checks collection/document permissions. |
| Collection configuration | Selects embedding model, chunking, retrieval strategy, filters, reranker, and context limits per collection. |
| Connectors and parsers | Read supported files and structured datasets while retaining source information. |
| Ingestion pipeline | Cleans, normalizes, hashes, chunks, embeds, indexes, and tracks documents. |
| Retrieval service | Applies authorization and metadata filters, searches indexes, combines results, and returns evidence. |
| Provider interfaces | Allow embedding, reranking, and LLM providers to be selected without tying the core to one vendor. |
| Evaluation and observability | Measures retrieval quality, latency, ingestion health, and errors. |

Start as a modular monolith. Keep interfaces explicit; do not add a plugin marketplace or dynamic code loading in the first release.

## 4. Offline ingestion flow

1. A connector reads a file, dataset, or later an approved API source.
2. A parser extracts text and source metadata.
3. A collection-specific mapper converts source fields to NexusRAG's common document shape.
4. Cleaning and optional PII handling run before indexing.
5. A content hash detects duplicate or changed records.
6. Structure-aware chunking creates passages and preserves document/source references.
7. An embedding provider creates vectors.
8. PostgreSQL stores document, version, chunk, and job metadata; pgvector stores dense vectors; OpenSearch stores searchable text.
9. The ingestion job records success or failure for each document. A bad record must not silently corrupt the collection or block unrelated records.

For the first IT ticket collection, keep the ticket title, reported issue, useful diagnostics, root cause, and resolution associated in searchable evidence. Preserve a source ticket ID and label records as synthetic.

## 5. Online retrieval flow

1. ResolveIQ sends a cleaned ticket summary, collection ID, and optional filters.
2. NexusRAG obtains tenant identity from the authenticated API key; the request body does not choose its own tenant.
3. NexusRAG validates collection and document permissions.
4. The collection's deterministic planner selects dense, BM25, or hybrid retrieval. Exact IDs may use BM25; natural-language issues may use dense or hybrid retrieval.
5. Dense and sparse results are combined using Reciprocal Rank Fusion (RRF).
6. An optional cross-encoder reranker reorders candidates.
7. Context selection removes redundancy and respects configured limits.
8. NexusRAG returns evidence, source IDs, metadata, and ranking information. ResolveIQ uses that evidence in its Gemini node and continues its own workflow.

Retrieval-only is the first ResolveIQ integration mode. Grounded generation remains an optional NexusRAG capability for other clients or a later integration.

## 6. Tenant security model

- API credentials identify the tenant and allowed operations.
- API keys are stored hashed and support revocation/rotation.
- Tenant and collection ownership are explicit relational fields.
- Every retrieval, document read, update, and delete includes a server-derived tenant scope.
- Collection and document ACL metadata is applied before content is returned.
- Retrieved content is untrusted. If generation is enabled, it cannot override platform instructions or access rules.
- Logs are tenant-aware and avoid storing secrets; query-content retention/redaction is configurable.

ServiceNow `sys_id` is a source ticket identifier, not a tenant identifier.

## 7. Initial data model

| Entity | Important fields |
|---|---|
| `tenants` | ID, name, status, created time. |
| `users` / `api_keys` | Tenant, identity, hashed key, scopes, expiry/revocation. |
| `collections` | Tenant, name, configuration, embedding model/version/dimensions, index status. |
| `collection_permissions` | Collection, principal, role or allowed actions. |
| `documents` | Tenant, collection, source ID/type/URI, content hash, status, flexible source metadata. |
| `document_versions` | Document, version, content hash, ingestion time, change information. |
| `chunks` | Document/version, sequence, text, metadata, embedding. |
| `ingestion_jobs` | Tenant, collection, status, counts, errors, timing, idempotency key. |
| `retrieval_logs` | Tenant, collection, query ID, strategy, timings, returned source IDs and scores. |
| `evaluation_runs` | Dataset/query-set reference, configuration, metrics, report location. |

Use JSONB for source-specific metadata, while tenant, collection, source ID, hash, status, and version remain structured fields. Keep vectors from different model spaces separate.

## 8. API boundary

Initial versioned endpoints:

- `POST /v1/collections`, `GET /v1/collections`, `GET /v1/collections/{id}`
- `POST /v1/ingestion/jobs`, `GET /v1/ingestion/jobs/{id}`
- `POST /v1/retrieval/search`
- `GET /health`, `GET /ready`, and metrics endpoint

The retrieval request includes a collection ID, query text, optional metadata filters, and a result limit. Tenant identity is derived from auth. Each result includes document/chunk/source IDs, passage text, metadata, rank/score, and retrieval-stage information. Generation and context endpoints can be added behind the same versioned API when needed.

## 9. ResolveIQ mapping

ResolveIQ currently summarizes the ticket and searches its own pgvector store, returning three passages. Its cleaned summary is the initial NexusRAG query. The current `cmdb_ci` value becomes an optional filter only when the collection contains compatible CMDB metadata.

The selected synthetic ticket dataset has `ticket`, `correspondence`, `diagnostics`, `root_cause`, `resolution`, and status information. Map its reported title/description and useful diagnostic text to searchable content; return root cause and resolution steps as evidence; keep `record_id` as the source reference. Do not fabricate `cmdb_ci` or other missing fields. The dataset does not need to match ResolveIQ's full Pydantic ticket model.

The integration boundary is a small ResolveIQ retrieval client/adapter. The ResolveIQ repository remains separate; the first contract can be exercised from a sample client and documented without merging the projects.

## 10. Technology baseline

- Python, FastAPI, Pydantic, SQLAlchemy, Alembic.
- PostgreSQL for relational data and pgvector for dense search.
- OpenSearch for BM25 keyword retrieval and hybrid search.
- Sentence Transformers as the initial embedding-provider implementation; benchmark BGE Base against the dataset before making it the default.
- RRF as the first rank-fusion algorithm.
- Cross-encoder reranker behind an interface; measure quality and latency before enabling by default.
- Redis/Celery for asynchronous ingestion when justified; keep query handling independent.
- Docker Compose for local development and GitHub Actions for CI.
- GCP as the first deployment target; verify Cloud SQL/pgvector compatibility and worker/search tradeoffs before deployment.
- Gemini remains an optional NexusRAG generation provider. ResolveIQ keeps its current Gemini responsibilities for the first integration.

## 11. Dataset and provenance

Start with `ameau01/synthetic-it-support-tickets` as a candidate first collection. Its Hugging Face card describes 745 synthetic ITSM records with incident text, diagnostics, root cause, and resolution steps; it lists MIT licensing. Its current corpus contains synthetic PII, with `pii.json` and `retention.json` sidecars for removing personal details while preserving technical strings. Audit samples, duplicates, coherence, and transformation history before indexing. Do not index the users directory for this retrieval demo.

The corpus can validate ingestion and retrieval mechanics. Since it is synthetic and limited in size, results must not be presented as proof of real-company incident-resolution accuracy.

## 12. Main risks and open technical checks

- Synthetic records may contain incorrect or inconsistent resolutions; audit and label them.
- No `cmdb_ci` in the first corpus; omit that filter there and preserve it as an optional field for later real tickets.
- Tenant filtering must be applied consistently across every storage/search path and covered by security tests.
- pgvector and OpenSearch can drift after partial failures; ingestion/index updates need idempotency and repair/retry behavior.
- Embedding/reranker latency and resource use require benchmarks before defaults are selected.
- Cloud SQL pgvector and managed OpenSearch/Redis choices need deployment compatibility and cost checks.
- Technical documentation sources need provenance and terms review before commercial use.

## Proposed repository layout

```text
app/
  api/v1/             # versioned routes and request/response schemas
  auth/               # tenant identity, API keys, permissions
  collections/        # collection config and lifecycle
  ingestion/          # connectors, parsers, mapping, cleaning, chunking
  embeddings/         # embedding provider interface and implementations
  indexing/           # pgvector and OpenSearch adapters
  retrieval/          # planner, dense/sparse search, RRF, reranking
  context/            # dedupe and context budget
  generation/         # optional provider interface and generation service
  evaluation/         # datasets, metrics, reports
  database/           # models, sessions, migrations support
  observability/      # structured logs and metrics
workers/              # asynchronous ingestion entry points
migrations/           # Alembic revisions
datasets/manifests/   # provenance and mapping manifests, not secrets
experiments/          # reproducible retrieval comparisons
tests/                # unit, integration, security, evaluation
deployment/           # cloud configuration and operational docs
docs/                 # architecture, API, security, evaluation, operations
```

Create modules when their phase begins; don’t create empty placeholders for every future feature.
