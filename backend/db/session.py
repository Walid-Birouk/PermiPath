"""Database engine and session factories."""

from sqlalchemy import Engine, create_engine


def make_engine(database_url: str) -> Engine:
    return create_engine(
        database_url,
        pool_pre_ping=True,
        pool_size=4,
        max_overflow=4,
        pool_recycle=300,
    )
