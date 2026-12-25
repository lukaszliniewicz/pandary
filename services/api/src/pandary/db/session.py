from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from pandary.config import Settings, get_settings
from pandary.db.locks import configure_lock_engine


def create_engine(settings: Settings | None = None) -> AsyncEngine:
    resolved = settings or get_settings()
    engine = create_async_engine(
        resolved.database_url.get_secret_value(),
        pool_size=resolved.database_pool_size,
        max_overflow=resolved.database_pool_max_overflow,
        pool_timeout=resolved.database_pool_timeout_seconds,
        pool_pre_ping=True,
        # Pandary's queries are short. PostgreSQL's JIT triggers on planner cost,
        # not row count, and spent about 250 ms compiling each catalogue search
        # that then ran in 40 ms.
        connect_args={"options": "-c jit=off"},
    )
    configure_lock_engine(engine, resolved)
    return engine


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)
