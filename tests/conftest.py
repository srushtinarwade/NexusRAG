from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.auth.api_keys import hash_api_key
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.identity import ApiKey, Tenant


@pytest.fixture
def test_session_factory() -> Generator[sessionmaker[Session], None, None]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    yield factory
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture
def api_client(test_session_factory: sessionmaker[Session]):
    def override_get_db():
        with test_session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


@pytest.fixture
def provisioned_tenant(test_session_factory: sessionmaker[Session]) -> tuple[str, str]:
    raw_key = "nrk_test_key"
    with test_session_factory() as session:
        tenant = Tenant(name="resolveiq-test")
        session.add(tenant)
        session.flush()
        session.add(ApiKey(
            tenant_id=tenant.id,
            label="test",
            key_hash=hash_api_key(raw_key),
            scopes=["collections:read", "collections:write"],
        ))
        session.commit()
        tenant_id = str(tenant.id)
    return raw_key, tenant_id

