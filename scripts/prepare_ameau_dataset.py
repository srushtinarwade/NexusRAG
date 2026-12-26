import argparse
from pathlib import Path

from sqlalchemy import select

from app.db.session import get_session_factory
from app.ingestion.ameau_dataset import (
    download_dataset,
    ingest_documents,
    load_prepared_documents,
    write_jsonl,
)
from app.models.collection import Collection
from app.models.identity import Tenant


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare or ingest the sanitized IT support dataset.")
    parser.add_argument("--download", action="store_true", help="Download the pinned dataset files and sidecars")
    parser.add_argument("--ingest", action="store_true", help="Also store documents and embeddings in PostgreSQL")
    parser.add_argument("--tenant", default="resolveiq-demo", help="Existing NexusRAG tenant name")
    parser.add_argument("--collection", default="resolveiq-incidents", help="Target collection name")
    parser.add_argument("--batch-size", type=int, default=32, help="Embedding batch size")
    args = parser.parse_args()

    raw_dir = Path("data/raw/ameau01")
    if args.download:
        download_dataset(raw_dir)
    documents, report = load_prepared_documents(raw_dir)
    destination = Path("data/processed/ameau01/incidents.jsonl")
    write_jsonl(documents, destination)
    print(f"Prepared {len(documents)} redacted documents at {destination}.")
    print(f"PII replacements: {report['pii_replacements']}")
    print(f"Technical occurrences checked and retained: {report['retained_technical_occurrences_checked']}")
    print(f"Duplicate content hashes: {report['duplicate_content_hashes']}")

    if not args.ingest:
        return

    with get_session_factory()() as db:
        tenant = db.scalar(select(Tenant).where(Tenant.name == args.tenant))
        if tenant is None:
            raise SystemExit(
                f"Tenant '{args.tenant}' was not found. Create it first with: "
                f"python scripts/create_tenant.py {args.tenant}"
            )
        collection = db.scalar(
            select(Collection).where(
                Collection.tenant_id == tenant.id,
                Collection.name == args.collection,
            )
        )
        if collection is None:
            collection = Collection(
                tenant_id=tenant.id,
                name=args.collection,
                description="Sanitized synthetic IT support incidents for ResolveIQ retrieval.",
                config={"source": "ameau01/synthetic-it-support-tickets"},
            )
            db.add(collection)
            db.commit()
            db.refresh(collection)

        result = ingest_documents(
            documents,
            db,
            tenant_id=tenant.id,
            collection_id=collection.id,
            batch_size=args.batch_size,
        )
    print(
        "Ingestion "
        f"{result['status']}: processed {result['processed_records']}/{result['total_records']}, "
        f"failed {result['failed_records']}, skipped unchanged {result['skipped_unchanged']}."
    )


if __name__ == "__main__":
    main()

