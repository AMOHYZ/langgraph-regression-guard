"""T062 step 1: JevJudge — one typed Jev question per KPI, mapped to a Verdict."""

from __future__ import annotations

import os
from typing import Any, Protocol

import httpx

from lgcov.judge_reason import (
    ReasonStepError,
    parse_llm_reason_content,
    reason_chat_messages,
    with_fail_reason,
    with_pass_reason,
)
from lgcov.judges import KPI, JudgeInfraError, NodeState, Verdict

TIMEOUT_S = 10.0
ATTEMPTS = 2  # one try + one retry; only transport errors, timeouts and 5xx retry


class _Response(Protocol):
    status_code: int

    def json(self) -> dict[str, Any]: ...


class _PostClient(Protocol):
    def post(
        self,
        url: str,
        *,
        json: dict[str, Any],
        timeout: float,
        headers: dict[str, str],
    ) -> _Response: ...


def _question(kpi: KPI) -> dict[str, Any]:
    """One typed choice question: the rubric as text, labels as the enum criteria."""
    return {
        "type": "choice",
        "instructions": kpi.rubric,
        "criteria": {label: kpi.hint(label) for label in kpi.labels},
    }


def choice_request(
    kpi: KPI, model: str, node_input: NodeState, node_output: NodeState
) -> dict[str, Any]:
    """The verdict POST body. Frozen: do not add questions or change the choice shape."""
    return {
        "model": model,
        "state": {"input": node_input, "output": node_output},
        "questions": {kpi.name: _question(kpi)},
    }


