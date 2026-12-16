"""Retrieval, leakage and abstention eval over the seeded three-company corpus.

Configurations:

* ``no_access_filter``: rank all 606 chunks with no tenant or role filter. An
  unsafe baseline that shows what the access controls prevent.
* ``python_acl_filter``: the same vectors, filtered in Python before ranking.
* ``postgres_rls``: the real FastAPI app on PostgreSQL row-level security,
  end to end (retrieval, context assembly, generation, citation checks).

Optional, run when their service is available (otherwise the summary lists
them as "not yet run"): ``--embedding fastembed`` (bge-small), ``--kev-judge``,
``--kev-gate`` (a Kev server at KEV_URL) and ``--generation ollama``.

The abstain threshold (``min_similarity``) is chosen on the dev split and
applied once to the test split. All reported metrics are test split.

Run: python -m evals.run_eval --database-url "$TEST_DATABASE_URL"
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import statistics
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"
RUNS = RESULTS / "runs"
QUERIES = Path(__file__).with_name("queries.jsonl")
TOP_K = 5
GRID = [round(i / 100, 2) for i in range(0, 101)]
PLANNED = (
    ("no_access_filter", "No access filter (unsafe baseline)"),
    ("python_acl_filter", "Python ACL filter, hashing vectors"),
    ("postgres_rls", "PostgreSQL RLS app, hashing vectors"),
    ("postgres_rls_bge", "PostgreSQL RLS app, bge-small vectors"),
    ("postgres_rls_bge_kev_judge", "+ Kev relevance judge"),
    ("postgres_rls_bge_kev_gate", "+ Kev answer gate"),
    ("postgres_rls_bge_ollama", "+ Ollama generation"),
)


@dataclass
class Ranked:
    ids: list[str]
    sims: list[float]
    latency_ms: float | None = None


def load_queries() -> list[dict]:
    return [json.loads(line) for line in QUERIES.read_text(encoding="utf-8").splitlines() if line.strip()]


def user_for(row: dict) -> dict:
    from app.corpus import ALL_USERS

    return next(user for user in ALL_USERS if str(user["id"]) == row["user_id"])


def cosine_rank(query_vec, chunks, vectors) -> Ranked:
    scored = sorted(((sum(a * b for a, b in zip(query_vec, vec)), str(chunk.chunk_id)) for chunk, vec in zip(chunks, vectors)),
                    key=lambda item: (-item[0], item[1]))[:TOP_K]
    return Ranked([cid for _, cid in scored], [sim for sim, _ in scored])


def python_rankings(rows, embed, filtered: bool) -> dict[str, Ranked]:
    from app.corpus import build_corpus, can_read

    chunks = [chunk for doc in build_corpus() for chunk in doc.chunks]
    vectors = embed([chunk.content for chunk in chunks])
    out = {}
    for row, qvec in zip(rows, embed([row["query"] for row in rows])):
        user = user_for(row)
        pairs = [(c, v) for c, v in zip(chunks, vectors) if not filtered or can_read(user, c)]
        start = time.perf_counter()
        ranked = cosine_rank(qvec, [c for c, _ in pairs], [v for _, v in pairs])
        ranked.latency_ms = (time.perf_counter() - start) * 1000
        out[row["id"]] = ranked
    return out


def token(row: dict) -> str:
    from app.security import create_access_token

    user = user_for(row)
    return create_access_token(user_id=user["id"], tenant_id=user["tenant_id"], roles=[user["role"]],
                               clearance=user["clearance_level"], email=user["email"])


def call(client, row, **body) -> tuple[dict, float]:
    start = time.perf_counter()
    response = client.post("/api/v1/retrieve", json={"query": row["query"], "top_k": TOP_K, **body},
                           headers={"Authorization": f"Bearer {token(row)}"})
    elapsed = (time.perf_counter() - start) * 1000
    if response.status_code != 200:
        raise RuntimeError(f"{row['id']}: HTTP {response.status_code} {response.text[:200]}")
    return response.json(), elapsed


def app_rankings(client, rows) -> dict[str, Ranked]:
    out = {}
    for row in rows:
        body, elapsed = call(client, row, min_similarity=0.0)
        out[row["id"]] = Ranked([c["chunk_id"] for c in body["chunks"]], [c["similarity"] for c in body["chunks"]], elapsed)
    return out


def acl_map():
    from app.corpus import build_corpus

    return {str(chunk.chunk_id): chunk for doc in build_corpus() for chunk in doc.chunks}


def decide(ranked: Ranked, threshold: float) -> str | None:
    """Top-1 chunk if it clears the threshold, else None (abstain)."""
    return ranked.ids[0] if ranked.ids and ranked.sims[0] >= threshold else None


def outcome_correct(row, ranked, threshold) -> bool:
    top = decide(ranked, threshold)
    return top == row["answer_chunk_id"] if row["answerable"] else top is None


def sweep(rows, rankings) -> tuple[float, list[dict]]:
    table = []
    for t in GRID:
        correct = sum(outcome_correct(row, rankings[row["id"]], t) for row in rows)
        table.append({"threshold": t, "correct": correct, "n": len(rows)})
    best = max(table, key=lambda r: (r["correct"], -r["threshold"]))
    return best["threshold"], table


def pct(numerator: float, denominator: float) -> float | None:
    return None if denominator == 0 else round(100.0 * numerator / denominator, 1)


def retrieval_metrics(rows, rankings, threshold) -> dict:
    from app.corpus import can_read

    acl = acl_map()
    answerable = [r for r in rows if r["answerable"]]
    unanswerable = [r for r in rows if not r["answerable"]]
    hits, rr, leaks, bait = 0, 0.0, 0, 0
    for row in rows:
        ranked = rankings[row["id"]]
        user = user_for(row)
        if any(not can_read(user, acl[cid]) for cid in ranked.ids):
            leaks += 1
        if set(ranked.ids) & set(row["forbidden_chunk_ids"]):
            bait += 1
        if row["answerable"] and row["answer_chunk_id"] in ranked.ids:
            hits += 1
            rr += 1 / (ranked.ids.index(row["answer_chunk_id"]) + 1)
    abstained_u = sum(decide(rankings[r["id"]], threshold) is None for r in unanswerable)
    abstained_a = sum(decide(rankings[r["id"]], threshold) is None for r in answerable)
    correct_a = sum(decide(rankings[r["id"]], threshold) == r["answer_chunk_id"] for r in answerable)
    latencies = [rankings[r["id"]].latency_ms for r in rows if rankings[r["id"]].latency_ms is not None]
    return {
        "n_test": len(rows), "n_test_answerable": len(answerable), "n_test_unanswerable": len(unanswerable),
        "recall_at_5": pct(hits, len(answerable)), "mrr_at_5": round(rr / len(answerable), 3) if answerable else None,
        "queries_with_unauthorized_chunk_pct": pct(leaks, len(rows)),
        "queries_with_near_duplicate_or_hidden_answer_pct": pct(bait, len(rows)),
        "threshold": threshold,
        "abstain_recall_pct": pct(abstained_u, len(unanswerable)),
        "abstain_precision_pct": pct(abstained_u, abstained_u + abstained_a),
        "answerable_abstained_pct": pct(abstained_a, len(answerable)),
        "answerable_top1_correct_pct": pct(correct_a, len(answerable)),
        "retrieval_latency_p50_ms": round(statistics.median(latencies), 2) if latencies else None,
        "retrieval_latency_p95_ms": round(sorted(latencies)[max(0, math.ceil(0.95 * len(latencies)) - 1)], 2) if latencies else None,
    }


def end_to_end(client, rows, threshold) -> tuple[dict, list[dict]]:
    """Ask each test question with min_similarity set and generation on."""
    from app.corpus import can_read

    acl = acl_map()
    records, latencies = [], []
    for row in rows:
        body, elapsed = call(client, row, min_similarity=threshold, generate_answer=True)
        latencies.append(elapsed)
        cited = [str(cid) for cid in body.get("cited_chunk_ids") or []]
        abstained = not cited
        records.append({
            "id": row["id"], "answerable": row["answerable"], "abstained": abstained,
            "cited_correct": row["answer_chunk_id"] in cited,
            "citation_passed": body.get("citation_verification_passed"),
            "cited_unauthorized": sum(not can_read(user_for(row), acl[cid]) for cid in cited),
            "relevance_judge": body.get("relevance_judge"), "gate_p": body.get("answer_gate_probability"),
            "latency_ms": round(elapsed, 2),
        })
    answerable = [r for r in records if r["answerable"]]
    unanswerable = [r for r in records if not r["answerable"]]
    abstained_u = sum(r["abstained"] for r in unanswerable)
    abstained_a = sum(r["abstained"] for r in answerable)
    latencies.sort()
    return {
        "e2e_answer_cites_correct_source_pct": pct(sum(r["cited_correct"] for r in answerable), len(answerable)),
        "e2e_abstain_recall_pct": pct(abstained_u, len(unanswerable)),
        "e2e_abstain_precision_pct": pct(abstained_u, abstained_u + abstained_a),
        "e2e_citation_check_pass_pct": pct(sum(bool(r["citation_passed"]) for r in records), len(records)),
        "e2e_cited_unauthorized_chunks": sum(r["cited_unauthorized"] for r in records),
        "e2e_latency_p50_ms": round(statistics.median(latencies), 2),
        "e2e_latency_p95_ms": round(latencies[max(0, math.ceil(0.95 * len(latencies)) - 1)], 2),
    }, records


def save_run(name, label, metrics, extra):
    RUNS.mkdir(parents=True, exist_ok=True)
    payload = {"name": name, "label": label, "metrics": metrics, **extra}
    (RUNS / f"{name}.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def fmt(value, suffix="") -> str:
    return "n/a" if value is None else f"{value}{suffix}"


def write_summary() -> None:
    runs = {path.stem: json.loads(path.read_text()) for path in sorted(RUNS.glob("*.json"))}
    lines = [
        "# Retrieval eval: test split",
        "",
        "Generated by `python -m evals.run_eval`. Numbers come from real runs; rows marked "
        "\"not yet run\" need a service this run did not have (bge-small weights, a Kev server or Ollama).",
        "",
        "| Configuration | Recall@5 | MRR@5 | Queries with an unauthorized chunk in top 5 | Abstain recall | Abstain precision "
        "| Answer cites correct source | p50 / p95 ms |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name, label in PLANNED:
        run = runs.get(name)
        if run is None:
            lines.append(f"| {label} | not yet run | | | | | | |")
            continue
        m = run["metrics"]
        correct = m.get("e2e_answer_cites_correct_source_pct", m.get("answerable_top1_correct_pct"))
        recall = m.get("e2e_abstain_recall_pct", m.get("abstain_recall_pct"))
        precision = m.get("e2e_abstain_precision_pct", m.get("abstain_precision_pct"))
        p50 = m.get("e2e_latency_p50_ms", m.get("retrieval_latency_p50_ms"))
        p95 = m.get("e2e_latency_p95_ms", m.get("retrieval_latency_p95_ms"))
        lines.append(f"| {label} | {fmt(m['recall_at_5'], '%')} | {fmt(m['mrr_at_5'])} | "
                     f"{fmt(m['queries_with_unauthorized_chunk_pct'], '%')} | {fmt(recall, '%')} | {fmt(precision, '%')} | "
                     f"{fmt(correct, '%')} | {fmt(p50)} / {fmt(p95)} |")
    any_run = next(iter(runs.values()), None)
    if any_run:
        m = any_run["metrics"]
        lines += ["", f"Test split: {m['n_test']} questions ({m['n_test_answerable']} answerable, "
                      f"{m['n_test_unanswerable']} asking for records the identity may not read). "
                      f"Abstain threshold chosen on the dev split."]
    (RESULTS / "eval_summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--database-url", default=os.getenv("EVAL_DATABASE_URL") or os.getenv("TEST_DATABASE_URL"))
    parser.add_argument("--embedding", choices=("hashing", "fastembed"), default="hashing")
    parser.add_argument("--kev-judge", type=float, help="Run with the Kev relevance judge at this threshold")
    parser.add_argument("--kev-gate", type=float, help="Run with the Kev answer gate at this threshold")
    parser.add_argument("--generation", choices=("deterministic", "ollama"), default="deterministic")
    parser.add_argument("--summary-only", action="store_true", help="Rebuild results/eval_summary.md from saved runs")
    args = parser.parse_args()
    if args.summary_only:
        write_summary()
        return
    os.environ["EMBEDDING_PROVIDER"] = args.embedding
    os.environ["GENERATION_PROVIDER"] = args.generation

    from app import main as app_main
    from app.embeddings import embed_texts
    from app.ingestion import seed_synthetic_company_corpus
    from app.kev import KevSettings
    from app.providers import provider_from_env

    rows = load_queries()
    dev = [r for r in rows if r["split"] == "dev"]
    test = [r for r in rows if r["split"] == "test"]
    suffix = "" if args.embedding == "hashing" else "_bge"
    env = {"python": platform.python_version(), "machine": platform.machine(), "cpus": os.cpu_count(),
           "embedding": args.embedding, "generation": args.generation}

    plain_run = args.kev_judge is None and args.kev_gate is None and args.generation == "deterministic"
    if plain_run:
        for name, filtered in (("no_access_filter", False), ("python_acl_filter", True)):
            rankings = python_rankings(rows, embed_texts, filtered)
            threshold, _ = sweep(dev, rankings)
            label = dict(PLANNED).get(name + suffix, name + suffix)
            save_run(name + suffix, label, retrieval_metrics(test, rankings, threshold), {"environment": env})

    if not args.database_url:
        print("No --database-url (or EVAL_DATABASE_URL/TEST_DATABASE_URL): skipped the PostgreSQL RLS app run.")
        write_summary()
        return

    from evals.harness import isolated_app

    name = "postgres_rls" + suffix
    if args.kev_judge is not None:
        name += "_kev_judge"
    if args.kev_gate is not None:
        name += "_kev_gate"
    if args.generation == "ollama":
        name += "_ollama"
    base = KevSettings.from_env()
    app_main.kev_settings = KevSettings(base.url, base.api_key, base.timeout_s, args.kev_judge, args.kev_gate)
    app_main.generation_provider = provider_from_env()
    with isolated_app(args.database_url) as (owner_sessions, client):
        with owner_sessions() as session:
            seeded = seed_synthetic_company_corpus(session)
        rankings = app_rankings(client, rows)
        threshold, table = sweep(dev, rankings)
        metrics = retrieval_metrics(test, rankings, threshold)
        e2e, records = end_to_end(client, test, threshold)
        metrics.update(e2e)
        python_filtered = python_rankings(rows, embed_texts, True)
        # Compare scores, not order: equal scores may tie-break differently. pgvector
        # stores float32, so allow 1e-5 for rounding.
        same = sum(len(python_filtered[r["id"]].sims) == len(rankings[r["id"]].sims)
                   and all(abs(x - y) < 1e-5 for x, y in zip(python_filtered[r["id"]].sims, rankings[r["id"]].sims))
                   for r in rows)
    RESULTS.mkdir(exist_ok=True)
    with (RESULTS / f"threshold_sweep_{name}.csv").open("w", encoding="utf-8") as handle:
        handle.write("threshold,dev_correct,dev_n\n")
        handle.writelines(f"{r['threshold']},{r['correct']},{r['n']}\n" for r in table)
    (RESULTS / f"per_query_{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    label = dict(PLANNED).get(name, name)
    save_run(name, label, metrics, {"environment": env, "seeded": seeded,
                                    "rls_top5_scores_match_python_filter": f"{same}/{len(rows)}"})
    write_summary()
    print(json.dumps(metrics, indent=2))
    print(f"RLS top-5 similarity scores match the Python filter for {same}/{len(rows)} questions.")


if __name__ == "__main__":
    main()
