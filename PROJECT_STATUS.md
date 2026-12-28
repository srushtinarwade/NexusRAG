# NexusRAG 2.0 — project handoff

**Last checked 2026-12-28.** Phase 3 retrieval is implemented locally. Search quality and speed still need measurement. Phase 4 has not started.

## Resume here

1. Check `git status -sb`, `git log -1 --oneline` and [PR #1](https://github.com/srushtinarwade/NexusRAG/pull/1). At handoff, the PR from `feature/opensearch-bm25` into `main` was open with both checks passing. The last code commit was `9cf2880`. A separate local OpenSearch setting change in `docker-compose.yml` was uncommitted. Preserve it during review.
2. Review the PR and walk through one ticket search with the user. Explain how each result links back to its source. Leave merging to a separate decision.
3. When the user is ready for Phase 4, start by removing duplicate passages and limiting how much text goes to the model. Keep source IDs and versions. Test repeated passages, long inputs and empty results before adding optional generation.

## What we are building

NexusRAG is a standalone service that helps applications find relevant passages in their own documents. Each company has a separate tenant and can configure its collections. Keep client-specific workflows outside the search engine.

**First client, ResolveIQ.** The planned flow is ServiceNow ticket → ResolveIQ cleans and summarizes the issue → NexusRAG returns evidence → ResolveIQ uses Gemini to draft a response for ServiceNow. Other clients should be able to use the same API with their own data.

## Roadmap

| Phase | Progress and remaining work |
| --- | --- |
| 0–1 · Design and foundation | Architecture documented. FastAPI, API keys, tenant-scoped collections, database migrations and health checks implemented locally. |
| 2 · Ingestion | Local file uploads, background jobs, versioning, retries and deletion implemented. PostgreSQL coordinates workers. TXT, CSV, PDF and DOCX supported. |
| 3 · Retrieval | pgvector finds similar meanings. OpenSearch BM25 matches words and IDs. Reciprocal rank fusion (RRF) combines their rankings. Automatic strategy selection and optional reranking are available. Defaults still need evaluation. |
| 4 · Context and generation | Next. Select concise evidence, then add optional Gemini answers with citations and a clear response when evidence is insufficient. Keep search usable on its own. |
| 5 · Evaluation | Label example queries with relevant tickets. Compare retrieval methods on accuracy, response time and throughput. |
| 6 · Integration | Connect ResolveIQ through the API. Test missing results, failed authorization, timeouts and outages. Demonstrate reuse with another client. |
| 7–8 · Deployment and research | Plan GCP deployment, monitoring, tenant isolation, recovery and load tests. Advanced research is optional. Production readiness remains unverified. |

## Decisions to keep

- The first collection, `resolveiq-incidents`, uses [ameau01/synthetic-it-support-tickets](https://huggingface.co/datasets/ameau01/synthetic-it-support-tickets). The [dataset manifest](datasets/manifests/ameau01.json) pins the revision and field mappings. The roadmap records 745 documents and 3,503 chunks in both indexes. Those counts were not rechecked during this handoff.
- Search by summary, symptoms and error messages. This dataset lacks `cmdb_ci` (the affected system identifier). Omit that filter. Always enforce tenant and collection access.
- The implemented route is **`POST /v1/search`**. Use an API key with `retrieval:query`, a `collection_id` and a `query`. Optional fields are `top_k`, `filters` and `strategy`. The [route](app/api/v1/search.py) and [retrieval code](app/retrieval/service.py) take precedence over older design examples.

## Verification and working style

- On Windows, `.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider` passed all 17 tests. These cover parsing, data cleanup, API access, ranking and planning. Live PostgreSQL, OpenSearch and GPU inference were not exercised in this run.
- Explain the goal and files before edits. Keep changes small, use plain English, report each step and pause between phases. Update this file after each milestone with the date, checks, limitations and next action.
- See [local setup](README.md), [architecture](docs/architecture.md) and [phase details](docs/roadmap.md). The roadmap's closing milestone predates hybrid search. Check the current code before repeating earlier work.
