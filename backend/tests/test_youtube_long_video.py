"""D-111: a long video is one parent job and its tasks. Real PostgreSQL, real ffmpeg, the real
worker in mock mode (no Claude, no voice model, no HyperFrames): free and always the same."""

from __future__ import annotations

import shutil
import sys
import threading
import time
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from app.core.errors import ApiError
from app.main import create_app
from app.providers import MockProvider
from app.wallet import ledger
from app.youtube.db import YouTubeJobConflict
from app.youtube.long_video import MAX_SEGMENT_ATTEMPTS, estimated_seconds
from app.youtube.schemas import CreateLongVideoIn, CreateYouTubeJobIn
from app.youtube.service import YouTubeService

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import openmontage_worker.atelier as atelier_mod  # noqa: E402
import openmontage_worker.long_merge as merge_mod  # noqa: E402
import openmontage_worker.long_tasks as tasks_mod  # noqa: E402
import openmontage_worker.runner as runner_mod  # noqa: E402
import openmontage_worker.worker as worker_mod  # noqa: E402
from openmontage_worker.claude_cli import ClaudeLimitError  # noqa: E402
from openmontage_worker.config import WorkerSettings  # noqa: E402
from openmontage_worker.worker import StandaloneWorker, queue_state  # noqa: E402

pytestmark = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg and ffprobe"
)

USER = "u-long"
SCRIPT = "\n".join(
    " ".join(f"In part {p} the fox walks on, step {s}, past the old {thing}." for s in range(1, 7))
    for p, thing in enumerate(("mill", "bridge", "tower"), start=1)
)
PRICE = 75  # 60 to 90 seconds of speech at the normal 25 credits for 30 seconds


class Bench:
    def __init__(self, database_url: str, data_dir: Path) -> None:
        self.url, self.data_dir = database_url, data_dir
        self.engine = create_engine(database_url)
        self.add_user(USER)
        self.settings = Settings(
            database_url=database_url,
            data_dir=data_dir,
            youtube_worker_mode="mock",
            youtube_long_enabled=True,
        )
        self.service = YouTubeService(self.settings, self.engine, MockProvider(self.settings))

    def add_user(self, user: str) -> None:
        now = datetime.now(timezone.utc)
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, email, name, password_hash, email_verified_at, "
                    "created_at) VALUES (:id, :mail, :id, 'hash', :now, :now)"
                ),
                {"id": user, "mail": f"{user}@example.com", "now": now},
            )
            ledger.grant(conn, user, 500, ref_id=f"seed-{user}", created_by="test")

    def worker(self, **settings) -> StandaloneWorker:
        values = {"worker_mode": "mock", **settings}
        return StandaloneWorker(
            WorkerSettings(database_url=self.url, data_dir=self.data_dir, **values)
        )

    def enqueue(self, **kwargs) -> str:
        return self.service.enqueue_long(USER, CreateLongVideoIn(script=SCRIPT), **kwargs).job.id

    def planned(self) -> str:
        """A long video whose three segments are queued."""
        job_id = self.enqueue()
        assert self.worker().run_once() is True
        assert self.states(job_id) == {"plan": "completed", 1: "queued", 2: "queued", 3: "queued"}
        return job_id

    def job(self, job_id: str) -> dict:
        job = self.service.store.get(job_id)
        assert job is not None
        return job

    def tasks(self, job_id: str) -> dict:
        return {t["segment_index"] or t["kind"]: t for t in self.service.long.tasks(job_id)}

    def states(self, job_id: str) -> dict:
        return {k: t["status"] for k, t in self.tasks(job_id).items()}

    def out(self, job_id: str):
        return self.service.long_video(USER, job_id)

    def sql(self, statement: str, **params) -> None:
        with self.engine.begin() as conn:
            conn.execute(text(statement), params)

    def wallet(self) -> tuple[int, int]:
        w = ledger.get_wallet(self.engine, USER)
        with self.engine.connect() as conn:
            assert ledger.invariant_holds(conn, USER), "wallet and ledger disagree"
        return w.balance_credits, w.reserved_credits

    def entries(self, job_id: str) -> list[str]:
        with self.engine.connect() as conn:
            return sorted(
                conn.execute(
                    text("SELECT kind FROM ledger_entries WHERE ref_id LIKE :ref"),
                    {"ref": f"{job_id}%"},
                ).scalars()
            )

    def all_entries(self) -> int:
        with self.engine.connect() as conn:
            return conn.execute(text("SELECT count(*) FROM ledger_entries")).scalar_one()


@pytest.fixture
def bench(database_url, tmp_path, monkeypatch) -> Bench:
    monkeypatch.setattr(tasks_mod.CLAUDE_PAUSE, "until", {})
    return Bench(database_url, tmp_path)


def _drain(worker: StandaloneWorker) -> int:
    done = 0
    while worker.run_once():
        done += 1
        assert done < 40, "the worker never runs out of work"
    return done


def _fail_segment(monkeypatch, index: int, times: int) -> Counter:
    """Segment `index` breaks `times` times. Counts the renders of every segment."""
    renders: Counter = Counter()
    real = tasks_mod._test_picture

    def fake(target: Path, start: int, count: int, fps: int) -> None:
        number = int(target.parent.parent.name)
        renders[number] += 1
        if number == index and renders[number] <= times:
            raise RuntimeError("secret page text: render broke")
        real(target, start, count, fps)

    monkeypatch.setattr(tasks_mod, "_test_picture", fake)
    return renders


