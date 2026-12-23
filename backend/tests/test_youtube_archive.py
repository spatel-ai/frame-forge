"""YouTube videos are archived or cancelled, never deleted (D-105, owner 2026-12-23)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text

from app.core.config import Settings
from app.providers import MockProvider
from app.wallet import ledger
from app.youtube.db import CANCELLED, YouTubeJobConflict
from app.youtube.schemas import CreateYouTubeJobIn
from app.youtube.service import YouTubeService


def _seed_user(engine, user_id: str, credits: int) -> None:
    now = datetime.now(timezone.utc)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, email, name, password_hash, email_verified_at, created_at) "
                "VALUES (:id, :email, :name, 'hash', :now, :now)"
            ),
            {"id": user_id, "email": f"{user_id}@example.com", "name": user_id, "now": now},
        )
        ledger.grant(conn, user_id, credits, ref_id=f"seed-{user_id}", created_by="test")


def _service(database_url: str, tmp_path: Path) -> tuple[Any, YouTubeService]:
    engine = create_engine(database_url)
    settings = Settings(database_url=database_url, data_dir=tmp_path)
    return engine, YouTubeService(settings, engine, MockProvider(settings))


def _set_status(engine, job_id: str, status: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE youtube_jobs SET status = :s WHERE id = :id"), {"s": status, "id": job_id}
        )


def _releases(engine, job_id: str) -> int:
    with engine.connect() as conn:
        return int(
            conn.execute(
                text(
                    "SELECT count(*) FROM ledger_entries "
                    "WHERE ref_id LIKE :id || '%' AND kind = 'release'"
                ),
                {"id": job_id},
            ).scalar_one()
        )


# ---- Migration ----------------------------------------------------------------------------


def test_archive_migration_adds_column_and_cancelled_status(empty_schema, admin_engine):
    """D-105: 0025 adds a nullable `archived_at` and the `cancelled` status; downgrade turns
    cancelled jobs into failed ones before the old status rule comes back."""
    cfg = empty_schema.alembic_config()
    command.upgrade(cfg, "0025")
    cols = {
        c["name"]: c for c in inspect(admin_engine).get_columns("youtube_jobs", empty_schema.name)
    }
    assert cols["archived_at"]["nullable"] is True
    now = datetime.now(timezone.utc)
    with admin_engine.begin() as conn:
        conn.execute(text(f'SET search_path TO "{empty_schema.name}"'))
        conn.execute(
            text(
                "INSERT INTO users (id, email, name, password_hash, created_at) "
                "VALUES ('u-m', 'u-m@example.com', 'u', 'h', :now)"
            ),
            {"now": now},
        )
        conn.execute(
            text(
                "INSERT INTO youtube_jobs (id, user_id, status, language, prompt, credits_held, "
                "created_at, updated_at) VALUES ('j-m', 'u-m', 'cancelled', 'English', 'p', 25, "
                ":now, :now)"
            ),
            {"now": now},
        )
    command.downgrade(cfg, "0024")
    cols = {c["name"] for c in inspect(admin_engine).get_columns("youtube_jobs", empty_schema.name)}
    assert "archived_at" not in cols
    with admin_engine.connect() as conn:
        status = conn.execute(
            text(f"SELECT status FROM \"{empty_schema.name}\".youtube_jobs WHERE id = 'j-m'")
        ).scalar_one()
    assert status == "failed"


# ---- Store --------------------------------------------------------------------------------


def test_archive_and_restore_are_idempotent_and_keep_everything(database_url, tmp_path):
    """D-105: archiving a finished video only marks it; doing it twice keeps the first time.
    Restore clears the mark, twice is fine too. The row is never removed."""
    engine, service = _service(database_url, tmp_path)
    _seed_user(engine, "u-a", 500)
    job = service.enqueue("u-a", CreateYouTubeJobIn(prompt="Explain how bees make honey"))
    _set_status(engine, job["id"], "completed")

    first = service.store.set_archived(job["id"], "u-a", True)
    assert first is not None and first["archived_at"] is not None
    again = service.store.set_archived(job["id"], "u-a", True)
    assert again is not None and again["archived_at"] == first["archived_at"]

    restored = service.store.set_archived(job["id"], "u-a", False)
    assert restored is not None and restored["archived_at"] is None
    assert service.store.set_archived(job["id"], "u-a", False)["archived_at"] is None
    assert service.store.get(job["id"]) is not None


def test_archive_refuses_unfinished_jobs(database_url, tmp_path):
    """D-105: only a completed, failed or cancelled video can be archived."""
    engine, service = _service(database_url, tmp_path)
    _seed_user(engine, "u-u", 500)
    job = service.enqueue("u-u", CreateYouTubeJobIn(prompt="Explain how bees make honey"))
    for status in ("queued", "planning", "assets_ready", "rendering", "uploading"):
        _set_status(engine, job["id"], status)
        with pytest.raises(YouTubeJobConflict):
            service.store.set_archived(job["id"], "u-u", True)
    for status in ("completed", "failed", "cancelled"):
        _set_status(engine, job["id"], status)
        assert service.store.set_archived(job["id"], "u-u", True) is not None


def test_cancel_twice_releases_once(database_url, tmp_path):
    """D-105: cancelling a queued video returns its held credits in the same transaction as the
    status change; a second cancel returns the cancelled job and moves nothing."""
    engine, service = _service(database_url, tmp_path)
    _seed_user(engine, "u-c", 500)
    job = service.enqueue("u-c", CreateYouTubeJobIn(prompt="Explain how bees make honey"))
    held = ledger.get_wallet(engine, "u-c").reserved_credits
    assert held == job["credits_held"]

    def release(conn):
        return ledger.youtube_release(conn, "u-c", job["id"], attempt=1)

    cancelled = service.store.cancel_owned(job["id"], "u-c", release_step=release)
    assert cancelled is not None and cancelled["status"] == CANCELLED
    assert ledger.get_wallet(engine, "u-c").reserved_credits == 0
    again = service.store.cancel_owned(job["id"], "u-c", release_step=release)
    assert again is not None and again["status"] == CANCELLED
    assert _releases(engine, job["id"]) == 1
    assert service.store.claim_next_queued("w1", 60) is None


def test_cancel_after_claim_is_refused_and_moves_no_credits(database_url, tmp_path):
    """D-105: once the worker has claimed the video, cancel is refused and no credits move."""
    engine, service = _service(database_url, tmp_path)
    _seed_user(engine, "u-k", 500)
    job = service.enqueue("u-k", CreateYouTubeJobIn(prompt="Explain how bees make honey"))
    assert service.store.claim_next_queued("w1", 60) is not None
    with pytest.raises(YouTubeJobConflict):
        service.store.cancel_owned(
            job["id"],
            "u-k",
            release_step=lambda conn: ledger.youtube_release(conn, "u-k", job["id"], attempt=1),
        )
    assert _releases(engine, job["id"]) == 0
    assert ledger.get_wallet(engine, "u-k").reserved_credits == job["credits_held"]


def test_nothing_can_delete_a_job(database_url, tmp_path):
    """D-105: the store has no way to delete a YouTube job, and the API has no DELETE route for
    one; archive, restore and cancel are its only actions."""
    from app.main import create_app

    _engine, service = _service(database_url, tmp_path)
    assert not hasattr(service.store, "delete_owned")
    assert not hasattr(service, "delete_job")
    settings = Settings(database_url=database_url, data_dir=tmp_path)
    paths = create_app(settings).openapi()["paths"]
    assert "delete" not in paths["/api/v1/youtube/jobs/{job_id}"]
    for action in ("archive", "restore", "cancel"):
        assert set(paths[f"/api/v1/youtube/jobs/{{job_id}}/{action}"]) == {"post"}


# ---- Service (what the routes return) ----------------------------------------------------


def test_archived_video_keeps_its_file_and_link_and_cancel_returns_credits(database_url, tmp_path):
    """D-105: archiving a ready video keeps its file and its play link; the answer carries
    `archived_at`. Cancelling a queued video returns its credits and says Cancelled. Wrong
    states are 409 with a plain message; another user's job is 404."""
    import asyncio

    from app.core.errors import ApiError

    engine = create_engine(database_url)
    _seed_user(engine, "u-s", 500)
    _seed_user(engine, "u-o", 500)
    settings = Settings(database_url=database_url, data_dir=tmp_path, youtube_worker_mode="mock")
    service = YouTubeService(settings, engine, MockProvider(settings))

    done = service.enqueue("u-s", CreateYouTubeJobIn(prompt="Explain heat pumps clearly"))
    assert asyncio.run(service.process_one_queued()) is True
    video = service.job_dir(done["id"]) / "final.mp4"
    assert video.is_file()

    out = service.archive_job("u-s", done["id"])
    assert out.archived_at is not None and out.video_url is not None
    assert video.is_file()
    assert service.restore_job("u-s", done["id"]).archived_at is None

    queued = service.enqueue("u-s", CreateYouTubeJobIn(prompt="Explain solar cells clearly"))
    with pytest.raises(ApiError) as err:
        service.archive_job("u-s", queued["id"])
    assert (err.value.status_code, err.value.code) == (409, "job_not_finished")
    with pytest.raises(ApiError) as err:
        service.cancel_job("u-o", queued["id"])
    assert (err.value.status_code, err.value.code) == (404, "job_not_found")

    cancelled = service.cancel_job("u-s", queued["id"])
    assert cancelled.status == "cancelled"
    assert ledger.get_wallet(engine, "u-s").reserved_credits == 0
    with pytest.raises(ApiError) as err:
        service.cancel_job("u-s", done["id"])
    assert (err.value.status_code, err.value.code) == (409, "job_not_queued")
    for action in (service.archive_job, service.restore_job):
        with pytest.raises(ApiError) as err:
            action("u-o", done["id"])
        assert err.value.status_code == 404


def test_archived_videos_have_their_own_list_so_none_is_lost(database_url, tmp_path):
    """D-105 (review): the list returns at most 50 jobs. Archived jobs come in their own list,
    so with no delete any more an old archived video can still be found and restored. The main
    list leaves archived jobs out."""
    engine, service = _service(database_url, tmp_path)
    _seed_user(engine, "u-l", 5000)
    ids = []
    for i in range(60):
        job = service.enqueue("u-l", CreateYouTubeJobIn(prompt=f"Explain topic number {i} clearly"))
        ids.append(job["id"])
    with engine.begin() as conn:
        conn.execute(text("UPDATE youtube_jobs SET status = 'completed' WHERE user_id = 'u-l'"))
    oldest = ids[:20]
    for job_id in oldest:
        service.store.set_archived(job_id, "u-l", True)

    main = service.store.list_for_user("u-l", archived=False)
    archived = service.store.list_for_user("u-l", archived=True)
    assert {j["id"] for j in archived} == set(oldest)
    assert {j["id"] for j in main} == set(ids[20:])
    assert all(j["archived_at"] is None for j in main)
