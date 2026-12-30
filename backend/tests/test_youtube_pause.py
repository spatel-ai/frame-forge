"""Pause on Claude's usage limit, Continue, Cancel, and shutdown recovery (D-110)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from test_youtube_long_video import (
    StandaloneWorker,
    _drain,
    _ledger_ok,
    _long_setup,
    _rows,
)

from app.core.errors import ApiError
from app.wallet import ledger

# The worker is importable only after test_youtube_long_video has set the path.
# isort: off
from openmontage_worker import long_video as lv
from openmontage_worker import runner as om_runner
from openmontage_worker.claude_cli import ClaudeCliError, ClaudeLimitReached, cli_error, is_limit
from openmontage_worker.worker import PAUSE_MESSAGE

# isort: on

_LIMIT = ClaudeLimitReached("Claude agent failed (exit 1, reason usage_limit_reached): limit")


def _limit_on(part_index: int | None, monkeypatch):
    """Claude is out of limit for one part (or for every job when part_index is None)."""
    real = om_runner.render_youtube_job

    def render(job_row, *args, **kwargs):
        if part_index is None or job_row.get("part_index") == part_index:
            raise _LIMIT
        return real(job_row, *args, **kwargs)

    monkeypatch.setattr("openmontage_worker.worker.render_youtube_job", render)
    return real


def _parts(engine, parent_id: str) -> dict[int, dict]:
    rows = _rows(engine, "SELECT * FROM youtube_jobs WHERE parent_id = :p", p=parent_id)
    return {int(r["part_index"]): r for r in rows}


def test_the_limit_is_found_in_the_cli_reason_and_in_a_chain_of_errors():
    assert isinstance(cli_error("usage_limit_reached", "x"), ClaudeLimitReached)
    plain = cli_error("rate_limit", "x")
    assert isinstance(plain, ClaudeCliError) and not isinstance(plain, ClaudeLimitReached)
    try:
        try:
            raise _LIMIT
        except ClaudeLimitReached as exc:
            raise RuntimeError("render step failed") from exc
    except RuntimeError as wrapped:
        assert is_limit(wrapped)
    assert not is_limit(RuntimeError("other"))


def test_a_limit_while_drawing_the_kit_is_not_swallowed(monkeypatch):
    """Without this the long video would go on without its drawings, and its parts would differ."""

    def no_limit(**_kwargs):
        raise _LIMIT

    monkeypatch.setattr(lv, "kit_sync", no_limit)
    monkeypatch.setattr(lv, "world_sync", no_limit)
    settings = type("S", (), {"claude_cli": "c", "claude_model": "m"})()
    settings.claude_atelier_timeout_seconds = 1.0
    with pytest.raises(ClaudeLimitReached):
        lv._draw_kit({}, "", settings)
    with pytest.raises(ClaudeLimitReached):
        lv._build_world({}, "", settings)


def test_a_limit_on_a_part_pauses_the_video_and_keeps_the_parts_made(
    database_url, tmp_path, monkeypatch
):
    """D-110: the video is paused, not failed; finished parts and the held credits stay."""
    engine, service, job, other, w_settings = _long_setup(database_url, tmp_path, seconds=180)
    held = ledger.get_wallet(engine, "u1").reserved_credits
    _limit_on(2, monkeypatch)

    _drain(StandaloneWorker(w_settings))

    parent = service.store.get(job["id"])
    assert parent["status"] == "paused" and parent["error"] == PAUSE_MESSAGE
    parts = _parts(engine, job["id"])
    assert parts[1]["status"] == "completed"
    assert parts[2]["status"] == "paused" and parts[2]["render_attempts"] == 0
    assert parts[2]["attempts"] == 0  # a pause gives back the start it used
    assert {parts[i]["status"] for i in parts if i > 2} == {"paused"}
    assert (tmp_path / "youtube" / job["id"] / "parts").is_dir()
    assert ledger.get_wallet(engine, "u1").reserved_credits == held
    assert service.to_out(parent).status == "paused"
    assert service.store.get(other["id"])["status"] == "completed"
    assert _ledger_ok(engine, "u1")


def test_continue_makes_only_the_missing_parts_and_charges_once(
    database_url, tmp_path, monkeypatch
):
    engine, service, job, _other, w_settings = _long_setup(database_url, tmp_path, seconds=180)
    real = _limit_on(2, monkeypatch)
    _drain(StandaloneWorker(w_settings))
    made_first = _parts(engine, job["id"])[1]["updated_at"]

    out = service.continue_job("u1", job["id"])
    assert out.status == "rendering" and out.error is None
    assert {p["status"] for i, p in _parts(engine, job["id"]).items() if i > 1} == {"queued"}
    with pytest.raises(ApiError) as twice:
        service.continue_job("u1", job["id"])
    assert twice.value.status_code == 409 and twice.value.code == "job_not_paused"

    monkeypatch.setattr("openmontage_worker.worker.render_youtube_job", real)
    _drain(StandaloneWorker(w_settings))

    parent = service.store.get(job["id"])
    assert parent["status"] == "completed" and parent["credits_captured"] is True
    assert _parts(engine, job["id"])[1]["updated_at"] == made_first  # part 1 was not made again
    wallet = ledger.get_wallet(engine, "u1")
    assert wallet.reserved_credits == 0 and wallet.balance_credits < 500
    assert _ledger_ok(engine, "u1")


def test_still_out_of_limit_after_continue_pauses_again(database_url, tmp_path, monkeypatch):
    engine, service, job, _other, w_settings = _long_setup(database_url, tmp_path, seconds=180)
    _limit_on(2, monkeypatch)
    _drain(StandaloneWorker(w_settings))
    service.continue_job("u1", job["id"])
    _drain(StandaloneWorker(w_settings))
    parent = service.store.get(job["id"])
    assert parent["status"] == "paused" and parent["error"] == PAUSE_MESSAGE
    assert "failed" not in {p["status"] for p in _parts(engine, job["id"]).values()}


def test_continue_is_only_for_the_owner(database_url, tmp_path, monkeypatch):
    engine, service, job, _other, w_settings = _long_setup(database_url, tmp_path, seconds=180)
    _limit_on(2, monkeypatch)
    _drain(StandaloneWorker(w_settings))
    with pytest.raises(ApiError) as other_user:
        service.continue_job("u2", job["id"])
    assert other_user.value.status_code == 404
    assert service.store.get(job["id"])["status"] == "paused"


def test_cancelling_a_paused_video_returns_its_credits_once(database_url, tmp_path, monkeypatch):
    engine, service, job, _other, w_settings = _long_setup(database_url, tmp_path, seconds=180)
    _limit_on(2, monkeypatch)
    _drain(StandaloneWorker(w_settings))

    out = service.cancel_job("u1", job["id"])
    again = service.cancel_job("u1", job["id"])

    assert out.status == again.status == "cancelled"
    statuses = {p["status"] for p in _parts(engine, job["id"]).values()}
    assert statuses <= {"completed", "cancelled"}
    wallet = ledger.get_wallet(engine, "u1")
    assert (wallet.balance_credits, wallet.reserved_credits) == (500, 0)
    assert _ledger_ok(engine, "u1")


def test_a_short_video_is_paused_and_continued(database_url, tmp_path, monkeypatch):
    engine, service, _job, other, w_settings = _long_setup(database_url, tmp_path)
    real = _limit_on(None, monkeypatch)
    worker = StandaloneWorker(w_settings)
    worker.run_once()  # the short video of u2 is first in the queue

    paused = service.store.get(other["id"])
    assert paused["status"] == "paused" and paused["attempts"] == 0
    assert ledger.get_wallet(engine, "u2").reserved_credits == other["credits_held"]

    service.continue_job("u2", other["id"])
    monkeypatch.setattr("openmontage_worker.worker.render_youtube_job", real)
    _drain(worker)
    assert service.store.get(other["id"])["status"] == "completed"
    assert _ledger_ok(engine, "u2")


def test_a_part_taken_while_its_video_is_paused_waits_and_is_not_cancelled(
    database_url, tmp_path, monkeypatch
):
    engine, service, job, _other, w_settings = _long_setup(database_url, tmp_path, seconds=180)
    _limit_on(2, monkeypatch)
    _drain(StandaloneWorker(w_settings))
    # A part put back in the queue by hand, as a race would: it must wait with its video.
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE youtube_jobs SET status = 'queued' WHERE parent_id = :p AND part_index = 3"
            ),
            {"p": job["id"]},
        )
    StandaloneWorker(w_settings).run_once()
    assert _parts(engine, job["id"])[3]["status"] == "paused"


def test_an_ordinary_error_still_fails_as_before(database_url, tmp_path, monkeypatch):
    engine, service, _job, other, w_settings = _long_setup(database_url, tmp_path)

    def broken(*_a, **_k):
        raise RuntimeError("render broke")

    monkeypatch.setattr("openmontage_worker.worker.render_youtube_job", broken)
    StandaloneWorker(w_settings).run_once()
    assert service.store.get(other["id"])["status"] == "failed"


def _expire(engine, job_id: str, attempts: int) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE youtube_jobs SET status = 'rendering', worker_id = 'gone', "
                "attempts = :a, lease_expires_at = :t WHERE id = :id"
            ),
            {"a": attempts, "t": datetime.now(timezone.utc) - timedelta(minutes=1), "id": job_id},
        )


def test_a_shutdown_does_not_count_as_a_failed_try(database_url, tmp_path):
    """D-110: a job whose worker vanished is queued again until it has been started 4 times."""
    engine, service, _job, other, _w = _long_setup(database_url, tmp_path)
    _expire(engine, other["id"], attempts=3)
    service.recover_expired_leases()
    row = service.store.get(other["id"])
    assert row["status"] == "queued" and row["render_attempts"] == 0

    _expire(engine, other["id"], attempts=4)
    service.recover_expired_leases()
    row = service.store.get(other["id"])
    assert row["status"] == "failed"
    wallet = ledger.get_wallet(engine, "u2")
    assert (wallet.balance_credits, wallet.reserved_credits) == (500, 0)
    assert _ledger_ok(engine, "u2")
