"""Long YouTube videos made in parts (D-108), and the worker money rules they rely on."""

from __future__ import annotations

import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from app.providers import MockProvider
from app.wallet import ledger
from app.youtube.schemas import CreateYouTubeJobIn
from app.youtube.service import YouTubeService

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from openmontage_worker.config import WorkerSettings  # noqa: E402
from openmontage_worker.worker import StandaloneWorker  # noqa: E402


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


def _ledger_ok(engine, user_id: str) -> bool:
    with engine.connect() as conn:
        return ledger.invariant_holds(conn, user_id)


def test_failing_a_job_twice_releases_its_credits_once(database_url, tmp_path):
    """A job failed twice (a retry after a lost lease) must not release its hold twice and eat
    another job's hold (seen 2026-12-28; money rule 4: compare-and-set)."""
    engine = create_engine(database_url)
    _seed_user(engine, "u1", 500)
    settings = Settings(database_url=database_url, data_dir=tmp_path, youtube_worker_mode="mock")
    service = YouTubeService(settings, engine, MockProvider(settings))
    first = service.enqueue("u1", CreateYouTubeJobIn(prompt="Explain black holes"))
    service.enqueue("u1", CreateYouTubeJobIn(prompt="Explain DNS routing"))
    assert ledger.get_wallet(engine, "u1").reserved_credits == 50

    worker = StandaloneWorker(
        WorkerSettings(database_url=database_url, data_dir=tmp_path, worker_mode="mock")
    )
    job = worker.claim_next()
    assert job is not None and job["id"] == first["id"]
    worker._fail_job(job, "boom", capture_charge=False)
    worker._fail_job(job, "boom", capture_charge=False)

    assert ledger.get_wallet(engine, "u1").reserved_credits == 25
    assert _ledger_ok(engine, "u1")


def test_a_worker_that_lost_its_job_does_not_fail_it(database_url, tmp_path):
    """After a lease takeover only the new holder may finish or fail the job."""
    engine = create_engine(database_url)
    _seed_user(engine, "u1", 500)
    settings = Settings(database_url=database_url, data_dir=tmp_path, youtube_worker_mode="mock")
    service = YouTubeService(settings, engine, MockProvider(settings))
    service.enqueue("u1", CreateYouTubeJobIn(prompt="Explain black holes"))
    worker = StandaloneWorker(
        WorkerSettings(database_url=database_url, data_dir=tmp_path, worker_mode="mock")
    )
    job = worker.claim_next()
    assert job is not None
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE youtube_jobs SET worker_id = 'other' WHERE id = :id"), {"id": job["id"]}
        )

    worker._fail_job(job, "boom", capture_charge=False)

    after = service.store.get(job["id"])
    assert after is not None and after["status"] == "rendering"
    assert ledger.get_wallet(engine, "u1").reserved_credits == 25
    assert _ledger_ok(engine, "u1")


def test_parts_migration_adds_columns_statuses_and_free_parts(empty_schema, admin_engine):
    """D-108: migration 0027 adds parent/part columns and the `parts` and `assembling` statuses;
    a part may hold 0 credits, any other non-edit job may not. Downgrade removes the parts."""
    cfg = empty_schema.alembic_config()
    command.upgrade(cfg, "0027")
    schema = empty_schema.name
    now = datetime.now(timezone.utc)
    insert_job = (
        f'INSERT INTO "{schema}".youtube_jobs (id, user_id, language, prompt, credits_held, '
        "status, parent_id, part_index, created_at, updated_at) "
        "VALUES (:id, 'u', 'English', 'p', :credits, :status, :parent, :idx, :now, :now)"
    )
    with admin_engine.begin() as conn:
        conn.execute(
            text(
                f'INSERT INTO "{schema}".users (id, email, name, password_hash, created_at) '
                "VALUES ('u', 'u@example.com', 'u', 'hash', :now)"
            ),
            {"now": now},
        )
        conn.execute(
            text(insert_job),
            {
                "id": "parent",
                "credits": 250,
                "status": "parts",
                "parent": None,
                "idx": None,
                "now": now,
            },
        )
        conn.execute(
            text(insert_job),
            {
                "id": "p1",
                "credits": 0,
                "status": "queued",
                "parent": "parent",
                "idx": 1,
                "now": now,
            },
        )
        conn.execute(
            text(f"UPDATE \"{schema}\".youtube_jobs SET status = 'assembling' WHERE id = 'parent'")
        )
    with pytest.raises(IntegrityError), admin_engine.begin() as conn:
        conn.execute(
            text(insert_job),
            {
                "id": "free",
                "credits": 0,
                "status": "queued",
                "parent": None,
                "idx": None,
                "now": now,
            },
        )
    command.downgrade(cfg, "0026")
    cols = {c["name"] for c in inspect(admin_engine).get_columns("youtube_jobs", schema)}
    assert not cols & {"parent_id", "part_index", "part_count", "part_plan"}
    with admin_engine.connect() as conn:
        rows = conn.execute(text(f'SELECT id, status FROM "{schema}".youtube_jobs')).all()
    # Parts go; a long video still being made is marked failed for staff (its hold stays: only
    # the wallet module changes wallets).
    assert [tuple(r) for r in rows] == [("parent", "failed")]


# ---- pure helpers (openmontage_worker/long_video.py) ------------------------------------------

from openmontage_worker import long_video as lv  # noqa: E402


def _scene(seconds: float, narration: str = "x") -> dict:
    return {"duration_seconds": seconds, "narration": narration}


def test_is_long_only_for_new_videos_over_a_minute():
    """D-108: over 60 s is made in parts; edits and parts never are."""
    assert lv.is_long({"target_duration_seconds": 61})
    assert not lv.is_long({"target_duration_seconds": 60})
    assert not lv.is_long({"target_duration_seconds": 300, "edited_from_id": "e"})
    assert not lv.is_long({"target_duration_seconds": 300, "parent_id": "p"})


def test_plan_length_must_be_within_20_percent():
    assert lv.check_plan_length([_scene(50), _scene(50)], 120) == 100
    with pytest.raises(lv.LongVideoError):
        lv.check_plan_length([_scene(60)], 120)


def test_plan_words_must_fill_the_length():
    """The voice speaks about 2.7 words a second; a 300 s plan needs at least 85% of 810."""
    words = " ".join(["w"] * 700)
    assert lv.check_plan_words([_scene(150, words), _scene(150, "a b")], 300) == 702
    with pytest.raises(lv.LongVideoError, match="611 words"):
        lv.check_plan_words([_scene(300, " ".join(["w"] * 611))], 300)


