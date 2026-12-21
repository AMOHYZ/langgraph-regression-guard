"""T103 / T198: read-only LangSmith interop.

`lgcov import langsmith` turns a dataset's examples into lgcov cases, the graph inputs
`lgcov record --inputs` takes, and a sidecar of each example's id and reference outputs.
`lgcov import langsmith --traces` (T198) imports recent root runs the same way.
`lgcov import langsmith --replay` turns passing cases of a `langsmith replay --format json`
report into the same inputs, fetching each kept root run (read-only).
`lgcov ci` links the experiment on lgcov.yaml's dataset that ran on this commit: the
newest whose metadata.git.commit, which the SDK's evaluate() records, is a commit it names.

Read-only by construction: the client has get() and post() for `/api/v2/runs/query` only, on
the paths the langsmith SDK reads. The key comes from LANGSMITH_API_KEY and only ever
travels as the x-api-key header: no message, log, repr or exception holds it.
"""

from __future__ import annotations

import os
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol
from urllib.parse import urlsplit, urlunsplit

import httpx

API_URL = "https://api.smith.langchain.com"
TIMEOUT_S = 10.0
ATTEMPTS = 2  # one try + one retry; only transport errors, timeouts and 5xx retry
EXPERIMENTS = 1000  # the most experiments the report reads on a dataset
ParamValue = str | int | Sequence[str]
Params = Mapping[str, ParamValue]
Item = Mapping[str, object]
REPLAY_STATUSES = frozenset(
    {
        "fixed",
        "passes",
        "still_failing",
        "fails_differently",
        "timed_out",
        "skipped",
        "not_run",
    }
)
REPLAY_KEPT = frozenset({"fixed", "passes"})
REPLAY_SELECT = ("ID", "NAME", "INPUTS", "ERROR")
TRACE_SELECT = ("ID", "INPUTS", "OUTPUTS", "NAME", "START_TIME")
TRACE_WINDOW = timedelta(days=14)  # LangSmith default retention; v2 otherwise keeps 24 h
V2_PAGE_MAX = 1000
V2_QUERY = "/api/v2/runs/query"


class LangSmithError(Exception):
    """LangSmith said no, or couldn't be reached. The message never holds the key."""


class _Response(Protocol):
    status_code: int

    def json(self) -> object: ...


class GetClient(Protocol):
    def get(
        self, url: str, *, params: Params, headers: Mapping[str, str], timeout: float
    ) -> _Response: ...

    def post(
        self,
        url: str,
        *,
        json: Mapping[str, object],
        headers: Mapping[str, str],
        timeout: float,
    ) -> _Response: ...


