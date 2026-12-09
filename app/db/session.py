"""PostgreSQL engine and session factory; importing this module opens no connection."""

from collections.abc import Generator

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings


def create_database_engine(database_url: str | None = None) -> Engine:
    """Create an engine explicitly from a URL or P0_DATABASE_URL."""
    url = database_url or get_settings().p0_database_url
    if not url:
        raise RuntimeError("PostgreSQL is not configured; set P0_DATABASE_URL first")
    if not url.startswith("postgresql+psycopg://"):
        raise ValueError("P0_DATABASE_URL must use the postgresql+psycopg:// driver")
    return create_engine(url, pool_pre_ping=True)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Create a Session factory with explicit transaction ownership."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_session(factory: sessionmaker[Session]) -> Generator[Session, None, None]:
    """Yield a request-scoped Session without committing implicitly."""
    with factory() as session:
        yield session
