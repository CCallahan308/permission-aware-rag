"""Optional Kev decision gates (https://github.com/jaredpalmer/kev).

Kev answers typed questions with calibrated probabilities. This service uses
two Noul (yes/no) questions against a Kev server you run yourself:

* relevance judge: one request scores every retrieved, already-authorized
  passage; passages below ``KEV_JUDGE_THRESHOLD`` are dropped. Kev can only
  remove passages, never add one, so it cannot widen access.
* answer gate: one request asks whether the assembled context answers the
  query; below ``KEV_GATE_THRESHOLD`` the service abstains.

Both are off unless their threshold is set. Failure policy: if the judge is
unavailable, retrieval continues unfiltered and the response says so; if the
gate is unavailable, the service refuses (fails closed). No retries.
Kev 4B is validated to 8,192 tokens, so only the top passages are sent.
"""

from __future__ import annotations

import json
import os
import socket
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Optional, Sequence

MAX_PASSAGES = 8
MAX_PASSAGE_CHARS = 1200


class KevUnavailable(RuntimeError):
    """Kev could not be reached or returned something unusable."""


@dataclass(frozen=True)
class KevSettings:
    url: str
    api_key: Optional[str]
    timeout_s: float
    judge_threshold: Optional[float]
    gate_threshold: Optional[float]

    @classmethod
    def from_env(cls) -> "KevSettings":
        return cls(
            url=os.getenv("KEV_URL", "http://127.0.0.1:8009").rstrip("/"),
            api_key=os.getenv("KEV_API_KEY") or None,
            timeout_s=_bounded_float(os.getenv("KEV_TIMEOUT_S", "10"), "KEV_TIMEOUT_S", 0.1, 120.0),
            judge_threshold=_threshold(os.getenv("KEV_JUDGE_THRESHOLD")),
            gate_threshold=_threshold(os.getenv("KEV_GATE_THRESHOLD")),
        )


def _bounded_float(raw: str, name: str, low: float, high: float) -> float:
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number") from None
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return value


def _threshold(raw: Optional[str]) -> Optional[float]:
    if raw is None or not raw.strip():
        return None
    return _bounded_float(raw, "Kev threshold", 0.0, 1.0)


class KevClient:
    def __init__(self, settings: KevSettings, opener=urllib.request.urlopen):
        self.settings = settings
        self._open = opener

    def _ask(self, state: str, questions: dict) -> dict:
        body = json.dumps({"state": state, "model": "kev-latest", "questions": questions}).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.settings.api_key:
            headers["Authorization"] = f"Bearer {self.settings.api_key}"
        request = urllib.request.Request(f"{self.settings.url}/v1/systemone", data=body, headers=headers, method="POST")
        try:
            with self._open(request, timeout=self.settings.timeout_s) as response:
                payload = json.loads(response.read(1_000_000).decode("utf-8"))
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError, ValueError) as error:
            raise KevUnavailable(f"Kev request failed: {type(error).__name__}") from None
        answers = payload.get("answers") if isinstance(payload, dict) else None
        if not isinstance(answers, dict):
            raise KevUnavailable("Kev response has no answers")
        probabilities = {}
        for qid in questions:
            answer = answers.get(qid)
            value = answer.get("noul") if isinstance(answer, dict) else None
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0.0 <= float(value) <= 1.0:
                raise KevUnavailable(f"Kev answer for {qid} is not a probability")
            probabilities[qid] = float(value)
        return probabilities

    def judge_relevance(self, query: str, passages: Sequence[str]) -> list[float]:
        """Probability that each passage helps answer the query, in order."""
        if not passages:
            return []
        shown = [passage[:MAX_PASSAGE_CHARS] for passage in passages[:MAX_PASSAGES]]
        state = f"Question: {query}\n\n" + "\n\n".join(f"Passage {i + 1}:\n{p}" for i, p in enumerate(shown))
        questions = {
            f"p{i + 1}": {
                "type": "noul",
                "instructions": f"Does passage {i + 1} contain information that helps answer the question?",
                "criteria": {"true": "The passage states a fact the question asks for.",
                             "false": "The passage is off topic or only shares words with the question."},
            }
            for i in range(len(shown))
        }
        scores = self._ask(state, questions)
        # Passages past the window were not judged; score them 0 so they drop.
        return [scores[f"p{i + 1}"] for i in range(len(shown))] + [0.0] * (len(passages) - len(shown))

    def answerable(self, query: str, context: str) -> float:
        """Probability that the context is enough to answer the query."""
        state = f"Question: {query}\n\nContext:\n{context[:MAX_PASSAGES * MAX_PASSAGE_CHARS]}"
        return self._ask(state, {"answerable": {
            "type": "noul",
            "instructions": "Does the context contain enough information to answer the question?",
            "criteria": {"true": "The answer is stated in the context.",
                         "false": "The context is about something else or leaves the answer out."},
        }})["answerable"]
