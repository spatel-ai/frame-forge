"""Migration 0016 (T-591; D-079): cloned_voices, jobs.my_voice_id and the clone ledger kinds go up
and down. Runs in a throwaway schema (see test_migrations.py). Free."""

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import NullPool

USER = (
    "INSERT INTO users (id, name, email, password_hash, created_at) "
    "VALUES ('u1', 'T', 't@example.com', 'x', now())"
)
VOICE = (
    "INSERT INTO cloned_voices (id, user_id, name, status, languages, sample_seconds, "
    "consent_version, consent_at, created_at, updated_at) "
    "VALUES (:id, 'u1', :name, :status, 'English,Hindi', 12, 'v', now(), now(), now())"
)
CHARGE = (
    "INSERT INTO ledger_entries (id, user_id, kind, credits, reserved_delta, balance_after, "
    "reserved_after, ref_type, ref_id, created_at) "
    "VALUES (:id, 'u1', 'clone_charge', 0, 0, 0, 0, 'cloned_voice', :id, now())"
)


def test_0016_up_and_down(empty_schema):
    cfg = empty_schema.alembic_config()
    command.upgrade(cfg, "head")
    engine = create_engine(empty_schema.url, poolclass=NullPool)
    try:
        insp = inspect(engine)
        assert {c["name"] for c in insp.get_columns("cloned_voices")} == {
            "id", "user_id", "name", "status", "provider_voice_id", "languages", "sample_seconds",
            "preview_file", "failure_reason", "consent_version", "consent_at", "created_at",
            "updated_at", "deleted_at",
        }  # fmt: skip
        assert "my_voice_id" in {c["name"] for c in insp.get_columns("jobs")}
        with engine.begin() as conn:
            conn.execute(text(USER))
            conn.execute(text(VOICE), {"id": "v1", "name": "Mine", "status": "cloning"})
            conn.execute(text(CHARGE), {"id": "c1"})  # the widened kind CHECK accepts it
        for bad in ({"name": "Mine", "status": "bogus"}, {"name": "", "status": "ready"},
                    {"name": "x" * 41, "status": "ready"}):  # fmt: skip
            with pytest.raises(IntegrityError, match="ck_cloned_voices"):
                with engine.begin() as conn:
                    conn.execute(text(VOICE), {"id": "v2", **bad})
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM ledger_entries"))  # so the narrower CHECK can return

        command.downgrade(cfg, "0015")
        insp = inspect(engine)
        assert not insp.has_table("cloned_voices")
        assert "my_voice_id" not in {c["name"] for c in insp.get_columns("jobs")}
        with pytest.raises(IntegrityError, match="ck_ledger_entries_kind"):
            with engine.begin() as conn:
                conn.execute(text(CHARGE), {"id": "c2"})
        command.upgrade(cfg, "head")
    finally:
        engine.dispose()