@dataclass(frozen=True)
class LangSmith:
    """The LangSmith API, read-only: GETs, plus POST /api/v2/runs/query to list traces."""

    key: str = field(repr=False)
    url: str = API_URL
    client: GetClient | None = None  # None: an httpx.Client per call; tests pass a fake
    page: int = 100  # items per request, the API's most
    workspace: str | None = None  # an org-scoped key's workspace; without it, HTTP 403

    def _get(
        self,
        path: str,
        params: Params,
        *,
        url: str | None = None,
        not_found: str | None = None,
    ) -> object:
        headers = {"x-api-key": self.key}
        if self.workspace:
            headers["X-Tenant-Id"] = self.workspace
        if self.client is not None:
            return self._request(self.client, path, params, headers, url, not_found)
        with httpx.Client() as client:
            return self._request(client, path, params, headers, url, not_found)

    def _request(
        self,
        client: GetClient,
        path: str,
        params: Params,
        headers: Mapping[str, str],
        url: str | None = None,
        not_found: str | None = None,
        body: Mapping[str, object] | None = None,
    ) -> object:
        last = ""
        for _ in range(ATTEMPTS):
            try:
                target = url if url is not None else f"{self.url.rstrip('/')}{path}"
                if body is None:
                    response = client.get(target, params=params, headers=headers, timeout=TIMEOUT_S)
                else:
                    response = client.post(target, json=body, headers=headers, timeout=TIMEOUT_S)
            except httpx.HTTPError as exc:  # transport errors and timeouts: retry
                last = f"{type(exc).__name__}: {exc}"
                continue
            if response.status_code >= 500:
                last = f"HTTP {response.status_code}"
                continue
            if response.status_code == 404 and not_found is not None:
                raise LangSmithError(not_found)
            if response.status_code == 410:
                raise LangSmithError(f"LangSmith: endpoint retired (HTTP 410 on {path})")
            if response.status_code >= 400:  # a bad key or request won't fix itself
                raise LangSmithError(
                    f"LangSmith: HTTP {response.status_code} on {path} "
                    "(check LANGSMITH_API_KEY and LANGSMITH_ENDPOINT)"
                )
            return response.json()
        raise LangSmithError(f"LangSmith: {path} unreachable after {ATTEMPTS} attempts ({last})")

    def _post(self, path: str, body: Mapping[str, object], *, url: str | None = None) -> object:
        headers = {"x-api-key": self.key}
        if self.workspace:
            headers["X-Tenant-Id"] = self.workspace
        empty: Params = {}
        if self.client is not None:
            return self._request(self.client, path, empty, headers, url, body=body)
        with httpx.Client() as client:
            return self._request(client, path, empty, headers, url, body=body)

    def _items(self, path: str, params: Params, limit: int | None = None) -> Iterator[Item]:
        """A paginated list's items, up to limit, asking for no more than is left."""
        offset, left = 0, limit
        while left is None or left > 0:
            size = self.page if left is None else min(self.page, left)
            items = self._get(path, {**params, "offset": offset, "limit": size})
            if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
                raise LangSmithError(f"LangSmith: {path} didn't return a list of objects")
            yield from items
            if len(items) < size:  # a short page: the end
                return
            offset += len(items)
            left = None if left is None else left - len(items)

    def dataset_id(self, name: str) -> str:
        found = self._get("/datasets", {"name": name, "limit": 1})
        if not isinstance(found, list):
            raise LangSmithError("LangSmith: /datasets didn't return a list")
        dataset_id = found[0].get("id") if found and isinstance(found[0], dict) else None
        if not isinstance(dataset_id, str):
            raise LangSmithError(f"no LangSmith dataset named `{name}`")
        return dataset_id

    def examples(
        self, dataset_id: str, limit: int | None = None, split: str | None = None
    ) -> list[Item]:
        params: dict[str, str | int] = {"dataset": dataset_id}
        if split:
            params["splits"] = split
        return list(self._items("/examples", params, limit))

    def experiments(self, dataset_id: str) -> list[Item]:
        """The dataset's experiments, LangSmith's sessions against it, up to EXPERIMENTS."""
        return list(self._items("/sessions", {"reference_dataset": dataset_id}, EXPERIMENTS))

    def traces(self, limit: int | None = None, *, project: str | None = None) -> list[Item]:
        """T198 / T357: the N most recent root runs, then `traces_to_cases` sorts oldest first."""
        name = (project or "").strip() or (os.environ.get("LANGSMITH_PROJECT") or "").strip()
        if not name:
            raise LangSmithError("--traces needs --project (or LANGSMITH_PROJECT)")
        return self._root_runs(self._project_id(name), limit)

    def _project_id(self, name: str) -> str:
        """GET /sessions?name=; keep only an exact name match."""
        found = list(self._items("/sessions", {"name": name}))
        exact = [row for row in found if row.get("name") == name]
        ids = [sid for row in exact if isinstance((sid := row.get("id")), str) and sid]
        if not ids:
            raise LangSmithError(f"no LangSmith project named `{name}`")
        if len(ids) > 1:
            listed = ", ".join(ids)
            raise LangSmithError(
                f"LangSmith project named `{name}` matches more than one id: {listed}"
            )
        return ids[0]

    def _root_runs(self, project_id: str, limit: int | None) -> list[Item]:
        """POST /api/v2/runs/query for root runs; follow next_cursor up to limit."""
        got: list[Item] = []
        cursor: str | None = None
        left = limit
        query_url = f"{v2_origin(self.url)}{V2_QUERY}"
        min_start = (_utcnow() - TRACE_WINDOW).strftime("%Y-%m-%dT%H:%M:%SZ")
        while left is None or left > 0:
            size = min(self.page, V2_PAGE_MAX)
            if left is not None:
                size = min(size, left)
            body: dict[str, object] = {
                "project_ids": [project_id],
                "is_root": True,
                "page_size": size,
                "selects": list(TRACE_SELECT),
                "min_start_time": min_start,
            }
            if cursor is not None:
                body["cursor"] = cursor
            payload = self._post(V2_QUERY, body, url=query_url)
            if not isinstance(payload, dict):
                raise LangSmithError(f"LangSmith: {V2_QUERY} didn't return an object")
            runs = payload.get("items")
            if not isinstance(runs, list) or not all(isinstance(item, dict) for item in runs):
                raise LangSmithError(f"LangSmith: {V2_QUERY} didn't return a list of objects")
            got.extend(runs)
            if left is not None:
                left -= len(runs)
                if left <= 0:
                    break
            if not runs:
                break
            nxt = payload.get("next_cursor")
            if not isinstance(nxt, str) or not nxt:
                break
            cursor = nxt
        return got[:limit] if limit is not None else got

    def root_run(self, trace_id: str, project_id: str) -> Item:
        """GET /api/v2/runs/{trace_id}: the root run whose id is the trace id. No start_time."""
        path = f"/api/v2/runs/{trace_id}"
        body = self._get(
            path,
            {"project_id": project_id, "selects": list(REPLAY_SELECT)},
            url=f"{v2_origin(self.url)}{path}",
            not_found=(
                f"trace {trace_id} not found in project {project_id}; "
                "it may have expired or belong to another project"
            ),
        )
        if not isinstance(body, dict):
            raise LangSmithError(f"LangSmith run {trace_id}: the root run isn't an object")
        return body


