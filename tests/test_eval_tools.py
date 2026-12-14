"""The committed question set and the eval's decision logic."""

import json

from evals import build_queries, run_eval
from evals.run_eval import Ranked


def test_committed_queries_match_the_generator():
    committed = [json.loads(line) for line in build_queries.OUT.read_text().splitlines()]
    assert committed == build_queries.build_rows()
    assert len(committed) == 160
    assert sum(not row["answerable"] for row in committed) == 30
    assert {row["split"] for row in committed} == {"dev", "test"}


def test_unanswerable_rows_list_the_hidden_answer_as_forbidden():
    for row in build_queries.build_rows():
        if not row["answerable"]:
            assert row["answer_chunk_id"] in row["forbidden_chunk_ids"]
        else:
            assert row["answer_chunk_id"] not in row["forbidden_chunk_ids"]


def test_decide_and_sweep_pick_the_best_dev_threshold():
    rows = [
        {"id": "a", "answerable": True, "answer_chunk_id": "x"},
        {"id": "b", "answerable": False, "answer_chunk_id": "y"},
    ]
    rankings = {"a": Ranked(["x"], [0.6]), "b": Ranked(["z"], [0.3])}
    threshold, table = run_eval.sweep(rows, rankings)
    assert 0.3 < threshold <= 0.6
    assert max(row["correct"] for row in table) == 2
    assert run_eval.decide(Ranked([], []), 0.0) is None


def test_pct_handles_empty_denominator():
    assert run_eval.pct(1, 0) is None
    assert run_eval.pct(1, 3) == 33.3