# ---- database ----------------------------------------------------------------------------------


def test_migration_0027_keeps_old_videos_and_goes_back(empty_schema, admin_engine):
    cfg = empty_schema.alembic_config()
    command.upgrade(cfg, "0026")
    engine = create_engine(empty_schema.url)
    insert_job = (
        "INSERT INTO youtube_jobs (id, user_id, language, prompt, credits_held, created_at, "
        "updated_at) VALUES (:id, 'u', 'English', 'old video', 25, now(), now())"
    )
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, email, name, password_hash, created_at) "
                "VALUES ('u', 'u@example.com', 'u', 'h', now())"
            )
        )
        conn.execute(text(insert_job), {"id": "old"})
    command.upgrade(cfg, "0027")
    with engine.begin() as conn:
        assert conn.execute(text("SELECT kind FROM youtube_jobs")).scalar_one() == "single"
        # The previous version's INSERT, which does not know `kind`, still works.
        conn.execute(text(insert_job), {"id": "from-old-code"})
        conn.execute(text("UPDATE youtube_jobs SET kind = 'long' WHERE id = 'old'"))
    indexes = {i["name"] for i in inspect(engine).get_indexes("youtube_tasks")}
    assert indexes == {
        "ix_youtube_tasks_one_per_segment",
        "ix_youtube_tasks_queued",
        "ix_youtube_tasks_lease",
    }
    with pytest.raises(RuntimeError, match="1 long video"):
        command.downgrade(cfg, "0026")
    with engine.begin() as conn:
        conn.execute(text("UPDATE youtube_jobs SET status = 'failed' WHERE id = 'old'"))
    command.downgrade(cfg, "0026")
    assert "youtube_tasks" not in inspect(engine).get_table_names()
    assert "kind" not in {c["name"] for c in inspect(engine).get_columns("youtube_jobs")}
    command.upgrade(cfg, "head")
    engine.dispose()


@pytest.mark.parametrize(
    ("columns", "values"),
    [
        ("kind", "'other'"),
        ("kind", "'segment'"),  # without a number
        ("kind, segment_index", "'segment', 0"),
        ("kind, segment_index", "'merge', 1"),
        ("kind", "'plan'"),  # the second one of this video
        ("kind, status", "'merge', 'running'"),  # without a worker
        ("kind, segment_index, status", "'segment', 1, 'completed'"),  # without a file
    ],
)
def test_the_database_refuses_impossible_tasks(bench, columns, values):
    job_id = bench.enqueue()
    with pytest.raises(IntegrityError):
        bench.sql(
            f"INSERT INTO youtube_tasks (id, job_id, {columns}, created_at, updated_at) "
            f"VALUES ('x', :job, {values}, now(), now())",
            job=job_id,
        )


# ---- creating ----------------------------------------------------------------------------------


def test_one_parent_one_hold_and_one_planning_task(bench):
    job_id = bench.enqueue(idempotency_key="k1")
    assert bench.enqueue(idempotency_key="k1") == job_id
    job = bench.job(job_id)
    assert (job["kind"], job["status"], job["credits_held"]) == ("long", "queued", PRICE)
    assert job["target_duration_seconds"] == estimated_seconds(SCRIPT) == 90
    assert bench.states(job_id) == {"plan": "queued"}
    assert bench.entries(job_id) == ["hold"]
    assert bench.wallet() == (500, PRICE)


def test_without_enough_credits_nothing_is_created(bench):
    bench.enqueue()
    for _ in range(5):
        bench.enqueue()
    with pytest.raises(ApiError) as refused:
        bench.enqueue()
    assert refused.value.status_code == 402
    with bench.engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM youtube_tasks")).scalar_one() == 6


def test_no_single_video_claim_takes_a_long_video(bench):
    """Neither the worker nor the backend's own runner; a single video behind it still runs."""
    long_id = bench.enqueue()
    worker = bench.worker()
    assert worker.claim_next() is None
    assert bench.service.store.claim_next_queued("api", 60) is None
    single = bench.service.enqueue(USER, CreateYouTubeJobIn(prompt="Explain how bees make honey"))
    assert bench.service.to_out(single).queue_position == 1
    assert bench.service.to_out(single).long_video is None
    claimed = worker.claim_next()
    assert claimed is not None and claimed["id"] == single["id"]
    assert bench.job(long_id)["status"] == "queued"


def test_single_videos_and_tasks_take_turns(bench):
    job_id = bench.planned()
    singles = [
        bench.service.enqueue(USER, CreateYouTubeJobIn(prompt=f"Explain bees and honey {n}"))["id"]
        for n in range(2)
    ]
    worker = bench.worker()
    seen = []
    for _ in range(4):
        worker.run_once()
        done = sum(bench.job(i)["status"] == "completed" for i in singles)
        seen.append((done, list(bench.states(job_id).values()).count("completed") - 1))
    assert seen == [(1, 0), (1, 1), (2, 1), (2, 2)]


# ---- the whole way -----------------------------------------------------------------------------


