from sqlalchemy.orm import Session, sessionmaker

from app.auth.api_keys import hash_api_key
from app.models.identity import ApiKey, Tenant


def test_health_is_available_without_auth(api_client):
    response = api_client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers.get("x-request-id")


def test_collection_create_and_list_are_tenant_scoped(api_client, provisioned_tenant):
    raw_key, _ = provisioned_tenant
    headers = {"X-API-Key": raw_key}

    created = api_client.post(
        "/v1/collections",
        headers=headers,
        json={"name": "resolveiq-incidents", "config": {"retrieval": "hybrid"}},
    )
    listed = api_client.get("/v1/collections", headers=headers)

    assert created.status_code == 201
    assert created.json()["name"] == "resolveiq-incidents"
    assert listed.status_code == 200
    assert [item["name"] for item in listed.json()] == ["resolveiq-incidents"]


def test_collection_endpoints_require_api_key(api_client):
    response = api_client.get("/v1/collections")

    assert response.status_code == 401


def test_collection_list_does_not_return_another_tenants_data(
    api_client,
    provisioned_tenant,
    test_session_factory: sessionmaker[Session],
):
    first_key, _ = provisioned_tenant
    other_key = "nrk_other_test_key"
    with test_session_factory() as session:
        other_tenant = Tenant(name="other-company")
        session.add(other_tenant)
        session.flush()
        session.add(ApiKey(
            tenant_id=other_tenant.id,
            label="other-key",
            key_hash=hash_api_key(other_key),
            scopes=["collections:read"],
        ))
        session.commit()

    api_client.post(
        "/v1/collections",
        headers={"X-API-Key": first_key},
        json={"name": "private-collection"},
    )
    response = api_client.get("/v1/collections", headers={"X-API-Key": other_key})

    assert response.status_code == 200
    assert response.json() == []

