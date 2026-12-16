"""Kev relevance judge and answer gate, and the Ollama provider. Network is mocked."""

import io
import json
import socket
import urllib.error
from uuid import uuid4

import pytest

from app import main
from app.context import assemble_context
from app.generation import ABSTAIN_MESSAGE, GATE_UNAVAILABLE_MESSAGE, generate_grounded_response
from app.kev import KevClient, KevSettings, KevUnavailable
from app.providers import make_ollama_provider, provider_from_env
from app.schemas import ChunkResult
from tests.test_adversarial_security import chunk_ids, retrieve


def settings(judge=None, gate=None):
    return KevSettings(url="http://kev.test", api_key="k", timeout_s=2.0, judge_threshold=judge, gate_threshold=gate)


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def opener_returning(payload, seen=None):
    def opener(request, timeout):
        if seen is not None:
            seen.append((request, timeout))
        return FakeResponse(json.dumps(payload).encode())
    return opener


def failing_opener(error):
    def opener(request, timeout):
        raise error
    return opener


def test_judge_sends_one_request_and_reads_noul_probabilities():
    seen = []
    client = KevClient(settings(), opener_returning({"answers": {"p1": {"type": "noul", "noul": 0.9},
                                                                  "p2": {"type": "noul", "noul": 0.1}}}, seen))
    assert client.judge_relevance("pto?", ["PTO is 20 days.", "Laptops every 3 years."]) == [0.9, 0.1]
    request, timeout = seen[0]
    body = json.loads(request.data)
    assert len(seen) == 1 and timeout == 2.0
    assert request.full_url == "http://kev.test/v1/systemone"
    assert request.headers["Authorization"] == "Bearer k"
    assert set(body["questions"]) == {"p1", "p2"} and body["questions"]["p1"]["type"] == "noul"


def test_judge_only_sends_the_window_and_scores_the_rest_zero():
    answers = {f"p{i}": {"noul": 0.8} for i in range(1, 9)}
    seen = []
    scores = KevClient(settings(), opener_returning({"answers": answers}, seen)).judge_relevance("q", ["x"] * 10)
    assert scores == [0.8] * 8 + [0.0, 0.0]
    assert len(json.loads(seen[0][0].data)["questions"]) == 8


@pytest.mark.parametrize("payload", [{}, {"answers": {"answerable": {"noul": 1.5}}},
                                     {"answers": {"answerable": {"noul": True}}}, {"answers": []}])
def test_malformed_kev_answers_raise(payload):
    with pytest.raises(KevUnavailable):
        KevClient(settings(), opener_returning(payload)).answerable("q", "ctx")


@pytest.mark.parametrize("error", [urllib.error.URLError("down"), socket.timeout(), ConnectionResetError()])
def test_network_failures_raise_kev_unavailable(error):
    with pytest.raises(KevUnavailable):
        KevClient(settings(), failing_opener(error)).answerable("q", "ctx")


def test_settings_validate_thresholds(monkeypatch):
    monkeypatch.setenv("KEV_GATE_THRESHOLD", "1.2")
    with pytest.raises(ValueError):
        KevSettings.from_env()
    monkeypatch.setenv("KEV_GATE_THRESHOLD", "")
    monkeypatch.setenv("KEV_TIMEOUT_S", "abc")
    with pytest.raises(ValueError):
        KevSettings.from_env()


class FakeKev:
    judge_scores = None
    gate = None
    fail = False

    def __init__(self, _settings):
        pass

    def judge_relevance(self, query, passages):
        if self.fail:
            raise KevUnavailable("down")
        return self.judge_scores(passages)

    def answerable(self, query, context):
        if self.fail:
            raise KevUnavailable("down")
        return self.gate


@pytest.fixture
def fake_kev(monkeypatch):
    kev = type("Kev", (FakeKev,), {})
    monkeypatch.setattr(main, "KevClient", kev)
    return kev


def test_judge_drops_low_scoring_authorized_chunks(client, kestrel_manager_token, seeded_database, fake_kev, monkeypatch):
    known = seeded_database[2]
    monkeypatch.setattr(main, "kev_settings", settings(judge=0.5))
    fake_kev.judge_scores = staticmethod(lambda passages: [0.9 if "travel policy" in p else 0.1 for p in passages])
    response = retrieve(client, kestrel_manager_token)
    assert response["relevance_judge"] == "applied"
    assert chunk_ids(response) == {known["policy"]}
    assert response["total_matched"] == 3