def test_a_long_video_from_script_to_one_file(bench):
    job_id = bench.enqueue()
    assert _drain(bench.worker()) == 5  # plan, three segments, merge

    job = bench.job(job_id)
    assert (job["status"], job["output_file"], job["error"]) == ("completed", "final.mp4", None)
    assert job["credits_captured"] is True
    assert bench.entries(job_id) == ["capture", "hold"]
    assert bench.wallet() == (500 - PRICE, 0)

    manifest = job["plan_json"]
    assert [s["index"] for s in manifest["segments"]] == [1, 2, 3]
    merged = bench.tasks(job_id)["merge"]
    final = bench.data_dir / "youtube" / job_id / "final.mp4"
    assert merge_mod.file_sha256(final) == merged["checksum"]
    assert merged["result_json"]["frame_count"] == manifest["total_frames"]
    times, hashes = merge_mod.frame_times_and_hashes(final)
    assert len(times) == manifest["total_frames"] and len(set(hashes)) == len(hashes)
    assert [p.name for p in final.parent.iterdir()] == ["final.mp4"]

    out = bench.out(job_id)
    assert out.job.video_url == f"/api/v1/youtube/jobs/{job_id}/video"
    assert out.job.long_video.stage == "completed" and out.job.long_video.progress_percent == 100
    assert out.job.editable is False
    assert [s.status for s in out.segments] == ["completed"] * 3
    assert out.segments[1].start_seconds == out.segments[0].duration_seconds


@pytest.mark.parametrize(
    ("message", "fails", "calls"),
    [
        ("the HyperFrames runtime is not available on this machine", 2, 3),
        ("the HyperFrames runtime is not available on this machine", 99, 4),
        ("another render error", 99, 1),
    ],
)
def test_a_renderer_that_is_not_ready_is_tried_again(tmp_path, monkeypatch, message, fails, calls):
    """Only the free render step repeats: a slow start must not throw Claude's page away."""
    out, seen = tmp_path / "out.mp4", []

    def fake(*_args, **_kwargs):
        seen.append(1)
        if len(seen) <= fails:
            return SimpleNamespace(returncode=1, stderr=message, stdout="")
        out.write_bytes(b"video")
        return SimpleNamespace(returncode=0, stderr="", stdout='{"actual_cost_usd": 0}')

    monkeypatch.setattr(runner_mod, "run_live", fake)
    monkeypatch.setattr(runner_mod, "_RUNTIME_WAIT_SECONDS", 0)

    def render() -> float:
        return runner_mod._invoke_openmontage_compose(
            repo_dir=tmp_path,
            work_dir=tmp_path,
            edit_decisions={},
            asset_manifest={},
            output_path=out,
            audio_path=None,
            budget_cap_usd=1,
            cache_max_gb=1,
        )

    if fails < calls:
        assert render() == 0
    else:
        with pytest.raises(RuntimeError, match=message):
            render()
    assert len(seen) == calls


