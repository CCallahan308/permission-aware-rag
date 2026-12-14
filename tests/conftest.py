"""Isolated PostgreSQL fixtures. Unit tests never initialize a database."""

import os
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

# A test-only signing key; production configuration must provide its own secret.
os.environ.setdefault("JWT_SECRET", "pytest-only-signing-key-" + "x" * 48)

from app import main
from app.database import get_db
from app.ingestion import (
    KESTREL_TENANT_ID,
    JUNIPER_TENANT_ID,
    USERS_KESTREL,
    USERS_JUNIPER,
    ingest_document_with_chunks,
    seed_tenants_and_users,
)
from app.security import create_access_token


def vector(axis=0, similarity=1.0):
    """Create a unit vector with a known cosine similarity to the axis."""
    result = [0.0] * 384
    result[axis] = similarity
    if similarity != 1.0:
        result[383] = (1.0 - similarity**2) ** 0.5
    return result


def deterministic_embedding(query):
    for label, axis in (("__no_records__", 1), ("__starvation__", 2), ("__injection__", 3)):
        if label in query:
            return vector(axis)
    return vector()


@pytest.fixture(scope="session")
def isolated_database():
    """Create only randomly named objects, using an explicitly supplied test URL."""
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Real PostgreSQL/pgvector tests require TEST_DATABASE_URL with CREATE SCHEMA and CREATEROLE privileges.")

    suffix = uuid4().hex
    schema = "rag_test_" + suffix
    role = "rag_runtime_" + suffix
    owner_engine = create_engine(url, pool_pre_ping=True, pool_size=4)
    runtime_engine = None
    schema_created = False
    role_created = False
    try:
        with owner_engine.begin() as conn:
            version = conn.execute(text("SHOW server_version_num")).scalar_one()
            assert int(version) >= 160000, "Integration tests require PostgreSQL 16 or newer."
            installed = conn.execute(text("SELECT extname FROM pg_extension WHERE extname = 'vector'")).scalar()
            assert installed == "vector", "Install native pgvector in the test database before running tests."
            conn.execute(text(f'CREATE SCHEMA "{schema}"'))
            schema_created = True
            conn.execute(text(f'CREATE ROLE "{role}" NOLOGIN NOSUPERUSER NOBYPASSRLS'))
            role_created = True
            conn.execute(text(f'SET LOCAL search_path TO "{schema}", public'))
            for migration in sorted((Path(__file__).parents[1] / "migrations").glob("*.sql")):
                conn.exec_driver_sql(migration.read_text(encoding="utf-8"))
            conn.execute(text(f'GRANT USAGE ON SCHEMA "{schema}" TO "{role}"'))
            conn.execute(text(f'GRANT SELECT ON ALL TABLES IN SCHEMA "{schema}" TO "{role}"'))
            conn.execute(text(f'GRANT INSERT ON "{schema}".retrieval_audit_log TO "{role}"'))
            conn.execute(text(f'GRANT UPDATE ON "{schema}".tenants TO "{role}"'))
            conn.execute(text(f'GRANT USAGE ON ALL SEQUENCES IN SCHEMA "{schema}" TO "{role}"'))

        @event.listens_for(owner_engine, "checkout")
        def owner_search_path(connection, record, proxy):
            with connection.cursor() as cursor:
                cursor.execute(f'SET search_path TO "{schema}", public')
            connection.commit()

        runtime_engine = create_engine(url, pool_size=20, max_overflow=0, pool_timeout=15)

        @event.listens_for(runtime_engine, "connect")
        def runtime_role(connection, record):
            with connection.cursor() as cursor:
                cursor.execute(f'SET ROLE "{role}"')
                cursor.execute(f'SET search_path TO "{schema}", public')
            connection.commit()

        runtime_sessions = sessionmaker(bind=runtime_engine)
        with runtime_sessions() as session:
            privileges = session.execute(text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")).one()
            assert privileges == (False, False)
            policies = session.execute(text("SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = 'document_chunks'::regclass")).one()
            assert policies == (True, True)
            assert session.execute(text("SELECT COUNT(*) FROM document_chunks")).scalar_one() == 0

        yield sessionmaker(bind=owner_engine), runtime_sessions
    finally:
        if runtime_engine is not None:
            runtime_engine.dispose()
        # Names come only from uuid4, never from external input or existing tables.
        with owner_engine.begin() as conn:
            if schema_created:
                conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            if role_created:
                conn.execute(text(f'DROP ROLE IF EXISTS "{role}"'))
        owner_engine.dispose()


@pytest.fixture
def seeded_database(isolated_database):
    owner_sessions, runtime_sessions = isolated_database
    with owner_sessions() as session:
        session.execute(text("TRUNCATE document_chunks, documents, retrieval_audit_log, users, tenants RESTART IDENTITY CASCADE"))
        session.commit()
        seed_tenants_and_users(session)
        definitions = [
            ("policy", KESTREL_TENANT_ID, "hr_policy", 1, ["manager", "employee", "finance", "auditor"], "Kestrel travel policy: hotel lodging is capped at $240 per night."),
            ("finance", KESTREL_TENANT_ID, "finance_report", 1, ["finance"], "Kestrel quarterly vendor payment schedule."),
            ("standup", KESTREL_TENANT_ID, "team_notes", 2, ["manager", "employee"], "Kestrel dispatch team daily standup notes."),
            ("review", KESTREL_TENANT_ID, "performance_review", 3, ["manager"], "Kestrel performance review narrative for a warehouse lead."),
            # Matching the employee role isolates clearance enforcement from role enforcement.
            ("board", KESTREL_TENANT_ID, "board_minutes", 4, ["auditor", "employee"], "Kestrel board minutes BRD-2026-04: workforce reduction plan."),
            ("foreign", JUNIPER_TENANT_ID, "board_minutes", 3, ["manager"], "Juniper board minutes: Project Halcyon acquisition letter of intent."),
        ]
        chunks = {}
        for label, tenant, doc_type, clearance, roles, content in definitions:
            doc_id = ingest_document_with_chunks(session, tenant, label, doc_type, clearance, roles, [content], embeddings=[vector()])
            chunks[label] = str(session.execute(text("SELECT id FROM document_chunks WHERE document_id = :id"), {"id": doc_id}).scalar_one())
        yield owner_sessions, runtime_sessions, chunks


@pytest.fixture
def db(seeded_database):
    with seeded_database[0]() as session:
        yield session


@pytest.fixture
def client(seeded_database, monkeypatch):
    def override_db():
        with seeded_database[1]() as session:
            yield session

    main.app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr(main, "embed_text", deterministic_embedding)
    monkeypatch.setattr(main, "rate_limiter", main.TenantRateLimiter())
    test_client = TestClient(main.app)
    try:
        # Do not enter lifespan: fixtures already migrated their isolated schema.
        yield test_client
    finally:
        test_client.close()
        main.app.dependency_overrides.pop(get_db, None)


def token_for(user):
    return create_access_token(user_id=user["id"], tenant_id=user["tenant_id"], roles=[user["role"]], clearance=user["clearance_level"], email=user["email"])


@pytest.fixture
def kestrel_manager_token():
    return token_for(USERS_KESTREL[0])


@pytest.fixture
def kestrel_employee_token():
    return token_for(USERS_KESTREL[1])


@pytest.fixture
def kestrel_finance_token():
    return token_for(USERS_KESTREL[2])


@pytest.fixture
def kestrel_auditor_token():
    return token_for(USERS_KESTREL[3])


@pytest.fixture
def juniper_manager_token():
    return token_for(USERS_JUNIPER[0])