def _words_plan(words: int) -> dict:
    per = words // 10
    return {
        "narration": "story",
        "scenes": [_scene(30, " ".join(["w"] * per)) for _ in range(10)],
    }


def _planning_settings():
    from types import SimpleNamespace

    return SimpleNamespace(
        worker_mode="openmontage",
        claude_cli="claude",
        claude_model="m",
        claude_cli_timeout_seconds=1.0,
        claude_atelier_timeout_seconds=1.0,
    )


def test_a_plan_with_too_few_words_is_asked_again_once(monkeypatch):
    """The first plan is 611 words for 5 minutes; Claude is told the count and asked again."""
    calls: list[dict] = []
    plans = [_words_plan(610), _words_plan(820)]

    def fake_plan(**kwargs):
        calls.append(kwargs)
        return plans[len(calls) - 1], 0.0

    monkeypatch.setattr(lv, "plan_scenes_sync", fake_plan)
    monkeypatch.setattr(lv, "style_sheet_sync", lambda **k: "")
    job = {"prompt": "p", "language": "English", "target_duration_seconds": 300}
    planned = lv.plan_long_video(job, _planning_settings())
    assert len(calls) == 2
    assert "810 words" in calls[0]["extra_instruction"]
    assert "610 words" in calls[1]["extra_instruction"]
    assert sum(len(p["narration"].split()) for p in planned["parts"]) == 820


def test_a_plan_still_too_short_after_asking_again_fails(monkeypatch):
    monkeypatch.setattr(lv, "plan_scenes_sync", lambda **k: (_words_plan(600), 0.0))
    monkeypatch.setattr(lv, "style_sheet_sync", lambda **k: "")
    job = {"prompt": "p", "language": "English", "target_duration_seconds": 300}
    with pytest.raises(lv.LongVideoError, match="600 words"):
        lv.plan_long_video(job, _planning_settings())


def test_planner_message_gets_the_extra_instruction(monkeypatch):
    sent: list[str] = []

    def fake_call(**kwargs):
        sent.append(kwargs["user_message"])
        raise om_atelier.WorkerAtelierError("stop")

    monkeypatch.setattr(om_atelier, "call_claude_sync", fake_call)
    for extra in ("", "WRITE-810"):
        with pytest.raises(om_atelier.WorkerAtelierError):
            om_atelier.plan_scenes_sync(
                prompt="p",
                language="English",
                pipeline="animated-explainer",
                tier="standard",
                target_duration_seconds=300,
                claude_cli="c",
                model="m",
                extra_instruction=extra,
            )
    assert "WRITE-810" not in sent[0] and "WRITE-810" in sent[1]


def test_parts_are_cut_between_scenes_greedily():
    parts = lv.split_into_parts([_scene(12), _scene(20), _scene(10), _scene(25), _scene(15)], 30)
    assert [[s["duration_seconds"] for s in p] for p in parts] == [[12, 20], [10, 25], [15]]


def test_short_tail_joins_previous_part():
    parts = lv.split_into_parts([_scene(20), _scene(12), _scene(30), _scene(6)], 30)
    assert [[s["duration_seconds"] for s in p] for p in parts] == [[20, 12], [30, 6]]


def test_part_narration_joins_scenes_and_refuses_over_800_characters():
    assert lv.part_narration([_scene(1, " a "), _scene(1, "b")]) == "a b"
    with pytest.raises(lv.LongVideoError, match="801"):
        lv.part_narration([_scene(1, "a" * 801)])
    assert lv.part_narration([_scene(1, "न" * 800)])  # characters, not bytes


def test_fit_scenes_to_voice_shrinks_and_stretches():
    out = lv.fit_scenes_to_voice([_scene(10), _scene(20)], 15.0)
    assert [s["duration_seconds"] for s in out] == [5.0, 10.0]
    out = lv.fit_scenes_to_voice([_scene(10), _scene(20)], 45.5)
    assert round(sum(s["duration_seconds"] for s in out), 2) == 45.5


def test_continuity_note_names_the_part_outline_characters_and_neighbours():
    note = lv.continuity_note(
        outline="OUTLINE",
        character_sheet="SHEET",
        part_no=2,
        part_count=4,
        before={"narration": "the scene before"},
        after=None,
    )
    for word in ("part 2 of 4", "OUTLINE", "SHEET", "the scene before", "characters and places"):
        assert word in note


def test_style_sheet_fixes_places_background_people_and_sizes():
    """The 5-minute test changed its station, crowd and Bholu's size in every part; the sheet
    now fixes all of them, not only the characters."""
    prompt = lv.STYLE_SHEET_PROMPT.lower()
    for word in ("place", "background people", "screen height", "hex", "vehicle", "dark"):
        assert word in prompt


def _clip(path: Path, colour: str, size: str = "640x360") -> Path:
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c={colour}:s={size}:d=1:r=30",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            "-shortest",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
    )
    return path


def test_joined_parts_get_a_short_pause_between_them(tmp_path):
    """The voice ran straight across joins; each join now has a JOIN_PAUSE_SECONDS breath."""
    parts = [_clip(tmp_path / "p1.mp4", "red"), _clip(tmp_path / "p2.mp4", "blue", "1280x720")]
    out = tmp_path / "final.mp4"
    subprocess.run(lv.concat_command(parts, tmp_path / "list.txt", out), check=True)
    probe = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,width",
            "-of",
            "json",
            str(out),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    import json as _json

    info = _json.loads(probe.stdout)
    assert abs(float(info["format"]["duration"]) - (2 + lv.JOIN_PAUSE_SECONDS)) < 0.15
    assert {s["codec_type"] for s in info["streams"]} == {"video", "audio"}
    assert [s.get("width") for s in info["streams"] if s["codec_type"] == "video"] == [1920]
    silence = subprocess.run(
        ["ffmpeg", "-i", str(out), "-af", "silencedetect=n=-40dB:d=0.25", "-f", "null", "-"],
        capture_output=True,
        text=True,
    ).stderr
    import re as _re

    gaps = [
        (float(a), float(b))
        for a, b in _re.findall(r"silence_end: ([\d.]+) \| silence_duration: ([\d.]+)", silence)
    ]
    assert any(abs(end - dur - 1.0) < 0.1 and dur >= 0.35 for end, dur in gaps)


