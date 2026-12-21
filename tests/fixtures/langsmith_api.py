"""T103: a fake LangSmith for tests: it answers GETs and POST /api/v2/runs/query from a
queue of replies per path, and records every request. No network."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from lgcov.langsmith import API_URL

KEY = "fake-langsmith-key-that-must-never-be-printed"
EXAMPLES: list[dict[str, object]] = [  # out of order on purpose: import sorts oldest first
    {
        "id": "ex-2",
        "created_at": "2026-10-02T09:00:00",
        "inputs": {"question": "What are your hours?"},
        "outputs": None,
    },
    {
        "id": "ex-1",
        "created_at": "2026-10-01T09:00:00",
        "inputs": {"question": "Where is my order?"},
        "outputs": {"answer": "order #42: shipped"},
    },
]


@dataclass
class Reply:
    status_code: int
    body: object = None

    def json(self) -> object:
        return self.body


@dataclass
class Fake:
    """Each GET or POST to a path takes that path's next reply, or raises it if it's an exception.

    GET calls stay `(path, params, headers)` so existing tests keep unpacking them.
    POST calls are `(path, body, headers)`. Full request URLs are in `urls`.
    """

    routes: dict[str, list[Reply | Exception]]
    calls: list[tuple[str, dict[str, str | int | Sequence[str]], dict[str, str]]] = field(
        default_factory=list
    )
    posts: list[tuple[str, dict[str, object], dict[str, str]]] = field(default_factory=list)
    urls: list[str] = field(default_factory=list)

    def get(
        self,
        url: str,
        *,
        params: Mapping[str, str | int | Sequence[str]],
        headers: Mapping[str, str],
        timeout: float,
    ) -> Reply:
        path = urlsplit(url).path or url.removeprefix(API_URL)
        self.urls.append(url)
        self.calls.append((path, dict(params), dict(headers)))
        reply = self.routes[path].pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def post(
        self,
        url: str,
        *,
        json: Mapping[str, object],
        headers: Mapping[str, str],
        timeout: float,
    ) -> Reply:
        path = urlsplit(url).path or url.removeprefix(API_URL)
        self.urls.append(url)
        self.posts.append((path, dict(json), dict(headers)))
        reply = self.routes[path].pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply
