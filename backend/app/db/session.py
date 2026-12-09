"""Database engine and session helpers (SQLAlchemy 2.0, synchronous).

Why synchronous? SQLAlchemy's sync API is simpler to learn and debug. FastAPI
runs plain `def` routes in a thread pool, and the async pipeline calls the
database through `asyncio.to_thread`, so nothing blocks the event loop.
"""

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool


class Base(DeclarativeBase):
    pass


def make_engine(database_url: str) -> Engine:
    if database_url.startswith("sqlite"):
        # SQLite is only used in tests. An in-memory database lives inside ONE
        # connection, so every thread has to share that same connection.
        return create_engine(
            database_url,
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
    # pool_pre_ping reconnects automatically if the database restarted.
    return create_engine(database_url, pool_pre_ping=True)


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)
