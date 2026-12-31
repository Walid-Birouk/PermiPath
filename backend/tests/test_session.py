"""Unit tests for `db.session.make_engine` pool sizing, Postgres timeouts, and SQLite guard."""

from typing import Any

import pytest

from db import session as session_mod


def test_make_engine_postgres_passes_pool_and_timeout_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_create_engine(url: str, **kwargs: Any) -> Any:
        captured["url"] = url
        captured["kwargs"] = kwargs
        return object()

    monkeypatch.setattr(session_mod, "create_engine", fake_create_engine)
    session_mod.make_engine(
        "postgresql+psycopg://u:p@localhost:5432/db",
        pool_size=4,
        max_overflow=4,
        statement_timeout_ms=15_000,
        idle_in_transaction_timeout_ms=30_000,
    )
    assert captured["kwargs"]["pool_size"] == 4
    assert captured["kwargs"]["max_overflow"] == 4
    assert captured["kwargs"]["pool_pre_ping"] is True
    assert captured["kwargs"]["connect_args"] == {
        "options": "-c statement_timeout=15000 -c idle_in_transaction_session_timeout=30000"
    }


def test_make_engine_zero_timeouts_omit_connect_args(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_create_engine(url: str, **kwargs: Any) -> Any:
        captured["kwargs"] = kwargs
        return object()

    monkeypatch.setattr(session_mod, "create_engine", fake_create_engine)
    session_mod.make_engine("postgresql+psycopg://u:p@localhost:5432/db")
    assert "connect_args" not in captured["kwargs"]


def test_make_engine_sqlite_skips_pool_and_postgres_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    def fake_create_engine(url: str, **kwargs: Any) -> Any:
        captured["url"] = url
        captured["kwargs"] = kwargs
        return object()

    monkeypatch.setattr(session_mod, "create_engine", fake_create_engine)
    session_mod.make_engine(
        "sqlite:///:memory:",
        pool_size=4,
        max_overflow=4,
        statement_timeout_ms=15_000,
        idle_in_transaction_timeout_ms=30_000,
    )
    assert captured["url"] == "sqlite:///:memory:"
    assert captured["kwargs"] == {}
