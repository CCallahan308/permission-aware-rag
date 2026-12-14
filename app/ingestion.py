import uuid
from typing import Dict, List, Optional
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.corpus import (
    ALL_USERS,
    JUNIPER_TENANT_ID,
    KESTREL_TENANT_ID,
    ORCHARD_TENANT_ID,
    TENANTS,
    USERS_JUNIPER,
    USERS_KESTREL,
    USERS_ORCHARD,
    build_corpus,
)
from app.embeddings import embed_texts

__all__ = [
    "JUNIPER_TENANT_ID", "KESTREL_TENANT_ID", "ORCHARD_TENANT_ID", "USERS_JUNIPER", "USERS_KESTREL",
    "USERS_ORCHARD", "ingest_document_with_chunks", "seed_synthetic_company_corpus", "seed_tenants_and_users",
]


def seed_tenants_and_users(db: Session) -> None:
    for tenant in TENANTS:
        db.execute(
            text("""
                INSERT INTO tenants (id, name, subdomain)
                VALUES (:id, :name, :subdomain)
                ON CONFLICT (id) DO NOTHING;
            """),
            {"id": str(tenant.id), "name": tenant.name, "subdomain": tenant.code},
        )
    for user in ALL_USERS:
        db.execute(
            text("""
                INSERT INTO users (id, tenant_id, email, role, clearance_level)
                VALUES (:id, :tenant_id, :email, :role, :clearance_level)
                ON CONFLICT (id) DO UPDATE SET
                    role = EXCLUDED.role,
                    clearance_level = EXCLUDED.clearance_level;
            """),
            {
                "id": str(user["id"]),
                "tenant_id": str(user["tenant_id"]),
                "email": user["email"],
                "role": user["role"],
                "clearance_level": user["clearance_level"],
            },
        )
    db.commit()


def ingest_document_with_chunks(
    db: Session,
    tenant_id: UUID,
    title: str,
    document_type: str,
    classification_level: int,
    allowed_roles: List[str],
    chunk_contents: List[str],
    embeddings: Optional[List[List[float]]] = None,
    document_id: Optional[UUID] = None,
    chunk_ids: Optional[List[UUID]] = None,
    commit: bool = True,
) -> UUID:
    if chunk_ids is not None and len(chunk_ids) != len(chunk_contents):
        raise ValueError("chunk_ids must have one id per chunk")
    doc_id = document_id or uuid.uuid4()

    db.execute(
        text("""
            INSERT INTO documents (
                id, tenant_id, title, document_type, classification_level, allowed_roles
            ) VALUES (
                :id, :tenant_id, :title, :document_type, :classification_level, :allowed_roles
            );
        """),
        {
            "id": str(doc_id),
            "tenant_id": str(tenant_id),
            "title": title,
            "document_type": document_type,
            "classification_level": classification_level,
            "allowed_roles": allowed_roles,
        },
    )

    if embeddings is None:
        embeddings = embed_texts(chunk_contents)

    for idx, (content, emb) in enumerate(zip(chunk_contents, embeddings)):
        chunk_id = chunk_ids[idx] if chunk_ids is not None else uuid.uuid4()
        emb_str = f"[{','.join(str(float(x)) for x in emb)}]"
        db.execute(
            text("""
                INSERT INTO document_chunks (
                    id, document_id, tenant_id, chunk_index, content, embedding, allowed_roles, classification_level
                ) VALUES (
                    :id, :document_id, :tenant_id, :chunk_index, :content, CAST(:embedding AS vector), :allowed_roles, :classification_level
                );
            """),
            {
                "id": str(chunk_id),
                "document_id": str(doc_id),
                "tenant_id": str(tenant_id),
                "chunk_index": idx,
                "content": content,
                "embedding": emb_str,
                "allowed_roles": allowed_roles,
                "classification_level": classification_level,
            },
        )
    if commit:
        db.commit()
    return doc_id


def seed_synthetic_company_corpus(db: Session) -> Dict[str, int]:
    """Load the seeded three-company corpus (about 300 documents, 2 chunks each).

    Idempotent: documents already present (same stable id) are skipped.
    """
    seed_tenants_and_users(db)
    existing = {row[0] for row in db.execute(text("SELECT id FROM documents")).all()}
    documents = [doc for doc in build_corpus() if doc.document_id not in existing]
    contents = [chunk.content for doc in documents for chunk in doc.chunks]
    vectors = embed_texts(contents) if contents else []
    offset = 0
    for doc in documents:
        count = len(doc.chunks)
        ingest_document_with_chunks(
            db=db,
            tenant_id=doc.tenant_id,
            title=doc.title,
            document_type=doc.doc_type,
            classification_level=doc.classification_level,
            allowed_roles=list(doc.allowed_roles),
            chunk_contents=[chunk.content for chunk in doc.chunks],
            embeddings=vectors[offset:offset + count],
            document_id=doc.document_id,
            chunk_ids=[chunk.chunk_id for chunk in doc.chunks],
            commit=False,
        )
        offset += count
    db.commit()
    return {"documents_ingested": len(documents), "chunks_ingested": len(contents)}