def test_concat_command_re_encodes_to_one_format(tmp_path):
    argv = lv.concat_command(
        [tmp_path / "p1.mp4", tmp_path / "p2.mp4"], tmp_path / "list.txt", tmp_path / "final.mp4"
    )
    assert argv[0] == "ffmpeg" and argv[-1] == str(tmp_path / "final.mp4")
    for flag in ("-filter_complex", "libx264", "aac"):
        assert flag in argv
    assert "concat=n=2" in argv[argv.index("-filter_complex") + 1]
    assert "p1.mp4" in (tmp_path / "list.txt").read_text()


# ---- the worker flow (mock mode: no Claude, no voice) -----------------------------------------

from openmontage_worker import runner as om_runner  # noqa: E402


def _long_setup(database_url, tmp_path, seconds: int = 120):
    engine = create_engine(database_url)
    _seed_user(engine, "u1", 500)
    _seed_user(engine, "u2", 500)
    settings = Settings(database_url=database_url, data_dir=tmp_path, youtube_worker_mode="mock")
    service = YouTubeService(settings, engine, MockProvider(settings))
    other = service.enqueue("u2", CreateYouTubeJobIn(prompt="Explain DNS routing"))
    job = service.enqueue(
        "u1", CreateYouTubeJobIn(prompt="Explain black holes", target_duration_seconds=seconds)
    )
    w_settings = WorkerSettings(database_url=database_url, data_dir=tmp_path, worker_mode="mock")
    return engine, service, job, other, w_settings


def _rows(engine, sql: str, **params):
    with engine.connect() as conn:
        return [dict(r) for r in conn.execute(text(sql), params).mappings().all()]


def _drain(*workers, limit: int = 40) -> None:
    for _ in range(limit):
        if not any([w.run_once() for w in workers]):
            return


def _seconds_of(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
        check=True,
    )
    return float(out.stdout.strip())


def test_long_video_is_made_in_parts_joined_and_charged_once(database_url, tmp_path):
    """D-108: a 2-minute video is planned, made as parts by two workers, joined into one
    video, and its credits are captured once; parts hold and move no credits."""
    engine, service, job, other, w_settings = _long_setup(database_url, tmp_path)
    assert ledger.get_wallet(engine, "u1").reserved_credits == 100

    _drain(StandaloneWorker(w_settings), StandaloneWorker(w_settings))

    parent = service.store.get(job["id"])
    assert parent is not None and parent["status"] == "completed"
    assert parent["credits_captured"] is True and parent["part_count"] == 4
    final = tmp_path / "youtube" / job["id"] / "final.mp4"
    # Mock mode makes every clip 8 s long, so the four parts join into about 32 s plus 3 pauses.
    assert final.is_file() and abs(_seconds_of(final) - (4 * 8 + 3 * lv.JOIN_PAUSE_SECONDS)) < 1
    assert not (tmp_path / "youtube" / job["id"] / "parts").exists()
    parts = _rows(engine, "SELECT * FROM youtube_jobs WHERE parent_id = :p", p=job["id"])
    assert len(parts) == 4
    assert {p["status"] for p in parts} == {"completed"}
    assert {p["credits_held"] for p in parts} == {0}
    assert all(p["mode"] == parent["mode"] for p in parts)
    part_ids = [f"{p['id']}#1" for p in parts]
    assert (
        _rows(engine, "SELECT * FROM ledger_entries WHERE ref_id = ANY(:ids)", ids=part_ids) == []
    )
    wallet = ledger.get_wallet(engine, "u1")
    assert (wallet.balance_credits, wallet.reserved_credits) == (400, 0)
    assert _ledger_ok(engine, "u1") and _ledger_ok(engine, "u2")
    assert service.store.get(other["id"])["status"] == "completed"


def test_a_part_failing_twice_fails_the_video_and_returns_its_credits_once(
    database_url, tmp_path, monkeypatch
):
    """D-108: a failed part is tried once more; a second failure fails the whole video, returns
    its credits once and cancels the parts not started yet."""
    engine, service, job, _other, w_settings = _long_setup(database_url, tmp_path, seconds=180)
    real = om_runner.render_youtube_job

    def flaky(job_row, *args, **kwargs):
        if job_row.get("part_index") == 2:
            raise RuntimeError("render broke")
        return real(job_row, *args, **kwargs)

    monkeypatch.setattr("openmontage_worker.worker.render_youtube_job", flaky)
    _drain(StandaloneWorker(w_settings))

    parent = service.store.get(job["id"])
    assert parent is not None and parent["status"] == "failed"
    part2 = _rows(
        engine, "SELECT * FROM youtube_jobs WHERE parent_id = :p AND part_index = 2", p=job["id"]
    )[0]
    assert part2["status"] == "failed" and part2["render_attempts"] == 2
    statuses = {
        r["status"]
        for r in _rows(engine, "SELECT status FROM youtube_jobs WHERE parent_id = :p", p=job["id"])
    }
    assert "queued" not in statuses
    wallet = ledger.get_wallet(engine, "u1")
    assert (wallet.balance_credits, wallet.reserved_credits) == (500, 0)
    assert _ledger_ok(engine, "u1")


def test_the_join_happens_once_when_checked_twice(database_url, tmp_path):
    """D-108 race/repeat: two workers seeing all parts done join the video once, charge once."""
    engine, service, job, _other, w_settings = _long_setup(database_url, tmp_path)
    a, b = StandaloneWorker(w_settings), StandaloneWorker(w_settings)
    # Make every part, but stop each worker from joining on its own.
    a.check_parent = b.check_parent = lambda _pid: False  # type: ignore[method-assign]
    _drain(a, b)
    assert service.store.get(job["id"])["status"] == "parts"
    del a.check_parent, b.check_parent

    assert [a.check_parent(job["id"]), b.check_parent(job["id"])] == [True, False]
    assert service.store.get(job["id"])["status"] == "completed"
    wallet = ledger.get_wallet(engine, "u1")
    assert (wallet.balance_credits, wallet.reserved_credits) == (400, 0)
    assert _ledger_ok(engine, "u1")


# ---- a part made for real (Claude, voice and render replaced) ----------------------------------

from openmontage_worker import atelier as om_atelier  # noqa: E402


def _part_job(mode: str) -> dict:
    scenes = [
        {"duration_seconds": 20.0, "narration": "One."},
        {"duration_seconds": 20.0, "narration": "Two."},
    ]
    plan = (
        {"author_mode": "agent", "title": "T", "narration": "One. Two."}
        if mode != "standard"
        else {"language": "English", "scenes": scenes, "narration": "One. Two."}
    )
    return {
        "id": "part1",
        "parent_id": "parent",
        "part_index": 2,
        "mode": mode,
        "tier": "standard",
        "pipeline": "animated-explainer",
        "language": "English",
        "prompt": "A turtle story",
        "target_duration_seconds": 40,
        "plan_json": plan,
        "part_plan": {"note": "NOTE-XYZ", "scenes": scenes},
    }


