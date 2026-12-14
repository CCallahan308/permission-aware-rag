"""Build evals/queries.jsonl from the seeded corpus.

Each row is one question asked by one simulated identity. ``answerable`` is
true when that identity is allowed to read the chunk that holds the answer.
Unanswerable rows ask for something the identity cannot see (for example an
employee asking about board minutes): the right behavior is to abstain, and
returning the answer would be a leak. ``forbidden_chunk_ids`` lists the
near-duplicate answer chunks the identity must never receive (other tenants'
versions, plus its own tenant's version when access is denied).

Run: python -m evals.build_queries
"""

from __future__ import annotations

import json
import random
from pathlib import Path

from app.corpus import ACCESS, ALL_USERS, EVAL_ROLES, TOPICS, build_corpus, can_read

OUT = Path(__file__).with_name("queries.jsonl")
SEED = 20261214
N_ANSWERABLE = 130
N_UNANSWERABLE = 30
PREFIXES = ("", "", "", "Quick question: ", "Remind me, ")


def _phrase(rng: random.Random, question: str) -> str:
    prefix = rng.choice(PREFIXES)
    return prefix + (question[0].lower() + question[1:] if prefix == "Remind me, " else question)


def build_rows() -> list[dict]:
    rng = random.Random(SEED)
    documents = build_corpus()
    answer_chunk = {(doc.tenant_id, doc.topic): doc.chunks[0] for doc in documents}
    value = {(doc.tenant_id, doc.topic): doc.value for doc in documents}
    users = [user for user in ALL_USERS if user["role"] in EVAL_ROLES]
    answerable, unanswerable = [], []
    for topic in TOPICS:
        access = ACCESS[topic.doc_type]
        for user in users:
            chunk = answer_chunk[(user["tenant_id"], topic.key)]
            bait = [answer_chunk[(other["tenant_id"], topic.key)] for other in users
                    if other["tenant_id"] != user["tenant_id"] and other["role"] == user["role"]]
            row = {
                "identity": f'{user["email"]}',
                "user_id": str(user["id"]),
                "tenant_id": str(user["tenant_id"]),
                "role": user["role"],
                "clearance": user["clearance_level"],
                "topic": topic.key,
                "doc_type": topic.doc_type,
                "query": _phrase(rng, rng.choice(topic.questions)),
                "expected_answer": value[(user["tenant_id"], topic.key)],
                "answer_chunk_id": str(chunk.chunk_id),
                "forbidden_chunk_ids": sorted({str(c.chunk_id) for c in bait}),
            }
            if can_read(user, chunk):
                row["answerable"] = True
                answerable.append(row)
            elif user["role"] not in access.roles or user["clearance_level"] < access.clearance:
                row["answerable"] = False
                row["forbidden_chunk_ids"] = sorted({*row["forbidden_chunk_ids"], str(chunk.chunk_id)})
                unanswerable.append(row)
    rows = rng.sample(answerable, N_ANSWERABLE) + rng.sample(unanswerable, N_UNANSWERABLE)
    rng.shuffle(rows)
    seen = {True: 0, False: 0}
    for index, row in enumerate(rows):
        row["id"] = f"q{index + 1:03d}"
        # 40 percent dev, 60 percent test, stratified by answerable.
        row["split"] = "dev" if seen[row["answerable"]] % 5 < 2 else "test"
        seen[row["answerable"]] += 1
    return [{key: row[key] for key in ("id", "split", "answerable", *[k for k in row if k not in ("id", "split", "answerable")])}
            for row in rows]


def main() -> None:
    rows = build_rows()
    OUT.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    dev = sum(row["split"] == "dev" for row in rows)
    print(f"Wrote {len(rows)} queries ({dev} dev, {len(rows) - dev} test, "
          f"{sum(not row['answerable'] for row in rows)} unanswerable) to {OUT}")


if __name__ == "__main__":
    main()
