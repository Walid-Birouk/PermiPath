import json
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.ask import AskResponse, get_agent, get_guard, get_query_logger, get_quota_reader
from app.limits import Admission, QuotaSnapshot
from app.main import create_app
from rag.graph import Deps, build_graph
from tests.test_graph import SHEET, SHEET_2, SUPPORTED, FakeAnswerer, FakeRetriever

QUESTION = "Quelle est la durée de la carte étudiant fictive pour Zorglub ?"


@pytest.fixture(autouse=True)
def _disable_jev(monkeypatch: pytest.MonkeyPatch) -> None:
    """Endpoint tests must not call the live Jev API (offline, deterministic): disable the
    router the same way `test_graph.py` does — `TYPESAFE_API_KEY` is present in local `.env`,
    so without this the default JevLookup fires real TypeSafe calls (and an opted-in live
    reranker would prune the fake chunks non-deterministically)."""
    monkeypatch.setenv("JEV_ROUTER_DISABLED", "1")
    from app.config import get_settings

    get_settings.cache_clear()


class AllowAll:
    def admit(
        self,
        client_ip: str,
        now: Any = None,
        *,
        brand: str = "b2c",
        user_id: str | None = None,
    ) -> Admission:
        return Admission("ok")


@dataclass
class Refuse:
    outcome: Any
    seen: list[str] = field(default_factory=list)

    def admit(
        self,
        client_ip: str,
        now: Any = None,
        *,
        brand: str = "b2c",
        user_id: str | None = None,
    ) -> Admission:
        self.seen.append(client_ip)
        # used > limit: an over-limit refusal must never report more than the limit.
        return Admission(self.outcome, 3600, limit=10, used=12)


@pytest.fixture
def logs() -> list[dict[str, Any]]:
    return []


@pytest.fixture
def client(logs: list[dict[str, Any]]) -> TestClient:
    app = create_app()
    graph = build_graph(Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(SUPPORTED)))
    app.dependency_overrides[get_agent] = lambda: graph.invoke
    app.dependency_overrides[get_query_logger] = lambda: logs.append
    app.dependency_overrides[get_guard] = lambda: AllowAll()
    return TestClient(app)


def test_ask_returns_a_cited_answer_with_notices(client: TestClient) -> None:
    response = client.post("/ask", json={"question": QUESTION, "stage": "renewing"})
    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "answer"
    assert body["sentences"][0] == {
        "text": "La carte est valable 7 lunes.",
        "sources": [1],
        "role": "claim",
    }
    assert body["brief"]["governing_regime"]["id"] == "general"
    assert body["sources"][0]["url"] == "https://example.test/F1"
    assert body["notices"][0].startswith("Information générale")
    # Backward-compatible default: no missing context unless the model flags it.
    assert body["missing_context"] == []


def test_successful_answers_carry_the_daily_quota(client: TestClient) -> None:
    """Two-tier limit (D-020): an accepted answer exposes the quota that applied, computed
    from the admission — here the anonymous tier with the account tier unused."""
    seen: dict[str, Any] = {}

    class QuotaGuard:
        def admit(
            self,
            client_ip: str,
            now: Any = None,
            *,
            brand: str = "b2c",
            user_id: str | None = None,
        ) -> Admission:
            seen["user_id"] = user_id
            return Admission("ok", 0, limit=10, used=4)

    client.app.dependency_overrides[get_guard] = lambda: QuotaGuard()  # type: ignore[attr-defined]
    body = client.post("/ask", json={"question": QUESTION}).json()
    assert body["quota"] == {"limit": 10, "used": 4, "remaining": 6}
    assert seen["user_id"] is None  # no Authorization header: anonymous tier