def test_a_standard_part_fits_its_scenes_to_its_voice_and_gets_the_note(tmp_path, monkeypatch):
    """D-108: a part's scenes last exactly as long as its own voice (shorter too), and Claude
    gets the continuity note with the scenes."""
    seen: dict = {}
    monkeypatch.setattr(om_runner, "prepare_voiceover_sync", lambda **k: (tmp_path / "v.wav", 0.0))
    monkeypatch.setattr(om_runner, "media_duration_seconds", lambda _p: 30.0)

    def fake_page(**kwargs):
        seen.update(kwargs)
        raise RuntimeError("stop here")

    monkeypatch.setattr(om_runner, "build_atelier_workspace_sync", fake_page)
    settings = WorkerSettings(worker_mode="openmontage", data_dir=tmp_path)
    with pytest.raises(RuntimeError, match="stop here"):
        om_runner.render_youtube_job(_part_job("standard"), tmp_path / "w", settings)
    assert [s["duration_seconds"] for s in seen["scenes"]] == [15.0, 15.0]
    assert seen["extra_context"] == "NOTE-XYZ"


def test_an_agent_part_speaks_its_own_words_and_gets_the_note(tmp_path, monkeypatch):
    """D-108: a Studio part skips writing a narration, records its part's words, and the agent
    is told the continuity note."""
    seen: dict = {}
    monkeypatch.setattr(
        om_runner,
        "prepare_voiceover_sync",
        lambda **k: seen.update(voice=k["narration"]) or (tmp_path / "v.wav", 0.0),
    )
    monkeypatch.setattr(om_runner, "media_duration_seconds", lambda _p: 30.0)
    monkeypatch.setattr(
        om_runner, "write_narration_sync", lambda **k: pytest.fail("must not write")
    )

    def fake_agent(**kwargs):
        seen.update(kwargs)
        raise RuntimeError("stop here")

    monkeypatch.setattr(om_runner, "make_video_with_agent", fake_agent)
    settings = WorkerSettings(worker_mode="openmontage", data_dir=tmp_path)
    with pytest.raises(RuntimeError, match="stop here"):
        om_runner.render_youtube_job(_part_job("studio"), tmp_path / "w", settings)
    assert seen["voice"] == "One. Two."
    assert "NOTE-XYZ" in seen["job"]["prompt"] and "A turtle story" in seen["job"]["prompt"]


def test_atelier_message_gets_the_note_and_is_unchanged_without_it(tmp_path, monkeypatch):
    """D-108: `extra_context` reaches Claude; without it the message is as before."""
    messages: list = []

    def fake_call(**kwargs):
        messages.append(kwargs["messages"][0]["content"])
        raise om_atelier.WorkerAtelierError("stop")

    monkeypatch.setattr(om_atelier, "call_claude_sync", fake_call)
    args = dict(
        job={"prompt": "p", "language": "English", "pipeline": "animated-explainer"},
        plan={},
        scenes=[{"duration_seconds": 5.0}],
        audio_path=tmp_path / "v.wav",
        audio_duration=5.0,
        work_dir=tmp_path,
        claude_cli="claude",
        model="m",
        max_attempts=1,
    )
    for extra in (None, "", "NOTE-XYZ"):
        kwargs = dict(args) if extra is None else {**args, "extra_context": extra}
        with pytest.raises(om_atelier.WorkerAtelierError):
            om_atelier.build_atelier_workspace_sync(**kwargs)
    assert messages[0] == messages[1] and "NOTE-XYZ" not in messages[0]
    assert "NOTE-XYZ" in messages[2]


# ---- backend: limits, hiding parts, progress, lease recovery ------------------------------------

from datetime import timedelta  # noqa: E402

from pydantic import ValidationError  # noqa: E402

from app.core.errors import ApiError  # noqa: E402
from app.youtube.schemas import CreateYouTubeScheduleIn  # noqa: E402


def test_videos_have_no_maximum_length_but_schedules_stay_at_three():
    """D-108 (user, 2026-12-29): no product maximum for now; the credit balance limits it.
    Only the database's whole-number size is a bound. Schedules keep 180 s."""
    assert CreateYouTubeJobIn(prompt="Explain black holes", target_duration_seconds=3600)
    with pytest.raises(ValidationError):
        CreateYouTubeJobIn(prompt="Explain black holes", target_duration_seconds=14)
    with pytest.raises(ValidationError):
        CreateYouTubeJobIn(prompt="Explain black holes", target_duration_seconds=2**31)
    with pytest.raises(ValidationError):
        CreateYouTubeScheduleIn(
            prompt="Explain black holes",
            target_duration_seconds=300,
            run_at=datetime.now(timezone.utc) + timedelta(days=1),
        )


def test_config_has_no_maximum_length(tmp_path):
    settings = Settings(database_url="postgresql+psycopg://x@127.0.0.1/x", data_dir=tmp_path)
    cfg = YouTubeService(settings, None, MockProvider(settings)).config()  # type: ignore[arg-type]
    assert cfg.min_duration_seconds == 15 and cfg.max_duration_seconds is None


def test_long_premium_and_long_on_the_in_process_worker_are_refused(database_url, tmp_path):
    """D-108: long videos are Standard tier only, and need the separate worker."""
    engine = create_engine(database_url)
    _seed_user(engine, "u1", 2000)
    mock = YouTubeService(
        Settings(database_url=database_url, data_dir=tmp_path, youtube_worker_mode="mock"),
        engine,
        MockProvider(Settings(database_url=database_url, data_dir=tmp_path)),
    )
    with pytest.raises(ApiError) as exc:
        mock.enqueue(
            "u1",
            CreateYouTubeJobIn(
                prompt="Explain black holes", tier="premium", target_duration_seconds=120
            ),
        )
    assert exc.value.status_code == 422
    live = Settings(
        database_url=database_url,
        data_dir=tmp_path,
        youtube_worker_mode="openmontage",
        youtube_in_process_worker=True,
    )
    service = YouTubeService(live, engine, MockProvider(live))
    with pytest.raises(ApiError) as exc:
        service.enqueue(
            "u1", CreateYouTubeJobIn(prompt="Explain black holes", target_duration_seconds=120)
        )
    assert exc.value.status_code in (422, 503)
    assert ledger.get_wallet(engine, "u1").reserved_credits == 0


