"""Database engine and session factories."""

from typing import Any

from sqlalchemy import Engine, create_engine


def make_engine(
    database_url: str,
    *,
    pool_size: int = 4,
    max_overflow: int = 4,
    pool_recycle: int = 300,
    statement_timeout_ms: int = 0,
    idle_in_transaction_timeout_ms: int = 0,
) -> Engine:
    """Build a SQLAlchemy `Engine`.

    SQLite URLs skip pool sizing and PostgreSQL startup `options`. For PostgreSQL,
    `statement_timeout_ms` and `idle_in_transaction_timeout_ms` default to `0` (disabled) so
    long-running CLI/ingestion commands (such as `refresh_bm25_stats()`) are unaffected; the
    API runtime (`app.runtime.api_engine`) passes its configured timeouts explicitly.
    """
    if database_url.startswith("sqlite"):
        return create_engine(database_url)

    kwargs: dict[str, Any] = {
        "pool_pre_ping": True,
        "pool_size": pool_size,
        "max_overflow": max_overflow,
        "pool_recycle": pool_recycle,
    }
    options: list[str] = []
    if statement_timeout_ms > 0:
        options.append(f"-c statement_timeout={statement_timeout_ms}")
    if idle_in_transaction_timeout_ms > 0:
        options.append(f"-c idle_in_transaction_session_timeout={idle_in_transaction_timeout_ms}")
    if options:
        kwargs["connect_args"] = {"options": " ".join(options)}
    return create_engine(database_url, **kwargs)