def test_account_token_switches_the_guard_tier(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, logs: list[dict[str, Any]]
) -> None:
    """A verified Supabase Bearer token resolves to the account `sub` (here stubbed at the
    `app.ask` seam; the real JWKS verification is covered by test_supabase_auth.py) and is
    passed to the guard, which then applies the account tier."""
    monkeypatch.setattr(
        "app.ask.user_id_from_authorization",
        lambda header: "auth-user-42" if header else None,
    )

    seen: dict[str, Any] = {}

    class CaptureGuard:
        def admit(
            self,
            client_ip: str,
            now: Any = None,
            *,
            brand: str = "b2c",
            user_id: str | None = None,
        ) -> Admission:
            seen["user_id"] = user_id
            return Admission("ok", 0, limit=100, used=1)

    client.app.dependency_overrides[get_guard] = lambda: CaptureGuard()  # type: ignore[attr-defined]
    body = client.post(
        "/ask", json={"question": QUESTION}, headers={"Authorization": "Bearer some.jwt.token"}
    ).json()
    assert seen["user_id"] == "auth-user-42"
    assert body["quota"] == {"limit": 100, "used": 1, "remaining": 99}
    assert logs[0]["tier"] == "account"  # the log row records the account tier
    assert logs[0]["question_text"] == QUESTION


class PeekReader:
    """Fake `QuotaReader` for the `/quota` endpoint: records the resolved caller identity."""

    def __init__(self) -> None:
        self.seen: list[tuple[str, str | None]] = []

    def peek(
        self,
        client_ip: str,
        now: Any = None,
        *,
        brand: str = "b2c",
        user_id: str | None = None,
    ) -> QuotaSnapshot:
        self.seen.append((client_ip, user_id))
        if user_id is None:
            return QuotaSnapshot(limit=10, used=4, tier="anonymous")
        return QuotaSnapshot(limit=100, used=12, tier="account")


def test_quota_endpoint_reports_the_anonymous_tier_without_consuming(
    client: TestClient,
) -> None:
    """`GET /quota` is read-only: it resolves the anonymous tier from the (proxy-trusted)
    client IP and reports limit/used/remaining plus the tier."""
    reader = PeekReader()
    client.app.dependency_overrides[get_quota_reader] = lambda: reader  # type: ignore[attr-defined]
    response = client.get("/quota")
    assert response.status_code == 200
    assert response.json() == {"tier": "anonymous", "limit": 10, "used": 4, "remaining": 6}
    assert reader.seen == [("unknown", None)]  # TestClient's peer host is not an IP