def test_parts_are_hidden_and_the_video_shows_part_progress(database_url, tmp_path):
    """D-108: a part is never listed or returned; the long video reads as rendering with
    'parts done' progress."""
    engine, service, job, _other, w_settings = _long_setup(database_url, tmp_path)
    worker = StandaloneWorker(w_settings)
    worker.run_once()  # the short video
    worker.check_parent = lambda _pid: False  # type: ignore[method-assign]
    worker.run_once()  # plans the long video
    worker.run_once()  # makes part 1
    parts = _rows(engine, "SELECT id FROM youtube_jobs WHERE parent_id = :p", p=job["id"])
    assert len(parts) == 4
    assert service.store.get_owned(parts[0]["id"], "u1") is None
    listed = [j["id"] for j in service.store.list_for_user("u1")]
    assert listed == [job["id"]]
    out = service.to_out(service.store.get(job["id"]))
    assert out.status == "rendering"
    assert (
        out.progress_latest is not None
        and out.progress_latest.text == "Making the parts: 1 of 4 done"
    )
    assert out.editable is False


def test_recovery_never_touches_the_wallet_for_parts_and_never_replans(database_url, tmp_path):
    """D-108: an expired part is requeued then failed with no ledger step (it holds nothing);
    an expired join goes back to waiting on parts, never back to the queue."""
    engine, service, job, _other, w_settings = _long_setup(database_url, tmp_path)
    worker = StandaloneWorker(w_settings)
    worker.run_once()
    worker.run_once()  # plans the long video
    part = _rows(
        engine, "SELECT id FROM youtube_jobs WHERE parent_id = :p ORDER BY part_index", p=job["id"]
    )[0]
    past = datetime.now(timezone.utc) - timedelta(seconds=60)
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE youtube_jobs SET status='rendering', worker_id='dead', "
                "lease_expires_at=:past, attempts=4 WHERE id=:id"
            ),
            {"past": past, "id": part["id"]},
        )
        conn.execute(
            text(
                "UPDATE youtube_jobs SET status='assembling', worker_id='dead', "
                "lease_expires_at=:past WHERE id=:id"
            ),
            {"past": past, "id": job["id"]},
        )
    assert service.recover_expired_leases() == 2
    assert service.store.get(part["id"])["status"] == "failed"
    assert service.store.get(job["id"])["status"] == "parts"
    assert ledger.get_wallet(engine, "u1").reserved_credits == 100
    assert _ledger_ok(engine, "u1")
    worker.sweep_parents()  # the failed part fails the video and returns its credits once
    assert service.store.get(job["id"])["status"] == "failed"
    assert ledger.get_wallet(engine, "u1").reserved_credits == 0
    assert _ledger_ok(engine, "u1")


def test_a_join_that_keeps_timing_out_fails_and_returns_credits(database_url, tmp_path):
    """D-108: a join whose worker dies a third time fails the video and returns its credits."""
    engine, service, job, _other, _w = _long_setup(database_url, tmp_path)
    past = datetime.now(timezone.utc) - timedelta(seconds=60)
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE youtube_jobs SET status='assembling', worker_id='dead', part_count=4, "
                "lease_expires_at=:past, render_attempts=2 WHERE id=:id"
            ),
            {"past": past, "id": job["id"]},
        )
    service.recover_expired_leases()
    assert service.store.get(job["id"])["status"] == "failed"
    assert ledger.get_wallet(engine, "u1").reserved_credits == 0
    assert _ledger_ok(engine, "u1")


# ---- review fixes: lost leases, failed parents, progress ----------------------------------------


def test_a_part_whose_lease_was_taken_over_leaves_the_folder_alone(
    database_url, tmp_path, monkeypatch
):
    """D-108: a worker that lost a part to another worker must not delete that worker's files."""
    engine, service, job, _other, w_settings = _long_setup(database_url, tmp_path)
    worker = StandaloneWorker(w_settings)
    worker.check_parent = lambda _pid: False  # type: ignore[method-assign]
    worker.run_once()
    worker.run_once()  # plans
    real = om_runner.render_youtube_job

    def taken_over(job_row, work_dir, *args, **kwargs):
        out = real(job_row, work_dir, *args, **kwargs)
        (work_dir / "other-worker.txt").write_text("busy")
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE youtube_jobs SET worker_id = 'other' WHERE id = :id"),
                {"id": job_row["id"]},
            )
        return out

    monkeypatch.setattr("openmontage_worker.worker.render_youtube_job", taken_over)
    worker.run_once()  # part 1, taken over mid-way
    part1 = _rows(
        engine,
        "SELECT id, status FROM youtube_jobs WHERE parent_id = :p AND part_index = 1",
        p=job["id"],
    )[0]
    assert part1["status"] == "rendering"
    assert (tmp_path / "youtube" / part1["id"] / "other-worker.txt").is_file()


def test_a_join_whose_lease_was_taken_over_keeps_the_parts(database_url, tmp_path, monkeypatch):
    """D-108: a worker that lost the join must not delete the parts another worker is joining."""
    engine, service, job, _other, w_settings = _long_setup(database_url, tmp_path)
    worker = StandaloneWorker(w_settings)
    worker.check_parent = lambda _pid: False  # type: ignore[method-assign]
    _drain(worker)
    del worker.check_parent
    real = lv.concat_command

    def taken_over(*args, **kwargs):
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE youtube_jobs SET worker_id = 'other' WHERE id = :id"),
                {"id": job["id"]},
            )
        return real(*args, **kwargs)

    monkeypatch.setattr("openmontage_worker.worker.concat_command", taken_over)
    assert worker.check_parent(job["id"]) is False
    assert len(list((tmp_path / "youtube" / job["id"] / "parts").glob("p*.mp4"))) == 4
    assert service.store.get(job["id"])["status"] == "assembling"


def test_parts_of_a_failed_video_are_not_made(database_url, tmp_path, monkeypatch):
    """D-108: once the long video failed, a part still in the queue is dropped, not rendered."""
    engine, service, job, _other, w_settings = _long_setup(database_url, tmp_path)
    worker = StandaloneWorker(w_settings)
    worker.run_once()
    worker.run_once()  # plans
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE youtube_jobs SET status = 'failed' WHERE id = :id"), {"id": job["id"]}
        )
    calls: list = []
    monkeypatch.setattr(
        "openmontage_worker.worker.render_youtube_job", lambda *a, **k: calls.append(a) or None
    )
    worker.run_once()
    assert calls == []
    statuses = [
        r["status"]
        for r in _rows(engine, "SELECT status FROM youtube_jobs WHERE parent_id = :p", p=job["id"])
    ]
    assert "cancelled" in statuses


