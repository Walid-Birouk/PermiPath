import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.ask import (
    CircuitBreaker,
    get_agent,
    get_breaker,
    get_guard,
    get_query_logger,
)
from app.limits import Admission
from app.main import create_app
from rag.graph import Deps, build_graph
from tests.test_ask import QUESTION, AllowAll, Refuse
from tests.test_graph import SHEET, SHEET_2, SUPPORTED, FakeAnswerer, FakeRetriever


@pytest.fixture(autouse=True)
def _disable_jev(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JEV_ROUTER_DISABLED", "1")
    from app.config import get_settings

    get_settings.cache_clear()


def _parse_sse(raw: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    event_name = ""
    data_lines: list[str] = []
    for line in raw.splitlines():
        if line.startswith("event:"):
            event_name = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data_lines.append(line.split(":", 1)[1].strip())
        elif line == "" and event_name and data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
            event_name = ""
            data_lines = []
    return events


def test_ask_stream_emits_stage_brief_delta_done_with_headers() -> None:
    app = create_app()
    graph = build_graph(Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(SUPPORTED)))
    logs: list[dict[str, Any]] = []
    app.dependency_overrides[get_agent] = lambda: graph.invoke
    app.dependency_overrides[get_query_logger] = lambda: logs.append

    class QuotaGuard:
        def admit(
            self,
            client_ip: str,
            now: Any = None,
            *,
            brand: str = "b2c",
            user_id: str | None = None,
        ) -> Admission:
            return Admission("ok", 0, limit=10, used=2)

    app.dependency_overrides[get_guard] = lambda: QuotaGuard()
    client = TestClient(app)

    with client.stream("POST", "/ask/stream", json={"question": QUESTION}) as resp:
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/event-stream")
        assert resp.headers["cache-control"] == "no-cache"
        assert resp.headers["x-accel-buffering"] == "no"
        assert resp.headers["x-quota-limit"] == "10"
        assert resp.headers["x-quota-remaining"] == "8"
        raw = "".join(resp.iter_text())

    events = _parse_sse(raw)
    names = [name for name, _ in events]
    assert "stage" in names
    assert "brief" in names
    assert "delta" in names
    assert names[-1] == "done"
    assert names.index("brief") < names.index("delta") < names.index("done")

    brief_ev = next(payload for name, payload in events if name == "brief")
    assert brief_ev["brief"]["governing_regime"]["id"] == "general"
    assert brief_ev["sources"][0]["url"] == "https://example.test/F1"

    done_ev = next(payload for name, payload in events if name == "done")
    assert done_ev["kind"] == "answer"
    assert done_ev["sentences"][0]["role"] == "claim"
    assert done_ev["quota"] == {"limit": 10, "used": 2, "remaining": 8}
    assert len(logs) == 1 and logs[0]["outcome"] == "ok"


def test_ask_stream_returns_429_json_before_streaming_on_rate_limit() -> None:
    app = create_app()
    graph = build_graph(Deps(FakeRetriever([SHEET]), FakeAnswerer(SUPPORTED)))
    app.dependency_overrides[get_agent] = lambda: graph.invoke
    app.dependency_overrides[get_query_logger] = lambda: lambda _: None
    app.dependency_overrides[get_guard] = lambda: Refuse("rate_limited")
    client = TestClient(app)

    resp = client.post("/ask/stream", json={"question": QUESTION})
    assert resp.status_code == 429
    assert resp.json() == {"detail": "rate_limited"}
    assert resp.headers["x-quota-limit"] == "10"


def test_ask_stream_emits_error_frame_and_records_breaker_failure_on_crash() -> None:
    app = create_app()
    breaker = CircuitBreaker(failure_threshold=2)

    def boom(_: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("boom")

    app.dependency_overrides[get_agent] = lambda: boom
    app.dependency_overrides[get_query_logger] = lambda: lambda _: None
    app.dependency_overrides[get_guard] = lambda: AllowAll()
    app.dependency_overrides[get_breaker] = lambda: breaker
    client = TestClient(app)

    with client.stream("POST", "/ask/stream", json={"question": QUESTION}) as resp:
        assert resp.status_code == 200
        events = _parse_sse("".join(resp.iter_text()))

    assert events == [("error", {"detail": "upstream_unavailable"})]
    assert breaker._failures == 1


def test_ask_stream_abstain_never_emits_unverified_claim_text() -> None:
    app = create_app()
    graph = build_graph(Deps(FakeRetriever([]), FakeAnswerer(SUPPORTED)))
    app.dependency_overrides[get_agent] = lambda: graph.invoke
    app.dependency_overrides[get_query_logger] = lambda: lambda _: None
    app.dependency_overrides[get_guard] = lambda: AllowAll()
    client = TestClient(app)

    with client.stream("POST", "/ask/stream", json={"question": QUESTION}) as resp:
        events = _parse_sse("".join(resp.iter_text()))

    done_ev = next(payload for name, payload in events if name == "done")
    assert done_ev["kind"] == "abstain"
    assert not any("7 lunes" in json.dumps(payload, ensure_ascii=False) for _, payload in events)


def test_ask_stream_capacity_rejection_does_not_consume_quota(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading

    import app.ask as ask_mod

    app = create_app()
    graph = build_graph(Deps(FakeRetriever([SHEET]), FakeAnswerer(SUPPORTED)))
    admit_calls: list[str] = []

    class CountingGuard:
        def admit(self, client_ip: str, now: Any = None, **_: Any) -> Admission:
            admit_calls.append(client_ip)
            return Admission("ok", 0, limit=10, used=1)

    app.dependency_overrides[get_agent] = lambda: graph.invoke
    app.dependency_overrides[get_query_logger] = lambda: lambda _: None
    app.dependency_overrides[get_guard] = lambda: CountingGuard()

    full_sem = threading.BoundedSemaphore(1)
    full_sem.acquire()
    monkeypatch.setattr(ask_mod, "_STREAM_SEMAPHORE", full_sem)

    client = TestClient(app)
    resp = client.post("/ask/stream", json={"question": QUESTION})
    assert resp.status_code == 503
    assert resp.json() == {"detail": "stream_capacity_exceeded"}
    assert admit_calls == []


def test_ask_stream_uses_traced_run_stream_when_available() -> None:
    app = create_app()
    graph = build_graph(Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(SUPPORTED)))
    traced_calls: list[str] = []

    def traced_agent(payload: dict[str, Any]) -> dict[str, Any]:
        return dict(graph.invoke(payload))

    def run_stream(
        payload: dict[str, Any],
        on_update: Any,
        is_cancelled: Any,
    ) -> dict[str, Any]:
        traced_calls.append(payload["question"])
        accumulated: dict[str, Any] = dict(payload)
        for update in graph.stream(payload, stream_mode="updates"):
            if is_cancelled():
                return accumulated
            if isinstance(update, dict):
                for node_name, node_patch in update.items():
                    if isinstance(node_patch, dict):
                        accumulated.update(node_patch)
                    on_update(node_name, node_patch, accumulated)
        return {**accumulated, "trace_id": "trace-stream-1"}

    traced_agent.run_stream = run_stream  # type: ignore[attr-defined]
    app.dependency_overrides[get_agent] = lambda: traced_agent
    app.dependency_overrides[get_query_logger] = lambda: lambda _: None
    app.dependency_overrides[get_guard] = lambda: AllowAll()

    client = TestClient(app)
    with client.stream("POST", "/ask/stream", json={"question": QUESTION}) as resp:
        assert resp.status_code == 200
        events = _parse_sse("".join(resp.iter_text()))

    assert traced_calls == [QUESTION]
    names = [name for name, _ in events]
    assert "brief" in names and "delta" in names and names[-1] == "done"