def test_one_process_renders_one_video_at_a_time(tmp_path, monkeypatch):
    now, most = [], []

    def fake(cmd, **_kwargs):
        now.append(1)
        most.append(len(now))
        time.sleep(0.05)
        now.pop()
        (Path(cmd[-1]).parent / "out.mp4").write_bytes(b"video")
        return SimpleNamespace(returncode=0, stderr="", stdout='{"actual_cost_usd": 0}')

    monkeypatch.setattr(runner_mod, "run_live", fake)

    def render(folder: Path) -> None:
        folder.mkdir()
        runner_mod._invoke_openmontage_compose(
            repo_dir=tmp_path,
            work_dir=folder,
            edit_decisions={},
            asset_manifest={},
            output_path=folder / "out.mp4",
            audio_path=None,
            budget_cap_usd=1,
            cache_max_gb=1,
        )

    threads = [threading.Thread(target=render, args=(tmp_path / str(n),)) for n in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert most == [1, 1, 1]


def test_parallel_starts_that_many_workers(monkeypatch):
    ran = []

    def run(self) -> None:
        ran.append((self.worker_id, self.long_only))

    monkeypatch.setattr(StandaloneWorker, "run_forever", run)
    monkeypatch.setattr(worker_mod, "log_hyperframes_version", lambda: None)
    monkeypatch.setattr(worker_mod.signal, "signal", lambda *_: None)
    assert worker_mod.main(["--long-only", "--parallel", "2"]) == 0
    for thread in threading.enumerate():
        if thread.name.startswith("om-"):
            thread.join(timeout=10)
    assert len({worker_id for worker_id, _ in ran}) == 2 and all(only for _, only in ran)


def test_a_long_only_worker_leaves_single_videos_to_the_backend(bench):
    """The local launcher runs this worker next to a backend that makes single videos itself."""
    single = bench.service.enqueue(USER, CreateYouTubeJobIn(prompt="A fox finds an old mill"))
    job_id = bench.enqueue()
    worker = bench.worker()
    worker.long_only = True

    _drain(worker)

    assert bench.job(job_id)["status"] == "completed"
    assert bench.job(single["id"])["status"] == "queued"


def test_workers_at_the_same_time_never_share_a_task(bench, monkeypatch):
    """Three workers start together on three segments: each renders one, really at once, and
    exactly one of them makes the merge task."""
    job_id = bench.planned()
    together = threading.Barrier(3, timeout=30)
    renders: Counter = Counter()
    real = tasks_mod._test_picture

    def fake(target: Path, *args) -> None:
        renders[target.parent.parent.name] += 1
        together.wait()  # passes only when three segments are being rendered at the same time
        real(target, *args)

    monkeypatch.setattr(tasks_mod, "_test_picture", fake)
    threads = [threading.Thread(target=bench.worker().run_once) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert renders == {"001": 1, "002": 1, "003": 1}
    assert set(bench.states(job_id).values()) == {"completed", "queued"}
    assert bench.states(job_id)["merge"] == "queued"
    assert bench.job(job_id)["status"] == "uploading"
    assert len({t["checksum"] for k, t in bench.tasks(job_id).items() if isinstance(k, int)}) == 3


def test_claims_are_atomic_under_pressure(bench):
    for _ in range(3):
        bench.enqueue()
    with bench.engine.begin() as conn:
        for job_id in conn.execute(text("SELECT id FROM youtube_jobs")).scalars().all():
            for n in range(1, 11):
                conn.execute(
                    text(
                        "INSERT INTO youtube_tasks (id, job_id, kind, segment_index, created_at, "
                        "updated_at) VALUES (:id, :job, 'segment', :n, now(), now())"
                    ),
                    {"id": f"{job_id}-{n}", "job": job_id, "n": n},
                )
    claimed: list[str] = []

    def take(worker: StandaloneWorker) -> None:
        misses = 0
        while misses < 3:
            task = worker.long.claim_next()
            if task is None:
                misses += 1
            else:
                claimed.append(task["id"])

    threads = [threading.Thread(target=take, args=(bench.worker(),)) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert len(claimed) == len(set(claimed)) == 33


# ---- failure and selective retry ---------------------------------------------------------------


def test_a_broken_segment_is_tried_again_alone(bench, monkeypatch):
    renders = _fail_segment(monkeypatch, 2, times=1)
    job_id = bench.enqueue()
    _drain(bench.worker())
    assert bench.job(job_id)["status"] == "completed"
    assert renders == {1: 1, 2: 2, 3: 1}
    assert bench.entries(job_id) == ["capture", "hold"]


def test_only_the_failed_segment_is_regenerated(bench, monkeypatch):
    renders = _fail_segment(monkeypatch, 2, times=2)
    job_id = bench.enqueue()
    worker = bench.worker()
    _drain(worker)

    assert bench.states(job_id) == {
        "plan": "completed",
        1: "completed",
        2: "failed",
        3: "completed",
    }
    assert bench.job(job_id)["status"] == "rendering"
    assert bench.wallet() == (500, PRICE), "the hold waits for the customer"
    out = bench.out(job_id)
    assert out.job.long_video.stage == "needs_attention" and out.job.long_video.can_cancel
    assert [s.can_regenerate for s in out.segments] == [False, True, False]
    assert "secret" not in out.model_dump_json()
    assert "secret page text" in bench.tasks(job_id)[2]["error_detail"]
    good = {i: bench.tasks(job_id)[i]["checksum"] for i in (1, 3)}

    for index in (1, 3):
        with pytest.raises(ApiError) as refused:
            bench.service.regenerate_segment(USER, job_id, index)
        assert refused.value.code == "segment_not_failed"
    out = bench.service.regenerate_segment(USER, job_id, 2)
    assert [s.status for s in out.segments] == ["completed", "waiting", "completed"]
    assert out.job.long_video.stage == "rendering"
    with pytest.raises(ApiError):  # a second click
        bench.service.regenerate_segment(USER, job_id, 2)

    _drain(worker)
    assert bench.job(job_id)["status"] == "completed"
    assert renders == {1: 1, 2: 3, 3: 1}
    assert {i: bench.tasks(job_id)[i]["checksum"] for i in (1, 3)} == good
    assert bench.entries(job_id) == ["capture", "hold"]
    assert bench.wallet() == (500 - PRICE, 0)


def _limit_reached(monkeypatch, where: str, resets_at: datetime) -> list:
    """The first call of `where` is refused because Claude's usage limit is reached."""
    calls: list = []
    real = getattr(tasks_mod, where)

    def fake(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise ClaudeLimitError("You've reached your Fable limit.", resets_at)
        return real(*args, **kwargs)

    monkeypatch.setattr(tasks_mod, where, fake)
    return calls


@pytest.mark.parametrize("where", ["offline_plan", "_test_picture"])
def test_a_claude_limit_pauses_the_video_and_does_not_fail_it(bench, monkeypatch, where):
    """D-114: no try is used, the hold stays, and the work goes on after the limit's reset."""
    job_id = bench.enqueue() if where == "offline_plan" else bench.planned()
    task = "plan" if where == "offline_plan" else 1
    resets_at = datetime.now(timezone.utc) + timedelta(minutes=30)
    calls = _limit_reached(monkeypatch, where, resets_at)
    worker = bench.worker()
    assert worker.run_once() is True
    assert bench.states(job_id)[task] == "queued"
    assert bench.tasks(job_id)[task]["attempts"] == 0
    assert bench.job(job_id)["status"] == ("queued" if task == "plan" else "rendering")
    assert bench.wallet() == (500, PRICE)

    # Until then no worker of this process asks Claude again.
    assert worker.run_once() is False and bench.worker().run_once() is False
    assert len(calls) == 1

    monkeypatch.setattr(tasks_mod, "_now", lambda: resets_at + timedelta(minutes=2))
    _drain(worker)
    assert bench.job(job_id)["status"] == "completed"
    assert bench.wallet() == (500 - PRICE, 0)


def test_a_video_paused_before_its_plan_can_be_cancelled(bench, monkeypatch):
    job_id = bench.enqueue()
    _limit_reached(monkeypatch, "offline_plan", datetime.now(timezone.utc) + timedelta(days=2))
    bench.worker().run_once()
    assert bench.out(job_id).job.long_video.can_cancel is True


def test_a_long_limit_is_checked_again_every_hour(bench, monkeypatch):
    """The owner may get more usage before the reset."""
    bench.enqueue()
    now = datetime.now(timezone.utc)
    calls = _limit_reached(monkeypatch, "offline_plan", now + timedelta(days=2))
    worker = bench.worker()
    worker.run_once()
    monkeypatch.setattr(tasks_mod, "_now", lambda: now + timedelta(minutes=62))
    assert worker.run_once() is True and len(calls) == 2


def test_a_limit_of_one_model_does_not_stop_the_other(bench, monkeypatch):
    """D-115: segments (Fable) are paused; the next video is still planned (Opus)."""
    first = bench.planned()
    _limit_reached(monkeypatch, "_test_picture", datetime.now(timezone.utc) + timedelta(days=2))
    worker = bench.worker()
    worker.run_once()
    second = bench.enqueue()
    assert worker.run_once() is True
    assert bench.states(second)["plan"] == "completed"
    assert worker.run_once() is False
    assert bench.states(first)[1] == "queued"


def test_a_finished_video_is_joined_while_claude_is_paused(bench, monkeypatch):
    job_id = bench.planned()
    worker = bench.worker()
    for _ in range(3):
        worker.run_once()
    assert bench.states(job_id)["merge"] == "queued"
    later = tasks_mod._now() + timedelta(hours=1)
    monkeypatch.setattr(tasks_mod.CLAUDE_PAUSE, "until", {"plan": later, "segment": later})
    assert worker.run_once() is True
    assert bench.job(job_id)["status"] == "completed"


def test_regeneration_has_an_end(bench, monkeypatch):
    renders = _fail_segment(monkeypatch, 1, times=99)
    job_id = bench.enqueue()
    worker = bench.worker()
    _drain(worker)
    for _ in range(MAX_SEGMENT_ATTEMPTS - 2):
        bench.service.regenerate_segment(USER, job_id, 1)
        assert _drain(worker) == 1
    assert renders[1] == MAX_SEGMENT_ATTEMPTS
    assert bench.out(job_id).segments[0].can_regenerate is False
    with pytest.raises(ApiError, match="too many times"):
        bench.service.regenerate_segment(USER, job_id, 1)


def test_giving_up_returns_the_credits_once_and_stops_the_other_workers(bench, monkeypatch):
    _fail_segment(monkeypatch, 1, times=99)
    job_id = bench.planned()
    first, second = bench.worker(), bench.worker()
    first.run_once()
    first.run_once()
    assert bench.states(job_id)[1] == "failed"
    running = second.long.claim_next()

    for _ in range(2):
        assert bench.service.cancel_job(USER, job_id).status == "cancelled"
    assert bench.entries(job_id) == ["hold", "release"]
    assert bench.wallet() == (500, 0)
    assert second.long.renew_lease(running) is False
    assert _drain(first) == 0
    assert not (bench.data_dir / "youtube" / job_id).exists()


def test_a_video_can_be_cancelled_while_its_parts_are_made(bench, monkeypatch):
    """D-116: the running Claude call is stopped at once, and the credits go back once."""
    monkeypatch.setattr(tasks_mod, "_HEARTBEAT_SECONDS", 0.1)
    calling, stopped = threading.Event(), threading.Event()

    def claude_call(*_args, **_kwargs):
        calling.set()
        stop = tasks_mod.STOP_CALLS.get()
        assert stop is not None and stop.wait(10)
        stopped.set()
        raise tasks_mod.ProcessStopped("claude")

    job_id = bench.planned()
    monkeypatch.setattr(tasks_mod, "_test_picture", claude_call)
    worker = bench.worker()
    thread = threading.Thread(target=worker.run_once)
    thread.start()
    assert calling.wait(10)
    assert bench.out(job_id).job.long_video.can_cancel is True
    assert bench.service.cancel_job(USER, job_id).status == "cancelled"
    thread.join(10)
    assert stopped.is_set() and not thread.is_alive()
    assert set(bench.states(job_id).values()) == {"completed", "cancelled"}
    assert bench.out(job_id).job.long_video.can_cancel is False
    assert bench.entries(job_id) == ["hold", "release"]
    assert bench.wallet() == (500, 0)
    assert worker.run_once() is False
    assert tasks_mod.STOP_CALLS.get() is None


def test_a_finished_video_cannot_be_cancelled(bench):
    job_id = bench.enqueue()
    _drain(bench.worker())
    assert bench.job(job_id)["status"] == "completed"
    with pytest.raises(ApiError) as refused:
        bench.service.cancel_job(USER, job_id)
    assert refused.value.code == "job_not_queued"
    assert bench.entries(job_id) == ["capture", "hold"]


def test_a_group_nobody_looks_after_ends_and_returns_its_credits(bench, monkeypatch):
    _fail_segment(monkeypatch, 3, times=99)
    job_id = bench.enqueue()
    _drain(bench.worker())
    bench.service.recover_expired_leases()
    assert bench.job(job_id)["status"] == "rendering"
    bench.sql("UPDATE youtube_tasks SET finished_at = now() - interval '25 hours'")
    bench.service.recover_expired_leases()
    bench.service.recover_expired_leases()
    job = bench.job(job_id)
    assert job["status"] == "failed" and "credits were returned" in job["error"]
    assert bench.entries(job_id) == ["hold", "release"]
    with pytest.raises(YouTubeJobConflict):
        bench.service.long.regenerate(job_id, USER, 3)


@pytest.mark.parametrize("broken", ["plan", "merge"])
def test_without_a_plan_or_a_merge_the_video_fails_and_is_free(bench, monkeypatch, broken):
    def fail(*_args, **_kwargs):
        raise RuntimeError("secret reason")

    monkeypatch.setattr(tasks_mod, "_test_tone" if broken == "plan" else "merge", fail)
    job_id = bench.enqueue()
    _drain(bench.worker())
    task = bench.tasks(job_id)[broken]
    assert (task["status"], task["attempts"]) == ("failed", 2)
    job = bench.job(job_id)
    assert job["status"] == "failed" and "secret" not in job["error"]
    assert bench.entries(job_id) == ["hold", "release"]
    assert bench.wallet() == (500, 0)


# ---- ownership ---------------------------------------------------------------------------------


def _expire(bench: Bench, job_id: str) -> None:
    bench.sql(
        "UPDATE youtube_tasks SET lease_expires_at = now() - interval '1 minute' "
        "WHERE job_id = :id AND status = 'running'",
        id=job_id,
    )
    assert bench.service.recover_expired_leases() == 1


@pytest.mark.parametrize("breaks", [False, True])
def test_a_worker_that_lost_its_segment_changes_nothing(bench, monkeypatch, breaks):
    """A loses its lease while rendering and B finishes. A's late end, good or bad, leaves B's
    file, the task and the credits alone."""
    job_id = bench.planned()
    real, calls = tasks_mod._test_picture, []

    def fake(target: Path, *args) -> None:
        calls.append(target)
        if len(calls) == 1:
            _expire(bench, job_id)
            assert bench.worker().run_once() is True
            if breaks:
                raise RuntimeError("late")
        real(target, *args)

    monkeypatch.setattr(tasks_mod, "_test_picture", fake)
    bench.worker().run_once()
    task = bench.tasks(job_id)[1]
    assert (task["status"], task["attempts"]) == ("completed", 2)
    assert task["output_path"] == "segments/001/attempt-2/segment.mp4"
    folder = bench.data_dir / "youtube" / job_id / "segments" / "001"
    assert [p.name for p in folder.iterdir()] == ["attempt-2"]
    assert merge_mod.file_sha256(folder / "attempt-2" / "segment.mp4") == task["checksum"]
    _drain(bench.worker())
    assert bench.job(job_id)["status"] == "completed"
    assert bench.entries(job_id) == ["capture", "hold"]


def test_two_merges_charge_once(bench, monkeypatch):
    """The first merge loses its lease just before the end; the second one delivers."""
    job_id = bench.planned()
    worker = bench.worker()
    for _ in range(3):
        worker.run_once()
    real, calls = tasks_mod.merge, []

    def fake(*args):
        calls.append(1)
        result = real(*args)
        if len(calls) == 1:
            _expire(bench, job_id)
            assert bench.worker().run_once() is True
        return result

    monkeypatch.setattr(tasks_mod, "merge", fake)
    worker.run_once()
    assert len(calls) == 2
    assert bench.job(job_id)["status"] == "completed"
    assert (bench.data_dir / "youtube" / job_id / "final.mp4").is_file()
    assert bench.entries(job_id) == ["capture", "hold"]
    assert bench.wallet() == (500 - PRICE, 0)


def test_dead_workers_use_up_the_tries_and_then_the_credits_return(bench):
    job_id = bench.enqueue()
    for _ in range(2):
        assert bench.worker().long.claim_next() is not None
        _expire(bench, job_id)
    assert bench.states(job_id) == {"plan": "failed"}
    assert bench.job(job_id)["status"] == "failed"
    assert bench.entries(job_id) == ["hold", "release"]


def test_tasks_never_write_to_the_ledger(bench):
    before = bench.all_entries()
    job_id = bench.planned()
    worker = bench.worker()
    for _ in range(3):
        worker.run_once()
    assert bench.states(job_id)["merge"] == "queued"
    assert bench.all_entries() == before + 1  # the parent's hold


def test_the_scaler_and_the_page_count_tasks_not_the_group(bench):
    bench.planned()
    worker = bench.worker()
    assert queue_state(bench.engine)[:2] == bench.service.store.queue_metrics() == (3, 0)
    worker.long.claim_next()
    queued, active, hosts = queue_state(bench.engine)
    assert (queued, active, len(hosts)) == (2, 1, 1)
    assert bench.service.store.queue_metrics() == (2, 1)


# ---- merging -----------------------------------------------------------------------------------


def _ready_to_merge(bench: Bench) -> tuple[str, StandaloneWorker]:
    job_id, worker = bench.planned(), bench.worker()
    for _ in range(3):
        worker.run_once()
    return job_id, worker


@pytest.mark.parametrize("damage", ["changed", "missing"])
def test_the_merge_sends_only_a_damaged_segment_back(bench, damage):
    job_id, worker = _ready_to_merge(bench)
    path = bench.data_dir / "youtube" / job_id / bench.tasks(job_id)[2]["output_path"]
    path.unlink() if damage == "missing" else path.write_bytes(path.read_bytes()[:-1] + b"x")
    worker.run_once()
    assert bench.states(job_id) == {
        "plan": "completed",
        1: "completed",
        2: "queued",
        3: "completed",
    }
    assert bench.job(job_id)["status"] == "rendering"
    _drain(worker)
    assert bench.job(job_id)["status"] == "completed"
    assert [bench.tasks(job_id)[i]["attempts"] for i in (1, 2, 3)] == [1, 2, 1]
    assert bench.entries(job_id) == ["capture", "hold"]


@pytest.mark.parametrize(
    ("mistake", "said"),
    [
        ("swap", "pictures of segment 1"),
        ("drop", "frames instead of"),
        ("sound", "sound at the start of segment 2"),
    ],
)
def test_the_checks_catch_a_wrong_merge(bench, tmp_path, monkeypatch, mistake, said):
    """The checks run on a video that was really merged wrongly."""
    job_id, _ = _ready_to_merge(bench)
    manifest, tasks = bench.job(job_id)["plan_json"], bench.tasks(job_id)
    folder = bench.data_dir / "youtube" / job_id
    parts = [
        merge_mod.Part(
            index=i,
            video=folder / tasks[i]["output_path"],
            checksum=tasks[i]["checksum"],
            frame_count=manifest["segments"][i - 1]["frame_count"],
            format=tasks[i]["result_json"]["format"],
            frames_sha256=tasks[i]["result_json"]["frames_sha256"],
            voice=folder / tasks["plan"]["output_path"] / f"{i:03d}.wav",
        )
        for i in (1, 2, 3)
    ]
    # The order of the list does not matter; the numbers do.
    good, report = merge_mod.merge(parts[::-1], tmp_path / "good", 30)
    assert [b["first_frame"] for b in report["boundaries"]] == [
        s["start_frame"] for s in manifest["segments"]
    ]
    with pytest.raises(merge_mod.MergeError, match="not a complete video"):
        merge_mod.merge(parts[:1] + parts[2:], tmp_path / "gap", 30)

    wrong, real = tmp_path / "wrong", merge_mod.ffmpeg

    def broken(args, cwd=None):
        if "parts.txt" in args:
            names = ["part-002.mp4", "part-001.mp4", "part-003.mp4"]
            names = {"swap": names, "drop": names[1::-1]}.get(mistake)
            if names:
                (wrong / "parts.txt").write_text("".join(f"file '{n}'\n" for n in names))
        if "master.wav" in args and mistake == "sound":
            shutil.copyfile(wrong / "master.wav", wrong / "kept.wav")
            real(["-i", "kept.wav", "-af", "areverse", "master-2.wav"], cwd=cwd)
            args = ["master-2.wav" if a == "master.wav" else a for a in args]
        return real(args, cwd=cwd)

    monkeypatch.setattr(merge_mod, "ffmpeg", broken)
    with pytest.raises(merge_mod.MergeError, match=said):
        merge_mod.merge(parts, wrong, 30)


def test_s3_gets_only_the_finished_video(bench, monkeypatch):
    objects: dict[str, int] = {}

    class FakeS3:
        def upload_file(self, path, _bucket, key, ExtraArgs=None):  # noqa: N803 - boto3's name
            objects[key] = Path(path).stat().st_size

        def delete_object(self, Bucket, Key):  # noqa: N803 - boto3's names
            objects.pop(Key)

    monkeypatch.setattr(worker_mod, "_build_s3_client", lambda _region: FakeS3())
    job_id = bench.enqueue()
    _drain(bench.worker(s3_bucket="bucket"))
    job = bench.job(job_id)
    assert job["output_file"] is None
    assert list(objects) == [job["output_key"]] == [f"videos/youtube/{job_id}/merge-1/final.mp4"]
    assert not (bench.data_dir / "youtube" / job_id).exists()


# ---- the Standard renderer ---------------------------------------------------------------------


def test_segments_use_the_standard_renderer_with_the_shared_story(bench, monkeypatch):
    """With the real mode on: Claude (a fixture) plans once and writes one page per segment, and
    every page goes through the same compose step as a short video's, with its own settings."""
    import json

    from openmontage_worker import long_story

    planned = [json.dumps(long_story.offline_plan(SCRIPT))]
    models: dict[str, set] = {"plan": set(), "page": set()}

    def write_plan(**kwargs):
        models["plan"].add(kwargs["model"])
        return planned.pop(), 0.5

    monkeypatch.setattr(long_story, "call_claude_sync", write_plan)
    pages: list[str] = []

    def write_page(**kwargs):
        models["page"].add(kwargs["model"])
        asked = kwargs["messages"][0]["content"]
        pages.append(asked)
        seconds = asked.split("Total Duration Seconds: ")[1].split("\n")[0]
        # The first page has the wrong length and must be sent back.
        length = "1" if len(pages) == 1 else seconds
        scenes = "".join(
            f'<section id="scene-{n}"><g class="ff-char"></g></section>' for n in range(1, 20)
        )
        return (
            f'<html><div data-composition-id="root" data-duration="{length}">{scenes}'
            '<audio src="assets/{}"></audio></div><script>window.__timelines; FF.camera(tl);'
            'FF.actor(tl).pose("wave", 0).look("up", 1).feel("happy", 1).walk(9, 1, 2)'
            '.run(9, 2, 3).jump(3).nod(4).talk(4, 5).pose("point", 5).look("left", 6)'
            '.pose("cheer", 7).feel("excited", 7).jump(7).nod(8)</script>'
            "</html>".replace("{}", asked.split('src="assets/')[1].split('"')[0]),
            0.25,
        )

    monkeypatch.setattr(atelier_mod, "call_claude_sync", write_page)
    composes: list[dict] = []

    def compose(**kwargs):
        composes.append(kwargs)
        cuts = kwargs["edit_decisions"]["cuts"]
        frames = round(cuts[-1]["out_seconds"] * 30)
        tasks_mod._test_picture(kwargs["output_path"], 0, frames, 30)
        return 0.0

    monkeypatch.setattr(runner_mod, "_invoke_openmontage_compose", compose)
    monkeypatch.setattr(WorkerSettings, "claude_cli", "claude")
    job_id = bench.enqueue()
    # No key: the fal.ai path gives silence, so no voice is paid or spoken.
    worker = bench.worker(worker_mode="openmontage", voice_engine="fal", fal_key="")
    _drain(worker)

    job = bench.job(job_id)
    assert job["status"] == "completed", bench.tasks(job_id)
    assert job["plan_json"]["planner"] == "claude"
    assert job["actual_cost_usd"] == pytest.approx(0.5 + 4 * 0.25)
    assert len(composes) == 3 and len(pages) == 4
    for kwargs in composes:
        assert kwargs["extra_env"]["HYPERFRAMES_RENDER_LOCK"] == "off"
        assert kwargs["extra_env"]["PRODUCER_MAX_WORKERS"] == "1"
        # Without this, 0.10.46 uses at least 2 Chrome workers from 120 frames on.
        assert int(kwargs["extra_env"]["PRODUCER_MIN_PARALLEL_FRAMES"]) > 30 * 3600
    world = job["plan_json"]["characters"][0]["design"]
    assert all(world in p and "SHARED BACKGROUNDS" in p for p in pages)
    assert len({p.split("STYLE REFERENCES")[1] for p in pages}) == 1
    # D-115: Opus plans, Fable writes and repairs the pages.
    assert models == {"plan": {"claude-opus-5-6"}, "page": {"claude-fable-5-2"}}


# ---- the API -----------------------------------------------------------------------------------


@pytest.fixture
def client(bench):
    from app.auth.deps import CurrentUser, current_user

    def make(user: str = USER, **changes) -> TestClient:
        app = create_app(settings=replace(bench.settings, **changes), start_poller=False)
        app.dependency_overrides[current_user] = lambda: CurrentUser(
            id=user,
            email=f"{user}@example.com",
            name=user,
            role="user",
            email_verified=True,
            session_id="s",
        )
        return TestClient(app)

    return make


URL = "/api/v1/youtube/long-videos"


def test_api_creates_shows_and_regenerates(bench, client, monkeypatch):
    _fail_segment(monkeypatch, 2, times=2)
    bench.add_user("other")
    with client() as http, client("other") as stranger:
        config = http.get("/api/v1/youtube/config").json()["long_video"]
        assert config == {
            "min_script_chars": 840,
            "max_script_chars": 8400,
            "chars_per_second": 14,
        }
        made = http.post(URL, json={"script": SCRIPT}, headers={"Idempotency-Key": "a"})
        assert made.status_code == 202, made.text
        body = made.json()
        job_id = body["job"]["id"]
        assert body["segments"] == [] and body["job"]["long_video"]["stage"] == "waiting"
        assert body["job"]["prompt"].endswith("…") and len(body["job"]["prompt"]) < 170
        again = http.post(URL, json={"script": SCRIPT}, headers={"Idempotency-Key": "a"})
        assert again.json()["job"]["id"] == job_id

        _drain(bench.worker())
        body = http.get(f"{URL}/{job_id}").json()
        assert [s["status"] for s in body["segments"]] == ["completed", "failed", "completed"]
        assert body["job"]["long_video"] == {
            "stage": "needs_attention",
            "segments_total": 3,
            "segments_completed": 2,
            "segments_failed": 1,
            "progress_percent": 62,
            "can_cancel": True,
        }
        # The list has one row for the group.
        rows = http.get("/api/v1/youtube/jobs").json()["items"]
        assert [r["long_video"]["segments_total"] for r in rows] == [3]

        redo = f"{URL}/{job_id}/segments/2/regenerate"
        assert stranger.get(f"{URL}/{job_id}").status_code == 404
        assert stranger.post(redo).status_code == 404
        assert stranger.post(f"/api/v1/youtube/jobs/{job_id}/cancel").status_code == 404
        assert http.post(f"{URL}/{job_id}/segments/9/regenerate").status_code == 404
        assert http.post(redo).status_code == 202
        assert http.post(redo).status_code == 409
        _drain(bench.worker())
        done = http.get(f"{URL}/{job_id}").json()["job"]
        assert done["status"] == "completed"
        assert http.get(done["video_url"]).headers["content-type"] == "video/mp4"


def test_api_refuses_bad_scripts_and_is_off_by_default(bench, client):
    with client() as http:
        for script in ("too short", "a" * 8401):
            answer = http.post(URL, json={"script": script})
            assert answer.status_code == 422 and "script" in answer.json()["fields"]
        single = http.post(
            "/api/v1/youtube/jobs",
            json={"prompt": "Explain how bees make honey"},
            headers={"Idempotency-Key": "single"},
        )
        assert single.status_code == 202
        assert http.get(f"{URL}/{single.json()['id']}").status_code == 404
        clash = http.post(URL, json={"script": SCRIPT}, headers={"Idempotency-Key": "single"})
        assert clash.status_code == 422
    assert Settings(database_url=bench.url).youtube_long_enabled is False
    with client(youtube_long_enabled=False) as http:
        assert http.get("/api/v1/youtube/config").json()["long_video"] is None
        assert http.post(URL, json={"script": SCRIPT}).status_code == 404
    assert bench.wallet() == (500, 25)


def test_a_script_is_priced_in_full_half_minutes():
    assert estimated_seconds("x" * 420) == 30
    assert estimated_seconds("x" * 421) == 60
    assert timedelta(seconds=estimated_seconds("x" * 8400)) == timedelta(minutes=10)