def test_the_join_keeps_the_planning_steps(database_url, tmp_path):
    """D-108: the customer's card keeps its start time and earlier steps through the join."""
    engine, service, job, _other, w_settings = _long_setup(database_url, tmp_path)
    _drain(StandaloneWorker(w_settings))
    texts = [s["text"] for s in service.store.get(job["id"])["progress"]]
    assert "Writing the story" in texts and "Joining the parts" in texts


# ---- the kit and the boundary moments (D-108, user 2026-12-29: Claude draws once) ----------

from openmontage_worker import kit as om_kit  # noqa: E402

_KIT = (
    '<svg xmlns="http://www.w3.org/2000/svg"><defs>\n'
    "<!-- Bholu waving his right arm -->\n"
    '<symbol id="kit-bholu-waving" viewBox="0 0 200 300"><circle cx="100" cy="150" r="90"/>'
    "</symbol>\n"
    "<!-- The green day train -->\n"
    '<symbol id="kit-train-day" viewBox="0 0 1600 300"><rect width="1600" height="300"/>'
    "</symbol>\n</defs></svg>"
)


def test_kit_lists_each_drawing_with_its_description_and_shape():
    assert om_kit.kit_symbols(_KIT) == [
        ("kit-bholu-waving", "Bholu waving his right arm", "0 0 200 300"),
        ("kit-train-day", "The green day train", "0 0 1600 300"),
    ]
    brief = om_kit.kit_brief(_KIT)
    for word in ("kit-train-day", "Bholu waving", "200x300", '<use href="#kit-bholu-waving"'):
        assert word in brief


def test_a_kit_with_scripts_links_or_no_drawings_is_refused():
    assert om_kit.kit_problems(_KIT) == []
    assert om_kit.kit_problems("<svg></svg>")
    for bad in ("<script>x</script>", 'onload="x"', 'href="https://e.com/a.svg"', "<image "):
        assert om_kit.kit_problems(_KIT.replace("<circle", bad + "<circle"))


def test_the_kit_is_put_inside_the_page_once_right_after_body():
    page = "<html><head></head><body class='x'><main>scene</main></body></html>"
    out = om_kit.inject_kit(page, _KIT)
    assert out.count('id="kit-bholu-waving"') == 1
    assert out.index("kit-bholu-waving") > out.index("<body") and out.index(
        "kit-bholu-waving"
    ) < out.index("<main>")
    assert "display:none" not in out  # gradients inside display:none drawings break
    assert om_kit.inject_kit(page, "") == page


def test_moments_are_read_for_each_boundary():
    sheet = "CHARACTERS: x\nMOMENTS:\nMOMENT 1: Bholu by the tea stall, morning.\nMOMENT 2: storm"
    assert lv.boundary_moments(sheet, 3) == ["Bholu by the tea stall, morning.", "storm"]
    assert lv.boundary_moments("no moments here", 3) == ["", ""]


def test_a_part_is_told_where_it_starts_and_ends():
    note = lv.continuity_note(
        outline="O",
        character_sheet="S",
        part_no=2,
        part_count=3,
        before={"narration": "b"},
        after={"narration": "a"},
        start_moment="START-M",
        end_moment="END-M",
    )
    assert "START-M" in note and "END-M" in note


def test_the_plan_draws_a_kit_and_gives_every_part_its_moments(monkeypatch):
    plans = [_words_plan(820)]
    monkeypatch.setattr(lv, "plan_scenes_sync", lambda **k: (plans[0], 0.0))
    monkeypatch.setattr(
        lv,
        "style_sheet_sync",
        lambda **k: (
            "CHARACTERS: c\n" + "".join(f"MOMENT {n}: M{n}\n" for n in range(1, k["part_count"]))
        ),
    )
    monkeypatch.setattr(lv, "kit_sync", lambda **k: _KIT)
    job = {"prompt": "p", "language": "English", "target_duration_seconds": 300}
    planned = lv.plan_long_video(job, _planning_settings())
    parts = planned["parts"]
    assert all(p["kit"] == _KIT for p in parts)
    assert "M1" in parts[0]["note"] and "M1" in parts[1]["note"]
    assert planned["plan"]["kit_svg"] == _KIT


def test_a_kit_that_fails_leaves_the_video_without_a_kit(monkeypatch):
    monkeypatch.setattr(lv, "plan_scenes_sync", lambda **k: (_words_plan(820), 0.0))
    monkeypatch.setattr(lv, "style_sheet_sync", lambda **k: "CHARACTERS: c")

    def broken(**k):
        raise lv.LongVideoError("kit")

    for kit in (broken, lambda **k: "<svg><script>x</script></svg>"):
        monkeypatch.setattr(lv, "kit_sync", kit)
        planned = lv.plan_long_video(
            {"prompt": "p", "language": "English", "target_duration_seconds": 300},
            _planning_settings(),
        )
        assert all(p["kit"] == "" for p in planned["parts"])


def test_atelier_is_told_about_the_kit_and_the_saved_page_has_it(tmp_path, monkeypatch):
    messages: list = []
    page = "<html><body><main>scene</main></body></html>"

    def fake_call(**kwargs):
        messages.append(kwargs["messages"][0]["content"])
        return page, 0.0

    monkeypatch.setattr(om_atelier, "call_claude_sync", fake_call)
    monkeypatch.setattr(om_atelier, "character_page_problems", lambda *a, **k: [])
    (tmp_path / "v.wav").write_bytes(b"x")
    result = om_atelier.build_atelier_workspace_sync(
        job={"id": "j", "prompt": "p", "language": "English", "pipeline": "animated-explainer"},
        plan={},
        scenes=[{"duration_seconds": 5.0}],
        audio_path=tmp_path / "v.wav",
        audio_duration=5.0,
        work_dir=tmp_path,
        claude_cli="claude",
        model="m",
        kit_svg=_KIT,
    )
    assert "kit-bholu-waving" in messages[0]
    saved = (result.workspace_dir / "index.html").read_text()
    assert 'id="kit-bholu-waving"' in saved
    assert "kit-bholu-waving" not in result.index_html  # Claude's own page, for repairs


# ---- one world, fixed layers, all three modes (D-108, user 2026-12-29) ----------------------