def test_judge_failure_keeps_authorized_chunks_and_says_so(client, kestrel_manager_token, seeded_database, fake_kev, monkeypatch):
    known = seeded_database[2]
    monkeypatch.setattr(main, "kev_settings", settings(judge=0.5))
    fake_kev.fail = True
    response = retrieve(client, kestrel_manager_token)
    assert response["relevance_judge"] == "unavailable"
    assert chunk_ids(response) == {known[name] for name in ("policy", "standup", "review")}


def test_gate_abstains_below_threshold(client, kestrel_manager_token, fake_kev, monkeypatch):
    monkeypatch.setattr(main, "kev_settings", settings(gate=0.6))
    fake_kev.gate = 0.2
    response = retrieve(client, kestrel_manager_token, generate_answer=True)
    assert response["abstained"] is True
    assert response["answer"] == ABSTAIN_MESSAGE
    assert response["answer_gate_probability"] == 0.2


def test_gate_passes_above_threshold(client, kestrel_manager_token, fake_kev, monkeypatch):
    monkeypatch.setattr(main, "kev_settings", settings(gate=0.6))
    fake_kev.gate = 0.95
    response = retrieve(client, kestrel_manager_token, generate_answer=True)
    assert response["abstained"] is False
    assert response["citation_verification_passed"] is True
    assert response["cited_chunk_ids"]


def test_gate_failure_fails_closed(client, kestrel_manager_token, fake_kev, monkeypatch):
    monkeypatch.setattr(main, "kev_settings", settings(gate=0.6))
    fake_kev.fail = True
    response = retrieve(client, kestrel_manager_token, generate_answer=True)
    assert response["abstained"] is True
    assert response["answer"] == GATE_UNAVAILABLE_MESSAGE
    assert response["cited_chunk_ids"] == []


def test_gates_off_by_default(client, kestrel_manager_token, monkeypatch):
    monkeypatch.setattr(main, "kev_settings", settings())
    monkeypatch.setattr(main, "KevClient", None)  # would raise if called
    response = retrieve(client, kestrel_manager_token, generate_answer=True)
    assert response["relevance_judge"] == "off"
    assert response["abstained"] is None


def make_context():
    chunk = ChunkResult(chunk_id=uuid4(), document_id=uuid4(), content="PTO is 20 days per year.", similarity=0.9)
    return chunk, assemble_context([chunk])


def test_ollama_answer_goes_through_citation_verification():
    chunk, context = make_context()
    seen = []
    provider = make_ollama_provider("http://ollama.test", "m", 5.0,
                                    opener_returning({"response": f"You get 20 days. [{chunk.chunk_id}]"}, seen))
    response = generate_grounded_response("pto?", context, [chunk], provider=provider)
    assert response.citation_verification_passed and response.cited_chunk_ids == [chunk.chunk_id]
    body = json.loads(seen[0][0].data)
    assert body["stream"] is False and str(chunk.chunk_id) in body["prompt"]


def test_ollama_fabricated_citation_is_suppressed():
    chunk, context = make_context()
    provider = make_ollama_provider("http://ollama.test", "m", 5.0, opener_returning({"response": f"20 days. [{uuid4()}]"}))
    response = generate_grounded_response("pto?", context, [chunk], provider=provider)
    assert response.citation_verification_passed is False and response.is_refusal


@pytest.mark.parametrize("error", [socket.timeout(), urllib.error.URLError("refused")])
def test_ollama_outage_returns_unavailable_without_retry(error):
    chunk, context = make_context()
    calls = []

    def opener(request, timeout):
        calls.append(1)
        raise error

    response = generate_grounded_response("pto?", context, [chunk], provider=make_ollama_provider("http://x", "m", 1.0, opener))
    assert response.is_refusal and "unavailable" in response.answer and len(calls) == 1


def test_provider_from_env(monkeypatch):
    monkeypatch.delenv("GENERATION_PROVIDER", raising=False)
    assert provider_from_env() is None
    monkeypatch.setenv("GENERATION_PROVIDER", "ollama")
    assert callable(provider_from_env())
    monkeypatch.setenv("GENERATION_PROVIDER", "gpt")
    with pytest.raises(ValueError):
        provider_from_env()
