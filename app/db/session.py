from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase

from app.core.config import get_settings

settings = get_settings()


def normalize_database_url(raw_url: str) -> tuple[str, dict[str, Any]]:
    """Normalize SQLite/Postgres URLs (e.g. Neon/Supabase) for SQLAlchemy async."""
    url = raw_url.strip()
    connect_args: dict[str, Any] = {}

    if url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
        prefix_sep = ":///"
        if prefix_sep in url:
            db_path = url.split(prefix_sep, 1)[1].split("?", 1)[0]
            if db_path and db_path != ":memory:":
                Path(db_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        return url, connect_args

    if url.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url[len("postgres://") :]
    elif url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://") :]

    if url.startswith("postgresql+asyncpg://"):
        parts = urlsplit(url)
        query_items = []
        ssl_mode: str | None = None

        for key, value in parse_qsl(parts.query, keep_blank_values=True):
            lowered = key.lower()
            if lowered == "sslmode":
                ssl_mode = value.lower()
                continue
            if lowered == "channel_binding":
                continue
            query_items.append((key, value))

        if ssl_mode in {"require", "prefer", "verify-ca", "verify-full"}:
            connect_args["ssl"] = "require"

        url = urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(query_items), parts.fragment)
        )

    return url, connect_args


DATABASE_URL, DATABASE_CONNECT_ARGS = normalize_database_url(settings.database_url)
_IS_SQLITE = DATABASE_URL.startswith("sqlite")

engine_kwargs: dict[str, Any] = {
    "echo": settings.app_env == "development",
    "pool_pre_ping": True,
    "connect_args": DATABASE_CONNECT_ARGS,
}
if not _IS_SQLITE:
    engine_kwargs["pool_recycle"] = 300

engine = create_async_engine(DATABASE_URL, **engine_kwargs)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autocommit=False,
    autoflush=False,
)


class Base(DeclarativeBase):
    pass


async def init_db() -> None:
    """Create all tables. Use Alembic for production migrations."""
    import app.models  # noqa: F401

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()
