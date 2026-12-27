from __future__ import annotations

from collections.abc import Generator
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import Settings, get_settings


class Base(DeclarativeBase):
    """Shared SQLAlchemy declarative base for all modules."""


def build_engine(settings: Settings | None = None, database_url: str | None = None) -> Engine:
    """Create a portable SQLAlchemy engine for PostgreSQL or SQLite."""
    cfg = settings or get_settings()
    url = database_url or cfg.normalized_database_url
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://") :]

    if url.startswith("sqlite"):
        connect_args: dict[str, object] = {"check_same_thread": False}
        kwargs: dict[str, object] = {"connect_args": connect_args, "future": True}
        if url in ("sqlite://", "sqlite:///:memory:"):
            kwargs["poolclass"] = StaticPool
        engine = create_engine(url, **kwargs)

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_conn, _conn_record) -> None:  # type: ignore[no-untyped-def]
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.execute("PRAGMA busy_timeout=5000;")
            if url not in ("sqlite://", "sqlite:///:memory:"):
                cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.close()

        return engine

    # PostgreSQL (Neon / Supabase / self-hosted)
    # Pooled endpoints (e.g., Neon `-pooler` / PgBouncer) reject startup `options`.
    pg_connect_args: dict[str, object] = {}
    if "-pooler" not in url and "pgbouncer" not in url.lower():
        pg_connect_args["options"] = f"-c statement_timeout={cfg.db_statement_timeout_ms}"

    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        pool_timeout=10,
        connect_args=pg_connect_args,
        future=True,
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


# Lazy process-default engine/sessionmaker (overridable via FastAPI dependency_overrides)
_default_engine: Engine | None = None
_default_session_factory: sessionmaker[Session] | None = None


def get_engine() -> Engine:
    global _default_engine
    if _default_engine is None:
        _default_engine = build_engine()
    return _default_engine


def get_session_factory() -> sessionmaker[Session]:
    global _default_session_factory
    if _default_session_factory is None:
        _default_session_factory = create_session_factory(get_engine())
    return _default_session_factory


def init_db(engine: Engine | None = None) -> None:
    """Create all registered module tables idempotently."""
    target = engine or get_engine()
    Base.metadata.create_all(bind=target)


def get_db() -> Generator[Session, None, None]:
    db = get_session_factory()()
    try:
        yield db
    finally:
        db.close()