_WORLD_KIT = (
    '<svg xmlns="http://www.w3.org/2000/svg"><defs>\n'
    "<!-- World station, back. Views: gate at x 0, platform at x 1920. Ground y 860. -->\n"
    '<symbol id="kit-world-station-back" viewBox="0 0 3840 1080"><rect width="3840" '
    'height="300" y="780"/></symbol>\n'
    "<!-- World station, front: pillars only -->\n"
    '<symbol id="kit-world-station-front" viewBox="0 0 3840 1080"><rect width="40" '
    'height="700"/></symbol>\n'
    "<!-- The green train -->\n"
    '<symbol id="kit-vehicle-green-train" viewBox="0 0 1400 330"><rect width="1400" '
    'height="330"/></symbol>\n'
    "<!-- A white cloud -->\n"
    '<symbol id="kit-sky-cloud" viewBox="0 0 300 120"><ellipse cx="150" cy="60" rx="150" '
    'ry="60"/></symbol>\n'
    "<!-- Bholu waving -->\n"
    '<symbol id="kit-bholu-waving" viewBox="0 0 240 210"><circle cx="120" cy="105" r="90"/>'
    "</symbol>\n</defs></svg>"
)


def test_each_kit_drawing_belongs_to_one_layer():
    kinds = {i: om_kit.kit_layer(i) for i, _d, _b in om_kit.kit_symbols(_WORLD_KIT)}
    assert kinds == {
        "kit-world-station-back": "world",
        "kit-world-station-front": "front",
        "kit-vehicle-green-train": "vehicles",
        "kit-sky-cloud": "sky",
        "kit-bholu-waving": "people",
    }


def test_the_kit_prompt_asks_for_one_world_drawn_once_in_back_and_front_pieces():
    prompt = lv.KIT_PROMPT
    for word in ("kit-world-", "-back", "-front", "kit-vehicle-", "kit-sky-", "Ground y"):
        assert word in prompt


def test_the_brief_gives_the_scene_layers_in_their_fixed_order_and_the_world_views():
    brief = om_kit.kit_brief(_WORLD_KIT)
    order = [brief.index(f'class="layer-{name}"') for name in om_kit.LAYERS]
    assert order == sorted(order)
    assert "gate at x 0, platform at x 1920" in brief and "Ground y 860" in brief


_SCENE = (
    '<html><body><section id="scene-1" class="clip"><svg viewBox="0 0 1920 1080">'
    '<g class="layer-people" id="p"><use href="#kit-bholu-waving"/></g>'
    '<g class="layer-front"><use href="#kit-world-station-front"/></g>'
    '<rect id="keep" width="1" height="1"/>'
    '<g class="layer-vehicles"><use href="#kit-vehicle-green-train"/></g>'
    '<g class="layer-world"><use href="#kit-world-station-back"/></g>'
    '<g class="layer-sky"><use href="#kit-sky-cloud"/></g>'
    "</svg></section></body></html>"
)


def test_layer_groups_are_put_in_the_fixed_order_and_nothing_else_moves():
    out, notes = om_kit.stage_page(_SCENE, _WORLD_KIT)
    names = ["sky", "world", "vehicles", "front", "people"]
    spots = [out.index(f'class="layer-{n}"') for n in names]
    assert spots == sorted(spots)
    assert out.count('<g class="layer-') == 5 and out.count('id="keep"') == 1
    assert 'id="kit-world-station-back"' in out  # the drawings are in the page
    assert notes == []
    # the rect that is not a layer keeps its slot: after the second group, before the third
    assert (
        out.index('class="layer-world"')
        < out.index('id="keep"')
        < out.index('class="layer-vehicles"')
    )


def test_a_kit_drawing_in_the_wrong_layer_is_reported_not_moved():
    page = _SCENE.replace(
        '<g class="layer-people" id="p"><use href="#kit-bholu-waving"/>',
        '<g class="layer-people" id="p"><use href="#kit-vehicle-green-train"/>',
    )
    out, notes = om_kit.stage_page(page, _WORLD_KIT)
    assert any("kit-vehicle-green-train" in n and "people" in n for n in notes)
    assert out.count("#kit-vehicle-green-train") == 2


def test_a_scene_without_layer_groups_is_reported():
    page = (
        '<html><body><section id="scene-1"><svg><use href="#kit-bholu-waving"/></svg>'
        "</section></body></html>"
    )
    _out, notes = om_kit.stage_page(page, _WORLD_KIT)
    assert any("scene-1" in n for n in notes)


def test_studio_gets_the_kit_as_a_stage_component_with_the_layers_in_order():
    files = om_kit.studio_kit_files(_WORLD_KIT)
    tsx = files["FrameforgeKit.tsx"]
    assert "kit-bholu-waving" in tsx and "export const Stage" in tsx
    order = [tsx.index(f'data-layer="{name}"') for name in om_kit.LAYERS]
    assert order == sorted(order)
    assert '"kit-vehicle-green-train": "0 0 1400 330"' in tsx


def test_the_3d_world_must_define_the_world_and_its_colours_and_nothing_of_the_shader():
    good = (
        "// map\nvec2 sdWorld(vec3 p){return vec2(length(p)-1.0,1.0);}\n"
        "vec3 worldMaterial(float id){return vec3(1.0);}"
    )
    assert om_kit.world_problems(good) == []
    assert om_kit.world_problems("")
    assert om_kit.world_problems("vec3 worldMaterial(float id){return vec3(1.0);}")
    for bad in ("#version 300 es\n", "uniform float t;\n", "void main(){}\n", "#include x\n"):
        assert om_kit.world_problems(bad + good)


def test_a_cinematic_long_video_gets_a_3d_world_instead_of_drawings(monkeypatch):
    world = (
        "vec2 sdWorld(vec3 p){return vec2(0.0);}\nvec3 worldMaterial(float i){return vec3(1.0);}"
    )
    monkeypatch.setattr(lv, "plan_scenes_sync", lambda **k: (_words_plan(820), 0.0))
    monkeypatch.setattr(lv, "style_sheet_sync", lambda **k: "CHARACTERS: c")
    monkeypatch.setattr(lv, "kit_sync", lambda **k: pytest.fail("no SVG kit for Cinematic"))
    monkeypatch.setattr(lv, "world_sync", lambda **k: world)
    job = {
        "prompt": "p",
        "language": "English",
        "target_duration_seconds": 300,
        "mode": "cinematic",
    }
    planned = lv.plan_long_video(job, _planning_settings())
    assert all(p["kit"] == world for p in planned["parts"])


def test_parts_never_fade_to_a_colour_and_nobody_floats():
    note = lv.continuity_note(
        outline="O", character_sheet="S", part_no=2, part_count=3, before=None, after=None
    ).lower()
    assert "plain colour" in note and "float" in note