def test_quota_endpoint_resolves_the_account_tier_from_the_bearer_token(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Same seam as the /ask tier test: a verified Bearer token (stubbed here) selects the
    account tier for /quota too, using the same proxy IP resolution."""
    monkeypatch.setattr(
        "app.ask.user_id_from_authorization",
        lambda header: "auth-user-42" if header else None,
    )
    reader = PeekReader()
    client.app.dependency_overrides[get_quota_reader] = lambda: reader  # type: ignore[attr-defined]
    response = client.get("/quota", headers={"Authorization": "Bearer some.jwt.token"})
    assert response.status_code == 200
    assert response.json() == {"tier": "account", "limit": 100, "used": 12, "remaining": 88}
    assert reader.seen == [("unknown", "auth-user-42")]


def test_legacy_single_turn_request_answers_and_carries_turn_state(client: TestClient) -> None:
    """Evals/single-turn compatibility: a request with NO `state`/`ui_edits` (just the legacy
    flat fields) still produces an answer, and the response carries the new Phase-3 turn
    state (`state` ConversationState JSON, `derived`) plus the legacy `dossier` projection,
    so a client can start a multi-turn conversation from any single-turn answer."""
    response = client.post(
        "/ask", json={"question": QUESTION, "nationality": "moroccan", "stage": "renewing"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "answer"
    assert body["state"] is not None
    assert body["state"]["profile"]["nationality_iso"] == "MA"
    assert body["state"]["frame"]["stage"] == "renewing"
    assert body["derived"] is not None
    assert body["derived"]["profile_regime_id"] == "moroccan_1987"
    assert body["derived"]["nationality_label"] == "moroccan"
    # Legacy dossier projection stays populated for backward compatibility.
    assert body["dossier"]["nationality"] == "moroccan"
    assert body["dossier"]["regime_id"] == "moroccan_1987"


def test_multi_turn_state_round_trip_through_ask(client: TestClient) -> None:
    """The `state` returned by one /ask call can be sent back as `AskRequest.state` on the
    next call: the follow-up is reduced against it (no nationality re-asked, regime kept)."""
    first = client.post("/ask", json={"question": QUESTION, "nationality": "moroccan"}).json()
    followup = client.post(
        "/ask",
        json={
            "question": "Et quels sont les délais pour cette démarche ?",
            "state": first["state"],
        },
    ).json()
    assert followup["kind"] == "answer"
    assert followup["state"]["profile"]["nationality_iso"] == "MA"
    assert followup["derived"]["profile_regime_id"] == "moroccan_1987"
    assert "nationality" not in followup["missing_context"]


def test_explicit_permit_type_is_accepted_and_wins_over_extraction(client: TestClient) -> None:
    """A vague renewal with the permit type set must NOT take the orientation branch (the
    explicit request field always wins), so the answer path runs and no context is requested."""
    body = client.post(
        "/ask",
        json={
            "question": "Comment renouveler mon titre de séjour ?",
            "permit_type": "student",
            "nationality": "algerian",
        },
    ).json()
    assert body["kind"] == "answer"
    assert body.get("reason") != "vague_renewal"
    assert body["missing_context"] == []


def test_logs_capture_the_question_tier_and_outcome(
    client: TestClient, logs: list[dict[str, Any]]
) -> None:
    """query_logs (30-day rolling retention, D-044): one row per request with the question
    text, tier, outcome, retrieval diagnostics and cited sources."""
    client.post("/ask", json={"question": QUESTION, "stage": "renewing", "lang": "en"})
    assert len(logs) == 1
    entry = logs[0]
    assert entry["journey_stage"] == "renewing"
    assert entry["question_text"] == QUESTION
    assert entry["tier"] == "anon"  # no Authorization header
    assert entry["outcome"] == "ok"
    assert entry["retrieved_chunk_ids"] == ["fact_sheet:F1:0", "fact_sheet:F2:0"]
    assert entry["top_score"] is not None
    assert [s["ref"] for s in entry["cited_sources"]] == ["fact_sheet:F1", "fact_sheet:F2"]
    assert entry["eval_flags"]["kind"] == "answer"


def test_requested_language_wins_over_detection(client: TestClient) -> None:
    body = client.post("/ask", json={"question": QUESTION, "lang": "en"}).json()
    assert body["lang"] == "en"
    assert body["notices"][0].startswith("General information")


@pytest.mark.parametrize(
    "payload",
    [
        {"question": "?"},
        {"question": "x" * 1001},
        {"question": QUESTION, "lang": "de"},
        {"question": QUESTION, "stage": "retired"},
        {"question": QUESTION, "nationality": "martian"},
        {"question": QUESTION, "permit_type": "gold_card"},
        {},
    ],
)
def test_invalid_requests_are_rejected(client: TestClient, payload: dict[str, Any]) -> None:
    assert client.post("/ask", json=payload).status_code == 422


def test_a_failing_log_write_does_not_fail_the_answer(client: TestClient) -> None:
    def broken(_: dict[str, Any]) -> None:
        raise RuntimeError("db down")

    client.app.dependency_overrides[get_query_logger] = lambda: broken  # type: ignore[attr-defined]
    body = client.post("/ask", json={"question": QUESTION}).json()
    assert body["query_log_id"] is None
    assert body["feedback_token"] is None  # no row: no token to send with a vote


def test_ask_response_carries_the_feedback_token_for_the_log_row(client: TestClient) -> None:
    """Audit H1: the answer carries an HMAC `feedback_token` over its `query_log_id`,
    which `POST /feedback` requires with the vote — an id alone is useless."""
    from app.feedback import make_feedback_token

    def logger(entry: dict[str, Any]) -> int:
        return 42

    client.app.dependency_overrides[get_query_logger] = lambda: logger  # type: ignore[attr-defined]
    body = client.post("/ask", json={"question": QUESTION}).json()
    assert body["query_log_id"] == 42
    assert body["feedback_token"] == make_feedback_token(42)


@pytest.mark.parametrize(("outcome", "status"), [("rate_limited", 429), ("spend_cap", 503)])
def test_guardrails_refuse_before_any_model_call(
    client: TestClient, logs: list[dict[str, Any]], outcome: str, status: int
) -> None:
    guard = Refuse(outcome)
    client.app.dependency_overrides[get_guard] = lambda: guard  # type: ignore[attr-defined]
    response = client.post("/ask", json={"question": QUESTION})
    assert response.status_code == status
    assert response.json() == {"detail": outcome}  # the body the frontend depends on
    assert response.headers["retry-after"] == "3600"
    # The quota rides on headers: the refusal body must stay {"detail": outcome}.
    assert response.headers["x-quota-limit"] == "10"
    # Over-limit refusal (used=12): `X-Quota-Used` is clamped to the limit, never above.
    assert response.headers["x-quota-used"] == "10"
    assert response.headers["x-quota-remaining"] == "0"
    # The agent did not run, but the refusal itself is logged (outcome column).
    assert len(logs) == 1
    assert logs[0]["outcome"] == ("rate_limited" if outcome == "rate_limited" else "refused")
    assert logs[0]["question_text"] == QUESTION
    assert logs[0]["tier"] == "anon"
    assert guard.seen == ["unknown"]  # TestClient's peer host is not an IP: canonicalized


def test_upstream_failure_returns_503_with_retry_after(
    client: TestClient, logs: list[dict[str, Any]], caplog: pytest.LogCaptureFixture
) -> None:
    def failing_agent(_: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError("mistral timeout")

    client.app.dependency_overrides[get_agent] = lambda: failing_agent  # type: ignore[attr-defined]
    with caplog.at_level("ERROR"):
        response = client.post("/ask", json={"question": QUESTION})
    assert response.status_code == 503
    assert response.json() == {"detail": "upstream_unavailable"}
    assert response.headers["retry-after"] == "30"
    assert len(logs) == 1 and logs[0]["outcome"] == "error"
    # The error log line carries only the exception class — never the question text or the
    # upstream detail (AGENTS.md, rule 5).
    assert "Zorglub" not in caplog.text
    assert "mistral timeout" not in caplog.text


def test_guard_and_query_log_share_the_api_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    from sqlalchemy.orm import Session

    from app import runtime

    runtime._default_guard.cache_clear()
    used: list[object] = []
    monkeypatch.setattr(Session, "__init__", lambda self, bind, **_: used.append(bind))
    monkeypatch.setattr(Session, "__enter__", lambda self: self)
    monkeypatch.setattr(Session, "__exit__", lambda self, *_: None)
    monkeypatch.setattr(Session, "begin", lambda self: self)
    monkeypatch.setattr(Session, "add", lambda self, _: None)
    monkeypatch.setattr(Session, "flush", lambda self: None)
    try:
        runtime._write_log({"latency_ms": 1})
        runtime._write_log({"latency_ms": 2})
        guard = runtime._default_guard()
        assert used == [runtime.api_engine(), runtime.api_engine()]
        assert guard.engine is runtime.api_engine()
    finally:
        runtime._default_guard.cache_clear()


def test_ask_accepts_ephemeral_history_and_never_logs_it(
    client: TestClient, logs: list[dict[str, Any]]
) -> None:
    response = client.post(
        "/ask",
        json={
            "question": QUESTION,
            "history": [
                {
                    "question": "Question secrète précédente sur Glorb ?",
                    "answer": "Réponse précédente sur Glorb.",
                }
            ],
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["blocks"][0]["style"] == "prose"
    assert body["blocks"][0]["items"][0]["text"] == "La carte est valable 7 lunes."
    assert body["follow_ups"] == []
    assert "Glorb" not in json.dumps(logs, default=str)


def test_ask_detects_prompt_language_and_flags_undetected_fallback(client: TestClient) -> None:
    en = client.post(
        "/ask",
        json={
            "question": "How many hours can an international student work?",
            "fallback_lang": "fr",
        },
    ).json()
    assert en["lang"] == "en"
    assert en["lang_detected"] is True

    fr = client.post("/ask", json={"question": QUESTION, "fallback_lang": "en"}).json()
    assert fr["lang"] == "fr"
    assert fr["lang_detected"] is True

    unknown_fr = client.post(
        "/ask",
        json={"question": "¿Cuántas horas puede trabajar un estudiante?", "fallback_lang": "fr"},
    ).json()
    assert unknown_fr["lang"] == "fr"
    assert unknown_fr["lang_detected"] is False

    unknown_en = client.post(
        "/ask",
        json={"question": "كم ساعة يمكن للطالب العمل؟", "fallback_lang": "en"},
    ).json()
    assert unknown_en["lang"] == "en"
    assert unknown_en["lang_detected"] is False


def test_ask_model_picker_uses_allowlisted_factory_and_rejects_unknown(
    client: TestClient,
) -> None:
    from app.ask import get_model_agent_factory

    seen_models: list[str] = []
    graph = build_graph(Deps(FakeRetriever([SHEET]), FakeAnswerer(SUPPORTED)))

    def factory(model: str) -> Any:
        seen_models.append(model)
        return graph.invoke

    client.app.dependency_overrides[get_model_agent_factory] = lambda: factory  # type: ignore[attr-defined]
    res = client.post(
        "/ask",
        json={"question": QUESTION, "model": "deepseek-v4-1-flash-1017"},
    )
    assert res.status_code == 200
    assert seen_models == ["deepseek-v4-1-flash-1017"]

    bad = client.post("/ask", json={"question": QUESTION, "model": "not-a-model"})
    assert bad.status_code == 422


def test_ask_response_model_preserves_official_links() -> None:
    response = AskResponse.model_validate(
        {
            "kind": "handoff",
            "lang": "fr",
            "sentences": [{"text": "Orientation recommandée.", "sources": []}],
            "sources": [],
            "notices": ["Information générale."],
            "links": [
                {
                    "label": "Défenseur des droits",
                    "url": "https://www.defenseurdesdroits.fr/",
                }
            ],
        }
    )
    assert len(response.links) == 1
    assert response.links[0].label == "Défenseur des droits"
    assert response.links[0].url == "https://www.defenseurdesdroits.fr/"


def test_stage_flows_from_the_request_into_the_graph_state(client: TestClient) -> None:
    seen: list[dict[str, Any]] = []
    graph = build_graph(Deps(FakeRetriever([SHEET, SHEET_2]), FakeAnswerer(SUPPORTED)))

    def agent(state: dict[str, Any]) -> dict[str, Any]:
        seen.append(state)
        result: dict[str, Any] = graph.invoke(state)
        return result

    client.app.dependency_overrides[get_agent] = lambda: agent  # type: ignore[attr-defined]
    body = client.post("/ask", json={"question": QUESTION, "stage": "job_offer"}).json()
    assert body["kind"] == "answer"
    assert seen and seen[0].get("stage") == "job_offer"


def _fake_settings(monkeypatch: pytest.MonkeyPatch, deepseek: bool, mistral: bool = True) -> None:
    """Deterministic settings for routing tests: `DEEPSEEK_API_KEY` and `MISTRAL_API_KEY`
    toggled explicitly (default Mistral on)."""
    import os
    from types import SimpleNamespace

    from pydantic import SecretStr

    monkeypatch.setattr(
        "app.config.get_settings",
        lambda: SimpleNamespace(
            deepseek_api_key=SecretStr("ds-key") if deepseek else None,
            mistral_api_key=SecretStr("mi-key") if mistral else None,
            deepseek_model="deepseek-flash",
            tracing_mode="off",
            database_url=os.environ["DATABASE_URL"],
            trust_forwarded_for=False,
            internal_proxy_secret=None,
        ),
    )


def test_client_ip_takes_the_rightmost_forwarded_entry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """XFF hygiene: only the RIGHTMOST (proxy-appended) entry drives the rate-limit
    identity; left entries are client-supplied and spoofable."""
    from types import SimpleNamespace

    from fastapi import Request

    from app.ask import client_ip

    monkeypatch.setattr(
        "app.config.get_settings",
        lambda: SimpleNamespace(trust_forwarded_for=True, internal_proxy_secret=None),
    )
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/ask",
            "headers": [(b"x-forwarded-for", b"1.2.3.4, 5.6.7.8")],
            "query_string": b"",
            "client": ("9.9.9.9", 12345),
        }
    )
    assert client_ip(request) == "5.6.7.8"


def test_client_ip_ignores_forwarded_header_when_untrusted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from fastapi import Request

    from app.ask import client_ip

    monkeypatch.setattr(
        "app.config.get_settings",
        lambda: SimpleNamespace(trust_forwarded_for=False, internal_proxy_secret=None),
    )
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/ask",
            "headers": [(b"x-forwarded-for", b"1.2.3.4, 5.6.7.8")],
            "query_string": b"",
            "client": ("9.9.9.9", 12345),
        }
    )
    assert client_ip(request) == "9.9.9.9"


def _ip_request(headers: list[tuple[bytes, bytes]], peer: str = "9.9.9.9") -> Any:
    """A minimal ASGI scope with the given headers, like the FastAPI test transports."""
    from fastapi import Request

    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/ask",
            "headers": headers,
            "query_string": b"",
            "client": (peer, 12345),
        }
    )


def _trusted_proxy_env(monkeypatch: pytest.MonkeyPatch, secret: str) -> None:
    """The trusted-proxy route production takes: real env vars + a settings cache rebuild."""
    from app.config import get_settings

    monkeypatch.setenv("INTERNAL_PROXY_SECRET", secret)
    monkeypatch.setenv("TRUST_FORWARDED_FOR", "true")
    get_settings.cache_clear()


def test_client_ip_honours_x_client_ip_from_the_trusted_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """INTERNAL_PROXY_SECRET set + matching X-Proxy-Secret: the proxy-provided X-Client-IP
    wins over X-Forwarded-For (the frontend proxy computed the real client IP upstream)."""
    from app.ask import client_ip

    _trusted_proxy_env(monkeypatch, "proxy-secret")
    from app.config import get_settings

    try:
        request = _ip_request(
            [
                (b"x-proxy-secret", b"proxy-secret"),
                (b"x-client-ip", b"203.0.113.7"),
                (b"x-forwarded-for", b"1.2.3.4, 5.6.7.8"),
            ]
        )
        assert client_ip(request) == "203.0.113.7"
    finally:
        get_settings.cache_clear()


def test_client_ip_ignores_x_client_ip_without_proxy_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """X-Client-IP without an X-Proxy-Secret: any direct caller can send that header, so
    it is ignored and the rightmost X-Forwarded-For entry decides."""
    from app.ask import client_ip

    _trusted_proxy_env(monkeypatch, "proxy-secret")
    from app.config import get_settings

    try:
        request = _ip_request(
            [
                (b"x-client-ip", b"203.0.113.7"),
                (b"x-forwarded-for", b"1.2.3.4, 5.6.7.8"),
            ]
        )
        assert client_ip(request) == "5.6.7.8"
    finally:
        get_settings.cache_clear()


def test_client_ip_ignores_x_client_ip_with_wrong_proxy_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A wrong X-Proxy-Secret is just an untrusted caller: fall back to rightmost XFF."""
    from app.ask import client_ip

    _trusted_proxy_env(monkeypatch, "proxy-secret")
    from app.config import get_settings

    try:
        request = _ip_request(
            [
                (b"x-proxy-secret", b"not-the-secret"),
                (b"x-client-ip", b"203.0.113.7"),
                (b"x-forwarded-for", b"1.2.3.4, 5.6.7.8"),
            ]
        )
        assert client_ip(request) == "5.6.7.8"
    finally:
        get_settings.cache_clear()


def test_client_ip_ignores_forged_x_client_ip_when_secret_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Direct caller (no INTERNAL_PROXY_SECRET configured) with a forged X-Client-IP and
    TRUST_FORWARDED_FOR=true: the rightmost XFF entry wins, the forged header is ignored."""
    from app.ask import client_ip
    from app.config import get_settings

    monkeypatch.setenv("INTERNAL_PROXY_SECRET", "")  # empty counts as unset
    monkeypatch.setenv("TRUST_FORWARDED_FOR", "true")
    get_settings.cache_clear()
    try:
        request = _ip_request(
            [
                (b"x-client-ip", b"6.6.6.6"),
                (b"x-forwarded-for", b"1.2.3.4, 9.9.9.9"),
            ]
        )
        assert client_ip(request) == "9.9.9.9"
    finally:
        get_settings.cache_clear()


def test_client_ip_non_ascii_proxy_secret_does_not_500(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A non-ASCII X-Proxy-Secret value must not blow up hmac.compare_digest (TypeError on
    str): it simply does not match, and the rightmost XFF entry decides."""
    from app.ask import client_ip

    _trusted_proxy_env(monkeypatch, "proxy-secret")
    from app.config import get_settings

    try:
        request = _ip_request(
            [
                (b"x-proxy-secret", b"caf\xe9-forged"),  # latin-1 decoded to a non-ASCII str
                (b"x-client-ip", b"203.0.113.7"),
                (b"x-forwarded-for", b"1.2.3.4, 5.6.7.8"),
            ]
        )
        assert client_ip(request) == "5.6.7.8"
    finally:
        get_settings.cache_clear()


def test_client_ip_falls_back_when_x_client_ip_is_malformed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Valid secret but a non-IP X-Client-IP: the value is ignored (never a rate-limit
    key), and the rightmost XFF entry decides."""
    from app.ask import client_ip

    _trusted_proxy_env(monkeypatch, "proxy-secret")
    from app.config import get_settings

    try:
        request = _ip_request(
            [
                (b"x-proxy-secret", b"proxy-secret"),
                (b"x-client-ip", b"not-an-ip"),
                (b"x-forwarded-for", b"1.2.3.4, 5.6.7.8"),
            ]
        )
        assert client_ip(request) == "5.6.7.8"
    finally:
        get_settings.cache_clear()


def test_client_ip_validates_the_rightmost_xff_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    """Audit H2: an invalid rightmost XFF entry falls through to the peer host — a
    non-IP string never becomes a rate-limit identity."""
    from types import SimpleNamespace

    from app.ask import client_ip

    monkeypatch.setattr(
        "app.config.get_settings",
        lambda: SimpleNamespace(trust_forwarded_for=True, internal_proxy_secret=None),
    )
    request = _ip_request([(b"x-forwarded-for", b"1.2.3.4, not-an-ip")], peer="9.9.9.9")
    assert client_ip(request) == "9.9.9.9"


def test_client_ip_aggregates_ipv6_to_its_64_prefix_from_the_trusted_proxy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Audit H2: two client addresses inside one IPv6 /64 canonicalize to the same
    identity, a different /64 to a different one — rotation cannot multiply the tier."""
    from app.ask import client_ip

    _trusted_proxy_env(monkeypatch, "proxy-secret")
    from app.config import get_settings

    try:
        first = client_ip(
            _ip_request(
                [(b"x-proxy-secret", b"proxy-secret"), (b"x-client-ip", b"2001:db8:aa:bb::1")]
            )
        )
        second = client_ip(
            _ip_request(
                [(b"x-proxy-secret", b"proxy-secret"), (b"x-client-ip", b"2001:db8:aa:bb::2")]
            )
        )
        assert first == second == "2001:db8:aa:bb::"
        assert (
            client_ip(
                _ip_request(
                    [
                        (b"x-proxy-secret", b"proxy-secret"),
                        (b"x-client-ip", b"2001:db8:aa:bc::1"),
                    ]
                )
            )
            != first
        )
    finally:
        get_settings.cache_clear()


def test_client_ip_normalizes_ipv4_mapped_ipv6(monkeypatch: pytest.MonkeyPatch) -> None:
    """An IPv4-mapped IPv6 client address collapses to its mapped IPv4 (audit H2)."""
    from app.ask import client_ip

    _trusted_proxy_env(monkeypatch, "proxy-secret")
    from app.config import get_settings

    try:
        assert (
            client_ip(
                _ip_request(
                    [
                        (b"x-proxy-secret", b"proxy-secret"),
                        (b"x-client-ip", b"::ffff:203.0.113.7"),
                    ]
                )
            )
            == "203.0.113.7"
        )
    finally:
        get_settings.cache_clear()


def test_default_answerer_prefers_mistral_5_flash_when_key_present(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.ask import default_answerer
    from rag.answer import ANSWER_MODEL, MistralAnswerer

    for deepseek in (True, False):
        _fake_settings(monkeypatch, deepseek=deepseek, mistral=True)
        answerer = default_answerer()
        assert isinstance(answerer, MistralAnswerer)
        assert answerer.model == ANSWER_MODEL
        assert answerer.model == "mistral-5-flash"


def test_default_answerer_falls_back_to_deepseek_without_mistral_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.ask import default_answerer
    from rag.answer import DeepSeekAnswerer

    _fake_settings(monkeypatch, deepseek=True, mistral=False)
    answerer = default_answerer()
    assert isinstance(answerer, DeepSeekAnswerer)
    assert answerer.model == "deepseek-flash"


def test_default_answerer_raises_without_any_provider_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from app.ask import default_answerer

    monkeypatch.setattr(
        "app.config.get_settings",
        lambda: SimpleNamespace(deepseek_api_key=None, mistral_api_key=None),
    )
    with pytest.raises(RuntimeError):
        default_answerer()


def test_model_agent_factory_routes_catalog_ids_to_matching_answerers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`deepseek` builds a DeepSeek-backed agent; Mistral ids build Mistral agents with the
    id passed through (the factory never rewrites the model)."""
    from app.ask import _default_agent, get_model_agent_factory
    from rag.answer import DeepSeekAnswerer, MistralAnswerer

    captured: dict[str, Any] = {}

    def fake_make_agent(rules: str, tracing: Any, engine: Any = None, answerer: Any = None) -> Any:
        captured["answerer"] = answerer
        return lambda state: state

    _fake_settings(monkeypatch, deepseek=True)
    monkeypatch.setattr("app.ask.make_agent", fake_make_agent)
    _default_agent.cache_clear()
    try:
        factory = get_model_agent_factory()
        factory("deepseek")
        assert isinstance(captured["answerer"], DeepSeekAnswerer)
        assert captured["answerer"].model == "deepseek-flash"
        for mistral_id in (
            "mistral-5-flash",
            "mistral-large-4-0",
            "zai-glm-5-3",
            "deepseek-v4-1-flash-1017",
        ):
            factory(mistral_id)
            assert isinstance(captured["answerer"], MistralAnswerer)
            assert captured["answerer"].model == mistral_id
    finally:
        _default_agent.cache_clear()


def test_ask_routes_non_default_models_to_the_factory(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With MISTRAL_API_KEY present, `mistral-5-flash` IS the default and bypasses the
    factory; other catalog ids go through it. Without MISTRAL_API_KEY, `deepseek` IS the
    default and bypasses it."""
    from app.ask import get_model_agent_factory

    seen_models: list[str] = []
    graph = build_graph(Deps(FakeRetriever([SHEET]), FakeAnswerer(SUPPORTED)))

    def factory(model: str) -> Any:
        seen_models.append(model)
        return graph.invoke

    client.app.dependency_overrides[get_model_agent_factory] = lambda: factory  # type: ignore[attr-defined]

    _fake_settings(monkeypatch, deepseek=True, mistral=True)
    res = client.post("/ask", json={"question": QUESTION, "model": "mistral-5-flash"})
    assert res.status_code == 200
    assert seen_models == []  # equals the resolved default: the default agent answers
    res = client.post("/ask", json={"question": QUESTION, "model": "deepseek"})
    assert res.status_code == 200
    assert seen_models == ["deepseek"]
    res = client.post("/ask", json={"question": QUESTION, "model": "zai-glm-5-3"})
    assert res.status_code == 200
    assert seen_models == ["deepseek", "zai-glm-5-3"]
    res_large = client.post("/ask", json={"question": QUESTION, "model": "mistral-large-4-0"})
    assert res_large.status_code == 200
    assert seen_models == ["deepseek", "zai-glm-5-3", "mistral-large-4-0"]

    seen_models.clear()
    _fake_settings(monkeypatch, deepseek=True, mistral=False)
    res = client.post("/ask", json={"question": QUESTION, "model": "deepseek"})
    assert res.status_code == 200
    assert seen_models == []  # fallback default when MISTRAL_API_KEY is unset
    res = client.post("/ask", json={"question": QUESTION, "model": "mistral-5-flash"})
    assert res.status_code == 200
    assert seen_models == ["mistral-5-flash"]
