# NexusRAG 2.0 — Implementation Phases

## Current status — 2026-12-26

- **Phase 1 is complete:** the authenticated tenant and collection API, PostgreSQL schema, migrations, and health checks run locally.
- **Phase 2 is complete for local use.** The selected dataset has 745 versioned documents and 3,503 chunks in both pgvector and OpenSearch. File parsing, configurable chunking, background jobs, version updates, deletion and retry are implemented. The worker uses PostgreSQL for job coordination.
- **Phase 3 is implemented for local use:** dense, BM25 and hybrid RRF search, an automatic planner, collection settings and optional cross-encoder reranking are available. Comparative quality and latency benchmarks remain for Phase 5.

## Phase 0 — Architecture and technical design

**Goal:** agree on system boundaries and interfaces before implementation.

- Inspect the repository, local Python/container constraints, and current ResolveIQ contract.
- Document system components and responsibilities.
- Define ingestion and query flows.
- Propose tenant, collection, document, version, chunk, and job schema.
- Define initial `/v1` API contracts.
- Record technology choices, alternatives, dataset provenance, risks, and roadmap.

**Exit:** architecture and data/API boundaries are documented. The NexusRAG workspace is currently empty; this design is its starting baseline.

## Phase 1 — Core foundation

**Goal:** run a small, secure local API foundation.

- Set up Python project configuration, FastAPI, Pydantic, and dependency management.
- Add PostgreSQL configuration, SQLAlchemy models, and Alembic migrations.
- Implement tenant, API-key, and collection foundations.
- Add authentication and tenant-scoped authorization dependencies.
- Add health/readiness routes and structured request logging.
- Add local Docker Compose services and environment-variable setup.
- Establish unit/integration/security test structure.

**Exit:** service starts locally; migrations run; tenant and collection foundations are exercised; health and readiness work.

## Phase 2 — Document and dataset ingestion

**Goal:** turn supported sources into versioned, searchable documents.

- Add CSV/TXT first for the selected Hugging Face dataset, then PDF and DOCX.
- Add source-to-canonical field mapping and provenance.
- Add cleaning and sidecar-guided synthetic PII removal for the candidate corpus.
- Add structure-aware chunking, content hashes, duplicate detection, and document versioning.
- Add embedding-provider interface and initial Sentence Transformers provider.
- Store embeddings in pgvector and track ingestion jobs and per-record failures.
- Add OpenSearch indexing for BM25 text retrieval.

**Exit:** repeat ingestion is idempotent, source references survive, and failures are visible without losing unrelated records.

## Phase 3 — Retrieval infrastructure

**Goal:** return useful, permission-safe evidence.

- Implement dense and BM25 search.
- Add metadata filters that are optional and collection-aware.
- Add hybrid retrieval with RRF.
- Add reranker interface and candidate implementation.
- Add deterministic retrieval planner with logged strategy/reason.
- Make candidate count, final count, and thresholds configurable per collection.

**Exit:** controlled experiments compare strategies; defaults are selected from measured retrieval quality and latency.

## Phase 4 — Context and optional generation

**Goal:** prepare compact evidence and support grounded answers as an optional capability.

- Deduplicate and remove redundant passages.
- Enforce configurable context/token budgets while retaining source IDs.
- Add provider abstraction and Gemini implementation.
- Add streaming, timeout/retry handling, citations, insufficient-evidence behavior, and abstention.
- Treat retrieved passages as untrusted input.

**Exit:** retrieval-only and retrieval-plus-generation have separate tests and clear response schemas. ResolveIQ’s first integration can remain retrieval-only.

## Phase 5 — Evaluation and benchmarking

**Goal:** prove what retrieval does with reproducible measurements.

- Create a query set with relevant source-ticket labels.
- Measure Recall@K, Precision@K, MRR, and nDCG.
- Compare dense, BM25, hybrid/RRF, and reranking.
- Measure latency and throughput; record model and index configuration.
- Evaluate citation/evidence coverage and abstention behavior if generation is enabled.
- Publish reproducible benchmark methodology and results, including limitations.

**Exit:** no feature is claimed to improve retrieval unless its experiment supports that claim.

## Phase 6 — ResolveIQ integration

**Goal:** demonstrate the external API boundary.

- Finalize the search request/response contract from ResolveIQ’s cleaned summary and useful ticket fields.
- Provide a small client/adapter and configuration example.
- Use an authenticated tenant and ResolveIQ collection.
- Test no-result, timeout, unauthorized, and unavailable-service cases.
- Demonstrate evidence flowing back to ResolveIQ’s generation workflow.
- Keep ResolveIQ repository and business workflow separate from NexusRAG.

**Exit:** an independently testable integration demonstrates the full retrieval handoff and preserves source references.

## Phase 7 — Cloud deployment and reliability

**Goal:** prepare a measured deployment design and validate operations.

- Deploy API and ingestion workers on suitable GCP services.
- Add object storage, secrets management, managed database/search/cache decisions.
- Add metrics, traces, retries, timeouts, backup and recovery procedures.
- Run tenant-isolation/security checks and load tests.
- Document cost and operational tradeoffs.

**Exit:** claim production readiness only after security, recovery, load, and operational validation.

## Phase 8 — Optional research

Consider query expansion, multilingual retrieval, graph retrieval, advanced planning, and local inference optimizations only when a measurable need and reproducible experiment justify them.

## First implementation milestone

Phase 1's initial foundation is in place. Phase 2 now uses a pinned dataset adapter for the first ResolveIQ collection; the next retrieval milestone is to add BM25 and hybrid ranking, then measure quality with a labeled query set.
