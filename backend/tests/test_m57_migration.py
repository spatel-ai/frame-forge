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
    command.upgrade(cfg, "0016")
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


def test_0018_up_and_down(empty_schema):
    """US-042 migration 0018: idempotency_key (partial unique per user) and
    provider_request_id go up and down cleanly while keeping NULL rows valid."""
    cfg = empty_schema.alembic_config()
    command.upgrade(cfg, "0017")
    engine = create_engine(empty_schema.url, poolclass=NullPool)
    try:
        with engine.begin() as conn:
            conn.execute(text(USER))
            conn.execute(text(VOICE), {"id": "v_existing", "name": "Existing", "status": "ready"})
        command.upgrade(cfg, "0018")
        insp = inspect(engine)
        cols = {c["name"] for c in insp.get_columns("cloned_voices")}
        assert {"idempotency_key", "provider_request_id"} <= cols
        # Multiple NULL idempotency_key rows remain valid; duplicate non-NULL per user fails.
        with engine.begin() as conn:
            conn.execute(text(VOICE), {"id": "v_null_2", "name": "NullTwo", "status": "ready"})
            conn.execute(
                text(
                    "INSERT INTO cloned_voices (id, user_id, name, status, idempotency_key, "
                    "languages, sample_seconds, consent_version, consent_at, created_at, "
                    "updated_at) VALUES ('v_k1', 'u1', 'K1', 'cloning', 'key-1', 'English', 12, "
                    "'v', now(), now(), now())"
                )
            )
        with pytest.raises(IntegrityError, match="ix_cloned_voices_user_idempotency_key"):
            with engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO cloned_voices (id, user_id, name, status, idempotency_key, "
                        "languages, sample_seconds, consent_version, consent_at, created_at, "
                        "updated_at) VALUES ('v_k2', 'u1', 'K2', 'cloning', 'key-1', 'English', "
                        "12, 'v', now(), now(), now())"
                    )
                )
        command.downgrade(cfg, "0017")
        cols_after = {c["name"] for c in inspect(engine).get_columns("cloned_voices")}
        assert "idempotency_key" not in cols_after
        assert "provider_request_id" not in cols_after
        command.upgrade(cfg, "head")
    finally:
        engine.dispose()


def test_0019_up_and_down(empty_schema):
    """Migration 0019: preview_recovery_attempts arrives as 0 on existing voices and goes away
    on downgrade."""
    cfg = empty_schema.alembic_config()
    command.upgrade(cfg, "0018")
    engine = create_engine(empty_schema.url, poolclass=NullPool)
    try:
        with engine.begin() as conn:
            conn.execute(text(USER))
            conn.execute(text(VOICE), {"id": "v_old", "name": "Old", "status": "needs_review"})
        command.upgrade(cfg, "0019")
        with engine.begin() as conn:
            value = conn.execute(
                text("SELECT preview_recovery_attempts FROM cloned_voices WHERE id = 'v_old'")
            ).scalar_one()
        assert value == 0
        command.downgrade(cfg, "0018")
        cols = {c["name"] for c in inspect(engine).get_columns("cloned_voices")}
        assert "preview_recovery_attempts" not in cols
        command.upgrade(cfg, "head")
    finally:
        engine.dispose()
