"""The seeded three-company corpus and the hashing embedder."""

import math
from collections import Counter

import pytest
from sqlalchemy import text

from app import corpus, embeddings
from app.corpus import ALL_USERS, TENANTS, build_corpus, can_read
from app.ingestion import seed_synthetic_company_corpus
from tests.conftest import token_for


def test_corpus_shape_and_stable_ids():
    documents = build_corpus()
    assert len(documents) == len(corpus.TOPICS) * len(TENANTS) == 303
    assert build_corpus() == documents  # seeded, so identical on every build
    chunk_ids = [chunk.chunk_id for doc in documents for chunk in doc.chunks]
    assert len(chunk_ids) == len(set(chunk_ids)) == 606
    assert Counter(doc.doc_type for doc in documents)["board_minutes"] == 30


def test_each_topic_has_a_different_answer_per_tenant():
    by_topic = {}
    for doc in build_corpus():
        by_topic.setdefault(doc.topic, set()).add(doc.value)
    assert all(len(values) == len(TENANTS) for values in by_topic.values())


def test_no_healthcare_wording_in_corpus():
    words = ("patient", "hospital", "clinical", "nurse", "physician", "diagnos", "medical")
    text_blob = " ".join(chunk.content.lower() for doc in build_corpus() for chunk in doc.chunks)
    assert not [word for word in words if word in text_blob]


def test_access_rules_match_the_role_matrix():
    documents = build_corpus()
    employee = next(user for user in ALL_USERS if user["role"] == "employee" and user["tenant_id"] == TENANTS[0].id)
    readable = {doc.doc_type for doc in documents for chunk in doc.chunks if can_read(employee, chunk)}
    assert readable == {"hr_policy", "it_runbook", "sales_playbook"}
    executive = next(user for user in ALL_USERS if user["role"] == "executive" and user["tenant_id"] == TENANTS[0].id)
    assert any(can_read(executive, chunk) for doc in documents if doc.doc_type == "board_minutes" for chunk in doc.chunks)
    foreign = [chunk for doc in documents if doc.tenant_id != employee["tenant_id"] for chunk in doc.chunks]
    assert not any(can_read(executive, chunk) for chunk in foreign)


def test_hashing_embedding_is_unit_length_and_deterministic():
    first = embeddings.hashing_embedding("How many vacation days do I get?")
    assert first == embeddings.hashing_embedding("How many vacation days do I get?")
    assert len(first) == 384
    assert math.isclose(math.sqrt(sum(x * x for x in first)), 1.0, rel_tol=1e-9)
    empty = embeddings.hashing_embedding("the of a")
    assert empty[0] == 1.0 and sum(abs(x) for x in empty) == 1.0


def test_embedding_provider_rejects_unknown_value(monkeypatch):
    monkeypatch.setenv("EMBEDDING_PROVIDER", "magic")
    with pytest.raises(ValueError):
        embeddings.embed_texts(["x"])


def test_seeded_corpus_respects_rls_for_every_identity(seeded_database, client, monkeypatch):
    """Load all 606 chunks, then ask a broad question as all 18 identities."""
    monkeypatch.setenv("EMBEDDING_PROVIDER", "hashing")
    owner_sessions, _, _ = seeded_database
    with owner_sessions() as session:
        assert seed_synthetic_company_corpus(session) == {"documents_ingested": 303, "chunks_ingested": 606}
        assert seed_synthetic_company_corpus(session) == {"documents_ingested": 0, "chunks_ingested": 0}
        rows = session.execute(text(
            "SELECT id, tenant_id, allowed_roles, classification_level FROM document_chunks")).all()
    acl = {str(row.id): row for row in rows}
    monkeypatch.setattr("app.main.embed_text", embeddings.hashing_embedding)
    for user in ALL_USERS:
        response = client.post(
            "/api/v1/retrieve",
            json={"query": "board minutes salary band revenue policy runbook", "top_k": 50, "min_similarity": 0.0},
            headers={"Authorization": f"Bearer {token_for(user)}"},
        )
        assert response.status_code == 200, response.text
        returned = [acl[chunk["chunk_id"]] for chunk in response.json()["chunks"]]
        assert returned, user["email"]
        for row in returned:
            assert row.tenant_id == user["tenant_id"]
            assert user["role"] in row.allowed_roles
            assert row.classification_level <= user["clearance_level"]