def _utcnow() -> datetime:
    """Clock for the traces window; tests replace this so min_start_time is stable."""
    return datetime.now(UTC)


def from_env(client: GetClient | None = None) -> LangSmith | None:
    """The API that LANGSMITH_API_KEY, LANGSMITH_ENDPOINT and LANGSMITH_WORKSPACE_ID name;
    None without a key."""
    key = os.environ.get("LANGSMITH_API_KEY")
    if not key:
        return None
    url = os.environ.get("LANGSMITH_ENDPOINT") or API_URL
    return LangSmith(key, url, client, workspace=os.environ.get("LANGSMITH_WORKSPACE_ID"))


def cases(examples: Sequence[Item]) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """The graph inputs `lgcov record --inputs` takes, oldest example first, and beside them
    each example's id and reference outputs, in the same order (pure)."""
    order = sorted(examples, key=lambda e: (str(e.get("created_at", "")), str(e.get("id", ""))))
    inputs: list[dict[str, object]] = []
    sidecar: list[dict[str, object]] = []
    for example in order:
        given = example.get("inputs")
        if not isinstance(given, dict):
            name = example.get("id")
            raise LangSmithError(f"LangSmith example {name}: its inputs aren't an object")
        inputs.append(given)
        sidecar.append({"example_id": example.get("id"), "outputs": example.get("outputs")})
    return inputs, sidecar


def traces_to_cases(
    runs: Sequence[Item],
) -> tuple[list[dict[str, object]], list[dict[str, object]]]:
    """T198: graph inputs from root runs, oldest first, with run ids in the sidecar (pure)."""
    order = sorted(runs, key=lambda e: (str(e.get("start_time", "")), str(e.get("id", ""))))
    inputs: list[dict[str, object]] = []
    sidecar: list[dict[str, object]] = []
    for run in order:
        given = run.get("inputs")
        if not isinstance(given, dict):
            name = run.get("id")
            raise LangSmithError(f"LangSmith run {name}: its inputs aren't an object")
        inputs.append(given)
        sidecar.append(
            {
                "run_id": run.get("id"),
                "outputs": run.get("outputs"),
                "name": run.get("name"),
            }
        )
    return inputs, sidecar


@dataclass(frozen=True)
class ReplayKept:
    """One trace kept from a replay report: every copy was fixed or passes."""

    trace_id: str
    findings: tuple[int, ...]
    root_name: str | None
    replay_status: str
    production_error: str | None
    production_failed: bool


@dataclass(frozen=True)
class ReplayPick:
    """What `replay_pick` kept and left out, counts per distinct trace id."""

    project_id: str
    dry_run: bool
    kept: tuple[ReplayKept, ...]
    left_out: dict[str, int]
    omitted_cases: int


def _replay_error(case: str, why: str) -> LangSmithError:
    return LangSmithError(f"replay report {case}: {why}")


def _as_mapping(value: object, case: str) -> Mapping[str, object]:
    if not isinstance(value, dict):
        raise _replay_error(case, "expected an object")
    return value


def _case_label(raw: object, index: int) -> str:
    if isinstance(raw, dict):
        trace_id = raw.get("trace_id")
        if isinstance(trace_id, str) and trace_id:
            return trace_id
    return f"cases[{index}]"