class JevJudge:
    """Scores one KPI by sending the node I/O to the Jev API as one typed question."""

    def __init__(
        self,
        kpi: KPI,
        client: _PostClient | None = None,
        model: str | None = None,
        timeout_s: float = TIMEOUT_S,
        reason_model: str | None = None,
        reason_base_url: str | None = None,
        reason_client: _PostClient | None = None,
    ) -> None:
        self.kpi = kpi
        self._client = client
        self.model = model or "jev-latest"  # T063: jev_model, pinned in lgcov.yaml
        self.timeout_s = timeout_s  # T195: jev_timeout_s; each of the ATTEMPTS gets this long
        self.reason_model = reason_model
        self.reason_base_url = reason_base_url
        self._reason_client = reason_client

    def judge(self, node_input: NodeState, node_output: NodeState) -> Verdict:
        url = os.environ.get("JEV_API_URL")
        key = os.environ.get("JEV_API_KEY")
        if not url or not key:
            raise JudgeInfraError(
                "JevJudge needs JEV_API_URL and JEV_API_KEY in the environment "
                f"(kpi '{self.kpi.name}')"
            )
        payload = choice_request(self.kpi, self.model, node_input, node_output)
        # The key never appears in payloads we log, error messages, or exceptions.
        headers = {"Authorization": f"Bearer {key}"}
        if self._client is not None:
            verdict = self._request(self._client, url, payload, headers)
        else:
            with httpx.Client() as client:  # owned per call: inject one to reuse connections
                verdict = self._request(client, url, payload, headers)
        if verdict.score >= 0.5:
            return with_pass_reason(verdict)
        if self.reason_model and self.reason_base_url:
            return self._with_llm_reason(verdict, node_input, node_output)
        return verdict

    def _request(
        self, client: _PostClient, url: str, payload: dict[str, Any], headers: dict[str, str]
    ) -> Verdict:
        last: Exception | None = None
        for _ in range(ATTEMPTS):
            try:
                response = client.post(url, json=payload, timeout=self.timeout_s, headers=headers)
            except httpx.HTTPError as exc:  # transport errors and timeouts: retry
                last = exc
                continue
            if response.status_code >= 500:
                last = JudgeInfraError(
                    f"jev: HTTP {response.status_code} for kpi '{self.kpi.name}'"
                )
                continue
            if response.status_code >= 400:
                # No retry: a bad key or malformed request will not fix itself.
                raise JudgeInfraError(
                    f"jev: HTTP {response.status_code} for kpi '{self.kpi.name}' "
                    "(check JEV_API_URL / JEV_API_KEY)"
                )
            return self._to_verdict(response.json())
        # T195: reports print this, so a transport error gives its type, never its text,
        # which can carry JEV_API_URL
        why = str(last) if isinstance(last, JudgeInfraError) else type(last).__name__
        raise JudgeInfraError(
            f"jev: kpi '{self.kpi.name}' unreachable after {ATTEMPTS} attempts: {why}"
        )

    def _to_verdict(self, body: dict[str, Any]) -> Verdict:
        try:
            answer = body["answers"][self.kpi.name]
            label = answer["choice"]
            confidence = answer["confidence"]
        except (KeyError, TypeError) as exc:
            raise JudgeInfraError(
                f"jev: unexpected response shape for kpi '{self.kpi.name}': {exc!r}"
            ) from exc
        if label not in self.kpi.labels:
            raise JudgeInfraError(
                f"kpi '{self.kpi.name}': judge returned label '{label}' not in {self.kpi.labels}"
            )
        raw = dict(answer)
        if isinstance(body.get("usage"), dict):
            raw["usage"] = body["usage"]  # T073: token cost per judgment
        return Verdict(self.kpi, label, self.kpi.score_map[label], confidence, raw)

    def _with_llm_reason(
        self, verdict: Verdict, node_input: NodeState, node_output: NodeState
    ) -> Verdict:
        # Jev answers are choice-only (no free-text field); reason is an LLM fallback.
        assert self.reason_model is not None
        assert self.reason_base_url is not None
        key = os.environ.get("OPENAI_API_KEY")
        if not key:
            raise ReasonStepError(
                f"reason: Llm fallback needs OPENAI_API_KEY (kpi '{self.kpi.name}')",
                verdict,
            )
        payload: dict[str, Any] = {
            "model": self.reason_model,
            "messages": reason_chat_messages(self.kpi, node_input, node_output),
            "temperature": 0,
            "response_format": {"type": "json_object"},
        }
        headers = {"Authorization": f"Bearer {key}"}
        url = f"{self.reason_base_url.rstrip('/')}/chat/completions"
        client = self._reason_client if self._reason_client is not None else self._client
        try:
            if client is not None:
                body = self._reason_json(client, url, payload, headers)
            else:
                with httpx.Client() as owned:
                    body = self._reason_json(owned, url, payload, headers)
            content = body["choices"][0]["message"]["content"]
            reason = parse_llm_reason_content(content, expected="fail")
        except (JudgeInfraError, KeyError, TypeError, IndexError) as exc:
            why = str(exc) if isinstance(exc, JudgeInfraError) else type(exc).__name__
            raise ReasonStepError(f"reason: {why}", verdict) from None
        return with_fail_reason(verdict, reason, "llm")

    def _reason_json(
        self,
        client: _PostClient,
        url: str,
        payload: dict[str, Any],
        headers: dict[str, str],
    ) -> dict[str, Any]:
        last: Exception | None = None
        for _ in range(ATTEMPTS):
            try:
                response = client.post(url, json=payload, timeout=self.timeout_s, headers=headers)
            except httpx.HTTPError as exc:
                last = exc
                continue
            if response.status_code >= 500:
                last = JudgeInfraError(
                    f"reason: HTTP {response.status_code} for kpi '{self.kpi.name}'"
                )
                continue
            if response.status_code >= 400:
                raise JudgeInfraError(
                    f"reason: HTTP {response.status_code} for kpi '{self.kpi.name}'"
                )
            body = response.json()
            if not isinstance(body, dict):
                raise JudgeInfraError("reason: reply is not a JSON object")
            return body
        why = str(last) if isinstance(last, JudgeInfraError) else type(last).__name__
        raise JudgeInfraError(
            f"reason: kpi '{self.kpi.name}' unreachable after {ATTEMPTS} attempts: {why}"
        )
