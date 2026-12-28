import argparse

from app.auth.api_keys import create_raw_api_key, hash_api_key
from app.db.session import get_session_factory
from app.models.identity import ApiKey, Tenant


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a NexusRAG tenant and one API key.")
    parser.add_argument("name", help="Tenant name")
    parser.add_argument("--label", default="initial-key", help="Human-readable API key label")
    args = parser.parse_args()

    raw_key = create_raw_api_key()
    with get_session_factory()() as db:
        tenant = Tenant(name=args.name)
        db.add(tenant)
        db.flush()
        db.add(ApiKey(
            tenant_id=tenant.id,
            label=args.label,
            key_hash=hash_api_key(raw_key),
            scopes=["collections:read", "collections:write", "retrieval:query", "ingestion:read", "ingestion:write"],
        ))
        db.commit()
        print(f"Tenant created: {tenant.id}")
    print("Copy this API key now; it is only shown once:")
    print(raw_key)


if __name__ == "__main__":
    main()

