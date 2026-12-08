"""Database engine construction (synchronous SQLAlchemy, decision D-023)."""

import logging
import time
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.orm import DeclarativeBase

log = logging.getLogger(__name__)

_TRANSIENT_STARTUP_MARKERS = (
    "starting up",
    "shutting down",
    "recovery mode",
    "connection refused",
    "actively refused it",
    "could not connect",
    "is the server running",
    "timeout expired",
    "connection timed out",
)
_PERMANENT_DB_MARKERS = (
    "password authentication failed",
    "authentication failed",
    "does not exist",
    "no pg_hba.conf entry",
)


class Base(DeclarativeBase):
    """The one declarative base: every feature's models register their tables on it, so Alembic
    sees them all."""


class DatabaseNotReady(RuntimeError):
    """The database cannot be used yet; the message says what to run."""


def make_engine(url: str) -> Engine:
    # connect_timeout (libpq, seconds) makes an unreachable host fail fast instead of hanging.
    return create_engine(url, pool_pre_ping=True, connect_args={"connect_timeout": 5})


ALEMBIC_INI = Path(__file__).resolve().parents[2] / "alembic.ini"


def latest_revision() -> str | None:
    """The newest migration in the code (Alembic head)."""
    return ScriptDirectory.from_config(Config(str(ALEMBIC_INI))).get_current_head()


def _behind_message(engine: Engine) -> str:
    where = engine.url.render_as_string(hide_password=True)
    return (
        f"The database at {where} is not up to date. Run `uv run alembic upgrade head` "
        "in backend/, then try again."
    )


def _check_once(engine: Engine, behind: str) -> None:
    try:
        with engine.connect() as conn:
            current = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
    except ProgrammingError:  # no alembic_version table: never migrated
        raise DatabaseNotReady(behind) from None
    if current != latest_revision():
        raise DatabaseNotReady(behind)


def _unreachable_error(engine: Engine) -> DatabaseNotReady:
    where = engine.url.render_as_string(hide_password=True)
    return DatabaseNotReady(
        f"Cannot reach the database at {where}. Start it from the repo root with "
        "`docker compose up -d db`, then try again."
    )


def _is_transient_startup_error(exc: OperationalError) -> bool:
    message = str(exc).lower()
    if any(marker in message for marker in _PERMANENT_DB_MARKERS):
        return False
    return any(marker in message for marker in _TRANSIENT_STARTUP_MARKERS)


def check_database(engine: Engine) -> None:
    """Fail fast at start-up if the database is unreachable or not migrated to the newest
    migration in the code. Never runs migrations itself."""
    try:
        _check_once(engine, _behind_message(engine))
    except OperationalError:
        raise _unreachable_error(engine) from None


def wait_for_database(engine: Engine, *, attempts: int = 8, delay_seconds: float = 1.0) -> None:
    """Verify the database at startup, tolerating brief PostgreSQL boot or restart delays."""
    behind = _behind_message(engine)
    for attempt in range(1, max(1, attempts) + 1):
        try:
            _check_once(engine, behind)
            return
        except OperationalError as exc:
            if attempt >= attempts or not _is_transient_startup_error(exc):
                raise _unreachable_error(engine) from None
            log.warning(
                "Database startup check waiting for PostgreSQL (%d/%d): %s",
                attempt,
                attempts,
                type(exc).__name__,
            )
            time.sleep(delay_seconds)