def test_the_agent_gets_the_kit_files_and_is_told_to_use_them():
    from openmontage_worker import agent_render

    studio = agent_render.kit_section(_WORLD_KIT, "/inbox/kit", cinematic=False)
    assert "/inbox/kit/FrameforgeKit.tsx" in studio and "<Stage" in studio
    assert "kit-bholu-waving" in studio
    cine = agent_render.kit_section("vec2 sdWorld(vec3 p);", "/inbox/kit", cinematic=True)
    assert "/inbox/kit/world.glsl" in cine and "sdWorld" in cine
    assert agent_render.kit_files(_WORLD_KIT, cinematic=False).keys() == {"FrameforgeKit.tsx"}
    assert agent_render.kit_files("w", cinematic=True) == {"world.glsl": "w"}


def test_atelier_saves_the_page_with_its_layers_in_order(tmp_path, monkeypatch):
    monkeypatch.setattr(om_atelier, "call_claude_sync", lambda **k: (_SCENE, 0.0))
    monkeypatch.setattr(om_atelier, "character_page_problems", lambda *a, **k: [])
    (tmp_path / "v.wav").write_bytes(b"x")
    result = om_atelier.build_atelier_workspace_sync(
        job={"id": "j", "prompt": "p", "language": "English", "pipeline": "animated-explainer"},
        plan={},
        scenes=[{"duration_seconds": 5.0}],
        audio_path=tmp_path / "v.wav",
        audio_duration=5.0,
        work_dir=tmp_path,
        claude_cli="claude",
        model="m",
        kit_svg=_WORLD_KIT,
    )
    saved = (result.workspace_dir / "index.html").read_text()
    assert saved.index('class="layer-sky"') < saved.index('class="layer-people"')
    assert result.index_html == _SCENE  # Claude's own page stays as written, for repairs


def test_the_agent_prompt_carries_the_long_video_section():
    from openmontage_worker import agent_render

    text = agent_render.build_agent_prompt(
        project_id="p1",
        prompt="story",
        language="English",
        style_hint="animated-explainer",
        narration="",
        audio_path=None,
        seconds=30.0,
        long_video_section="LONG VIDEO DRAWING KIT: use it",
    )
    assert "LONG VIDEO DRAWING KIT: use it" in text
    assert "LONG VIDEO" not in agent_render.build_agent_prompt(
        project_id="p1",
        prompt="story",
        language="English",
        style_hint="animated-explainer",
        narration="",
        audio_path=None,
        seconds=30.0,
    )


# ---- journeys and smooth scene changes (user, 2026-12-29: no sudden jumps) ------------------


def _planner_instruction(monkeypatch, mode: str) -> str:
    calls: list[dict] = []

    def fake_plan(**kwargs):
        calls.append(kwargs)
        return _words_plan(820), 0.0

    monkeypatch.setattr(lv, "plan_scenes_sync", fake_plan)
    monkeypatch.setattr(lv, "style_sheet_sync", lambda **k: "")
    monkeypatch.setattr(lv, "kit_sync", lambda **k: "")
    monkeypatch.setattr(lv, "world_sync", lambda **k: "")
    job = {"prompt": "p", "language": "English", "target_duration_seconds": 300, "mode": mode}
    lv.plan_long_video(job, _planning_settings())
    return str(calls[0]["extra_instruction"])


def test_standard_and_studio_plans_show_a_trip_as_one_journey_scene(monkeypatch):
    for mode in ("standard", "studio"):
        instruction = _planner_instruction(monkeypatch, mode)
        assert '"transition": "journey"' in instruction and '"transition": "fade"' in instruction
    # Cinematic is left as it is for now
    assert "journey" not in _planner_instruction(monkeypatch, "cinematic")


def test_places_joined_by_a_journey_are_one_world_and_the_page_follows_the_trip():
    assert 'joined by a journey scene (transition "journey") are views of ONE world' in (
        lv.KIT_PROMPT
    )
    brief = om_kit.kit_brief(_WORLD_KIT)
    assert 'JOURNEY: in a scene whose transition is "journey"' in brief
    assert "Never cut inside the scene" in brief
    from openmontage_worker.style_guide import ANIMATION_RULES

    assert "a short fade into every scene is added after you write the page" in ANIMATION_RULES
    assert "never fade a scene to black" in ANIMATION_RULES


def test_studio_gets_a_camera_and_scene_changes_that_fade_and_is_told_to_use_them():
    from openmontage_worker import agent_render

    tsx = om_kit.studio_kit_files(_WORLD_KIT)["FrameforgeKit.tsx"]
    assert 'from "remotion"' in tsx and "export const SceneChanges" in tsx
    assert "camera?: number" in tsx
    # the camera moves only the world and the front pieces
    moved = re.findall(r'data-layer="(\w+)" transform=\{`translate\(\$\{-\(props\.camera', tsx)
    assert moved == ["world", "front"]
    studio = agent_render.kit_section(_WORLD_KIT, "/inbox/kit", cinematic=False)
    assert "<SceneChanges" in studio and "JOURNEYS" in studio and "camera" in studio
    cine = agent_render.kit_section("vec2 sdWorld(vec3 p);", "/inbox/kit", cinematic=True)
    assert "SceneChanges" not in cine and "JOURNEY" not in cine


def test_the_saved_standard_page_fades_every_scene_change(tmp_path, monkeypatch):
    from openmontage_worker.scene_changes import strip_scene_fades

    page = (
        '<html><body><section id="scene-1" class="clip" data-start="0" data-duration="5" '
        'data-track-index="1">A</section><section id="scene-2" class="clip" data-start="5" '
        'data-duration="5" data-track-index="1">B</section></body></html>'
    )
    monkeypatch.setattr(om_atelier, "call_claude_sync", lambda **k: (page, 0.0))
    monkeypatch.setattr(om_atelier, "character_page_problems", lambda *a: [])
    (tmp_path / "v.wav").write_bytes(b"RIFF")
    result = om_atelier.build_atelier_workspace_sync(
        job={"id": "j", "prompt": "p", "language": "English"},
        plan={},
        scenes=[{"duration_seconds": 5}, {"duration_seconds": 5}],
        audio_path=tmp_path / "v.wav",
        audio_duration=10.0,
        work_dir=tmp_path,
        claude_cli="claude",
        model="m",
        timeout_seconds=1.0,
    )
    saved = (result.workspace_dir / "index.html").read_text()
    assert 'tl.fromTo("#scene-2",{opacity:0}' in saved
    assert strip_scene_fades(saved) == page and result.index_html == page