def replay_pick(report: object) -> ReplayPick:
    """Passing replay cases as record inputs: keep a trace only if every copy is
    fixed or passes. Counts are per distinct trace id (pure)."""
    body = _as_mapping(report, "report")
    project = _as_mapping(body.get("project"), "project")
    project_id = project.get("id")
    if not isinstance(project_id, str) or not project_id:
        raise _replay_error("project", "id must be a string")
    dry_run = body.get("dry_run")
    if not isinstance(dry_run, bool):
        raise _replay_error("report", "dry_run must be true or false")
    cases_raw = body.get("cases")
    if not isinstance(cases_raw, list):
        raise _replay_error("report", "cases must be a list")
    omitted = body.get("omitted_cases", 0)
    if type(omitted) is not int or omitted < 0:
        raise _replay_error("report", "omitted_cases must be a non-negative integer")

    groups: dict[str, list[Mapping[str, object]]] = {}
    order: list[str] = []
    for index, raw in enumerate(cases_raw):
        label = _case_label(raw, index)
        case = _as_mapping(raw, label)
        trace_id = case.get("trace_id")
        if not isinstance(trace_id, str) or not trace_id:
            raise _replay_error(f"cases[{index}]", "trace_id must be a string")
        status = case.get("status")
        if not isinstance(status, str) or status not in REPLAY_STATUSES:
            raise _replay_error(trace_id, f"unknown status {status!r}")
        original = _as_mapping(case.get("original"), trace_id)
        failed = original.get("failed")
        if not isinstance(failed, bool):
            raise _replay_error(trace_id, "original.failed must be true or false")
        error = original.get("error")
        if error is not None and not isinstance(error, str):
            raise _replay_error(trace_id, "original.error must be a string")
        finding = case.get("finding")
        if finding is not None and type(finding) is not int:
            raise _replay_error(trace_id, "finding must be an integer")
        root_name = case.get("root_name")
        if root_name is not None and not isinstance(root_name, str):
            raise _replay_error(trace_id, "root_name must be a string")
        if trace_id not in groups:
            groups[trace_id] = []
            order.append(trace_id)
        groups[trace_id].append(case)

    kept: list[ReplayKept] = []
    left_out: dict[str, int] = {}
    for trace_id in order:
        copies = groups[trace_id]
        statuses = [str(c["status"]) for c in copies]
        numbers: list[int] = []
        for copy in copies:
            finding = copy.get("finding")
            if type(finding) is int:
                numbers.append(finding)
        findings = tuple(sorted(numbers))
        if all(status in REPLAY_KEPT for status in statuses):
            first = copies[0]
            original = _as_mapping(first.get("original"), trace_id)
            err = original.get("error")
            root = first.get("root_name")
            kept.append(
                ReplayKept(
                    trace_id=trace_id,
                    findings=findings,
                    root_name=root if isinstance(root, str) else None,
                    replay_status=str(first["status"]),
                    production_error=err if isinstance(err, str) and err else None,
                    production_failed=bool(original["failed"]),
                )
            )
            continue
        label = statuses[0] if all(s == statuses[0] for s in statuses) else "mixed results"
        left_out[label] = left_out.get(label, 0) + 1
    return ReplayPick(project_id, dry_run, tuple(kept), left_out, omitted)


def _commit(experiment: Item) -> str | None:
    """The git HEAD that evaluate() recorded in the experiment's metadata, if any."""
    extra = experiment.get("extra")
    metadata = extra.get("metadata") if isinstance(extra, dict) else None
    git = metadata.get("git") if isinstance(metadata, dict) else None
    commit = git.get("commit") if isinstance(git, dict) else None
    return commit if isinstance(commit, str) else None


def matching(experiments: Sequence[Item], commits: Collection[str]) -> Item | None:
    """The newest experiment run on one of these commits; None if none was (pure)."""
    hits = [e for e in experiments if _commit(e) in commits]
    return max(hits, key=lambda e: str(e.get("start_time", "")), default=None)


def v2_origin(api_url: str) -> str:
    """LANGSMITH_ENDPOINT without a trailing /api/v1 or /api, for the v2 runs path only."""
    parts = urlsplit(api_url.rstrip("/"))
    path = parts.path.rstrip("/")
    for suffix in ("/api/v1", "/api"):
        if path.endswith(suffix):
            path = path[: -len(suffix)]
            break
    return urlunsplit((parts.scheme, parts.netloc, path, "", "")).rstrip("/")


def web_url(api_url: str) -> str:
    """The LangSmith app for this API, as the SDK maps it: api.smith... -> smith...,
    eu.api.smith... -> eu.smith..., a self-hosted .../api -> its root (pure)."""
    parts = urlsplit(api_url.rstrip("/"))
    for suffix in ("/api/v1", "/api"):
        if parts.path.endswith(suffix):
            return urlunsplit(parts._replace(path=parts.path.removesuffix(suffix)))
    host = parts.netloc.replace("api.smith.langchain.com", "smith.langchain.com")
    return f"{parts.scheme}://{host}"


def experiment_url(api_url: str, experiment: Item) -> str:
    """Where the app compares this experiment on its dataset (pure)."""
    tenant, dataset = experiment.get("tenant_id"), experiment.get("reference_dataset_id")
    session = experiment.get("id")
    return f"{web_url(api_url)}/o/{tenant}/datasets/{dataset}/compare?selectedSessions={session}"
