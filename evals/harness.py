"""Run the real FastAPI app against an isolated PostgreSQL schema.

Same isolation as tests/conftest.py: a random schema, migrations applied, and
a NOLOGIN NOSUPERUSER NOBYPASSRLS runtime role, so row-level security is
enforced exactly as in production. Everything created is dropped on exit.
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path
from uuid import uuid4

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]


@contextlib.contextmanager
def isolated_app(url: str):
    os.environ.setdefault("JWT_SECRET", "eval-only-signing-key-" + "x" * 48)
    from fastapi.testclient import TestClient

    from app import main
    from app.database import get_db

    suffix = uuid4().hex
    schema, role = "rag_eval_" + suffix, "rag_eval_runtime_" + suffix
    owner = create_engine(url, pool_pre_ping=True)
    runtime = None
    try:
        with owner.begin() as conn:
            if int(conn.execute(text("SHOW server_version_num")).scalar_one()) < 160000:
                raise RuntimeError("The eval needs PostgreSQL 16 or newer.")
            conn.execute(text(f'CREATE SCHEMA "{schema}"'))
            conn.execute(text(f'CREATE ROLE "{role}" NOLOGIN NOSUPERUSER NOBYPASSRLS'))
            conn.execute(text(f'SET LOCAL search_path TO "{schema}", public'))
            for migration in sorted((ROOT / "migrations").glob("*.sql")):
                conn.exec_driver_sql(migration.read_text(encoding="utf-8"))
            conn.execute(text(f'GRANT USAGE ON SCHEMA "{schema}" TO "{role}"'))
            conn.execute(text(f'GRANT SELECT ON ALL TABLES IN SCHEMA "{schema}" TO "{role}"'))
            conn.execute(text(f'GRANT INSERT ON "{schema}".retrieval_audit_log TO "{role}"'))
            conn.execute(text(f'GRANT UPDATE ON "{schema}".tenants TO "{role}"'))
            conn.execute(text(f'GRANT USAGE ON ALL SEQUENCES IN SCHEMA "{schema}" TO "{role}"'))

        @event.listens_for(owner, "checkout")
        def owner_path(connection, record, proxy):
            with connection.cursor() as cursor:
                cursor.execute(f'SET search_path TO "{schema}", public')
            connection.commit()

        runtime = create_engine(url, pool_size=4)

        @event.listens_for(runtime, "connect")
        def runtime_role(connection, record):
            with connection.cursor() as cursor:
                cursor.execute(f'SET ROLE "{role}"')
                cursor.execute(f'SET search_path TO "{schema}", public')
            connection.commit()

        runtime_sessions = sessionmaker(bind=runtime)

        def override_db():
            with runtime_sessions() as session:
                yield session

        main.app.dependency_overrides[get_db] = override_db
        main.rate_limiter = main.TenantRateLimiter(capacity=1e9, refill_rate=1e9)
        # Not entered as a context manager: lifespan would migrate the default database.
        client = TestClient(main.app)
        try:
            yield sessionmaker(bind=owner), client
        finally:
            client.close()
            main.app.dependency_overrides.pop(get_db, None)
    finally:
        if runtime is not None:
            runtime.dispose()
        with owner.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
            conn.execute(text(f'DROP ROLE IF EXISTS "{role}"'))
        owner.dispose()
