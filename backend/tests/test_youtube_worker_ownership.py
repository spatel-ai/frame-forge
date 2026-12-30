"""Step 0 of long-video work: only the attempt that holds a YouTube job may change it.

A claim is identified by the worker id AND the attempt number (`youtube_jobs.attempts`, raised by
every claim). A worker whose lease was taken over must not change the job, its files, its S3 object
or the wallet, and credits are settled once (backend money rules 3, 4 and 9)."""

from __future__ import annotations

import asyncio
import sys
import threading
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from app.core.config import Settings
from app.providers import MockProvider
from app.wallet import ledger
from app.youtube.db import COMPLETED, FAILED, QUEUED
from app.youtube.schemas import CreateYouTubeJobIn
from app.youtube.service import YouTubeService

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import openmontage_worker.worker as worker_mod  # noqa: E402
from openmontage_worker.agent_render import project_id_for  # noqa: E402
from openmontage_worker.config import WorkerSettings  # noqa: E402
from openmontage_worker.progress import JobProgress  # noqa: E402
from openmontage_worker.runner import RenderOutcome  # noqa: E402
from openmontage_worker.worker import StandaloneWorker  # noqa: E402

USER = "u-own"


class Bench:
    """One user with 500 credits, the backend service and as many workers as a test needs."""

    def __init__(self, database_url: str, data_dir: Path) -> None:
        self.url, self.data_dir = database_url, data_dir
        self.engine = create_engine(database_url)
        now = datetime.now(timezone.utc)
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, email, name, password_hash, email_verified_at, "
                    "created_at) VALUES (:id, 'own@example.com', :id, 'hash', :now, :now)"
                ),
                {"id": USER, "now": now},
            )
            ledger.grant(conn, USER, 500, ref_id="seed", created_by="test")
        self.service = self.new_service()

    def new_service(self) -> YouTubeService:
        settings = Settings(
            database_url=self.url, data_dir=self.data_dir, youtube_worker_mode="mock"
        )
        return YouTubeService(settings, self.engine, MockProvider(settings))

    def worker(self, **settings) -> StandaloneWorker:
        return StandaloneWorker(
            WorkerSettings(
                database_url=self.url, data_dir=self.data_dir, worker_mode="mock", **settings
            )
        )

    def enqueue(self, tier: str = "standard") -> str:
        job = self.service.enqueue(
            USER, CreateYouTubeJobIn(prompt="Explain how bees make honey", tier=tier)
        )
        return str(job["id"])

    def job(self, job_id: str) -> dict:
        job = self.service.store.get(job_id)
        assert job is not None
        return job

    def folder(self, job_id: str) -> Path:
        return self.data_dir / "youtube" / job_id

    def expire(self, job_id: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text("UPDATE youtube_jobs SET lease_expires_at = :past WHERE id = :id"),
                {"id": job_id, "past": datetime.now(timezone.utc) - timedelta(seconds=60)},
            )

    def take_back(self, job_id: str) -> None:
        """The lease expires and the backend puts the job back in the queue."""
        self.expire(job_id)
        assert self.service.recover_expired_leases() == 1
        assert self.job(job_id)["status"] == QUEUED

    def wallet(self) -> tuple[int, int]:
        w = ledger.get_wallet(self.engine, USER)
        with self.engine.connect() as conn:
            assert ledger.invariant_holds(conn, USER), "wallet and ledger disagree"
        return w.balance_credits, w.reserved_credits

    def settled(self, job_id: str) -> list[str]:
        with self.engine.connect() as conn:
            return list(
                conn.execute(
                    text(
                        "SELECT kind FROM ledger_entries WHERE ref_id = :ref "
                        "AND kind <> 'hold' ORDER BY created_at"
                    ),
                    {"ref": f"{job_id}#1"},
                ).scalars()
            )


@pytest.fixture
def bench(database_url, tmp_path) -> Bench:
    return Bench(database_url, tmp_path)


def _render(
    monkeypatch, steps: list[Callable[[Path], None]], *, recipe: bool = False
) -> list[Path]:
    """Each render writes its own bytes, then runs the next of `steps`. Returns the folders used."""
    folders: list[Path] = []

    def fake(job, work_dir, _settings, _progress=None):
        folders.append(work_dir)
        name = f"render-{len(folders)}"
        step = steps.pop(0) if steps else None
        work_dir.mkdir(parents=True, exist_ok=True)
        (work_dir / "voiceover.wav").write_bytes(name.encode())
        if step is not None:
            step(work_dir)
        (work_dir / "final.mp4").write_bytes(name.encode())
        if recipe:
            (work_dir / "recipe").mkdir()
            (work_dir / "recipe" / "index.html").write_text(name)
        return RenderOutcome(work_dir / "final.mp4", 0.0, "mock", recipe_saved=recipe)

    monkeypatch.setattr(worker_mod, "render_youtube_job", fake)
    return folders


class FakeS3:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.uploads: list[str] = []

    def upload_file(self, path, _bucket, key, ExtraArgs=None):  # noqa: N803 - boto3's name
        self.uploads.append(key)
        self.objects[key] = Path(path).read_bytes()

    def delete_object(self, Bucket, Key):  # noqa: N803 - boto3's names
        self.objects.pop(Key, None)


# ---- a stale worker changes nothing ------------------------------------------------------------


def test_stale_failure_never_overwrites_a_completed_job_or_moves_credits(bench, monkeypatch):
    """The audit's bug: worker A loses its lease, B finishes, then A fails. The job stays
    completed and charged once; another video's hold is not eaten."""
    job_id = bench.enqueue()

    def b_finishes_then_a_breaks(_folder: Path) -> None:
        bench.take_back(job_id)
        assert bench.worker().run_once() is True
        assert bench.job(job_id)["status"] == COMPLETED
        bench.enqueue()  # a second hold, which a double settlement would silently use up
        raise RuntimeError("worker A broke after losing the job")

    _render(monkeypatch, [b_finishes_then_a_breaks])
    assert bench.worker().run_once() is True

    done = bench.job(job_id)
    assert done["status"] == COMPLETED and done["error"] is None
    assert done["credits_captured"] is True and done["needs_review"] is False
    assert bench.settled(job_id) == ["capture"]
    assert bench.wallet() == (475, 25)
    assert (bench.folder(job_id) / "final.mp4").read_bytes() == b"render-2"


def test_stale_failure_leaves_the_new_attempt_running(bench):
    """B is still rendering when A fails: B keeps the job, its lease and the hold."""
    job_id = bench.enqueue()
    a, b = bench.worker(), bench.worker()
    old = a.claim_next()
    bench.take_back(job_id)
    new = b.claim_next()
    before = bench.job(job_id)

    assert a._fail_job(old, "late", capture_charge=False) is False
    assert bench.job(job_id) == before
    assert bench.settled(job_id) == [] and bench.wallet() == (500, 25)
    assert b._fail_job(new, "real failure", capture_charge=False) is True
    assert bench.settled(job_id) == ["release"] and bench.wallet() == (500, 0)


def test_stale_success_never_replaces_the_new_attempts_video_or_recipe(bench, monkeypatch):
    job_id = bench.enqueue()

    def b_finishes(_folder: Path) -> None:
        bench.take_back(job_id)
        assert bench.worker().run_once() is True

    _render(monkeypatch, [b_finishes], recipe=True)
    assert bench.worker().run_once() is True

    folder = bench.folder(job_id)
    assert (folder / "final.mp4").read_bytes() == b"render-2"
    assert (folder / "recipe" / "index.html").read_text() == "render-2"
    assert sorted(p.name for p in folder.iterdir()) == ["final.mp4", "recipe"]
    assert bench.settled(job_id) == ["capture"] and bench.wallet() == (475, 0)


def test_the_same_worker_cannot_write_with_an_older_attempt(bench):
    """The worker id alone is not enough: a worker may claim the same job twice. The attempt
    number fences the older claim out of the lease, the result and the progress."""
    job_id = bench.enqueue()
    worker = bench.worker()
    old = worker.claim_next()
    bench.take_back(job_id)
    new = worker.claim_next()
    assert (old["attempts"], new["attempts"]) == (1, 2)
    before = bench.job(job_id)

    assert worker._renew_lease(old) is False
    assert worker._fail_job(old, "late", capture_charge=False) is False
    assert worker._complete_job(old, Path("final.mp4"), 0.0) is False
    late = JobProgress(bench.engine, job_id, worker.worker_id, attempt=old["attempts"])
    late("Late step")
    late.close()
    assert bench.job(job_id) == before

    assert worker._renew_lease(new) is True


def test_heartbeat_cannot_revive_a_finished_job(bench):
    job_id = bench.enqueue()
    worker = bench.worker()
    job = worker.claim_next()
    assert worker._fail_job(job, "broke", capture_charge=False) is True
    assert worker._renew_lease(job) is False
    assert bench.job(job_id)["lease_expires_at"] is None


# ---- each attempt has its own output -----------------------------------------------------------


def test_every_attempt_renders_in_its_own_folder(bench, monkeypatch):
    job_id = bench.enqueue()
    seen: list[bytes] = []

    def b_finishes(folder: Path) -> None:
        bench.take_back(job_id)
        assert bench.worker().run_once() is True
        # B's run neither wrote into A's folder nor left its own working files behind.
        voice = folder / "voiceover.wav"
        seen.append(voice.read_bytes() if voice.is_file() else b"deleted")

    folders = _render(monkeypatch, [b_finishes])
    assert bench.worker().run_once() is True
    assert len(set(folders)) == 2
    assert all(bench.folder(job_id) in f.parents for f in folders)
    assert seen in ([b"render-1"], [b"deleted"])  # never B's bytes
    assert not any(f.exists() for f in folders)


def test_every_attempt_uploads_to_its_own_key_and_a_stale_upload_is_removed(bench, monkeypatch):
    s3 = FakeS3()
    monkeypatch.setattr(worker_mod, "_build_s3_client", lambda _region: s3)
    job_id = bench.enqueue()
    real_upload = s3.upload_file

    def b_finishes_during_a_upload(path, bucket, key, ExtraArgs=None):  # noqa: N803
        real_upload(path, bucket, key)
        if len(s3.uploads) == 1:
            bench.take_back(job_id)
            assert bench.worker(s3_bucket="bucket").run_once() is True

    monkeypatch.setattr(s3, "upload_file", b_finishes_during_a_upload)
    _render(monkeypatch, [])
    assert bench.worker(s3_bucket="bucket").run_once() is True

    done = bench.job(job_id)
    assert done["status"] == COMPLETED
    assert len(set(s3.uploads)) == 2, "both attempts wrote to the same S3 key"
    assert s3.objects == {done["output_key"]: b"render-2"}
    assert bench.settled(job_id) == ["capture"]


def test_a_worker_that_lost_the_job_does_not_upload(bench, monkeypatch):
    s3 = FakeS3()
    monkeypatch.setattr(worker_mod, "_build_s3_client", lambda _region: s3)
    job_id = bench.enqueue()
    _render(monkeypatch, [lambda _folder: bench.take_back(job_id)])
    assert bench.worker(s3_bucket="bucket").run_once() is True
    assert s3.uploads == []
    assert bench.job(job_id)["status"] == QUEUED


def test_openmontage_project_folder_is_different_for_each_retry():
    """Workers on one developer machine share the OpenMontage folder. A first attempt keeps the
    name it always had, so recipes made earlier still match."""
    assert project_id_for("AbC_12") == project_id_for("AbC_12", 1) == "ff-abc-12"
    assert project_id_for("AbC_12", 2) == "ff-abc-12-a2"


# ---- credits are settled once ------------------------------------------------------------------


def _finish(worker: StandaloneWorker, job: dict, tmp_path: Path) -> bool:
    out = tmp_path / "made" / "final.mp4"
    out.parent.mkdir(exist_ok=True)
    out.write_bytes(b"video")
    return worker._complete_job(job, out, 0.0)


def test_repeating_a_settlement_moves_credits_once(bench, tmp_path):
    job_id = bench.enqueue()
    worker = bench.worker()
    job = worker.claim_next()
    assert _finish(worker, job, tmp_path) is True
    assert _finish(worker, job, tmp_path) is False
    assert worker._fail_job(job, "late", capture_charge=True) is False
    assert bench.settled(job_id) == ["capture"] and bench.wallet() == (475, 0)


def test_an_already_written_capture_is_not_taken_twice(bench, tmp_path):
    """The old code changed the wallet even when the ledger row already existed."""
    job_id = bench.enqueue()
    bench.enqueue()
    worker = bench.worker()
    job = worker.claim_next()
    with bench.engine.begin() as conn:
        ledger.youtube_capture(conn, USER, job_id)
    assert _finish(worker, job, tmp_path) is True
    assert bench.settled(job_id) == ["capture"] and bench.wallet() == (475, 25)


def test_a_contradicting_ledger_is_flagged_and_moves_nothing(bench, tmp_path):
    """The hold was already returned: delivering cannot charge it. The job fails for staff to
    review, and no credits move."""
    job_id = bench.enqueue()
    bench.enqueue()
    worker = bench.worker()
    job = worker.claim_next()
    with bench.engine.begin() as conn:
        ledger.youtube_release(conn, USER, job_id)
    with pytest.raises(worker_mod.SettlementConflict):
        _finish(worker, job, tmp_path)
    assert bench.job(job_id)["status"] == "rendering"  # rolled back with the ledger
    assert worker._fail_job(job, "broke", capture_charge=True) is True
    failed = bench.job(job_id)
    assert failed["status"] == FAILED and failed["needs_review"] is True
    assert failed["credits_captured"] is False
    assert bench.settled(job_id) == ["release"] and bench.wallet() == (500, 25)


def test_worker_failure_and_lease_recovery_at_once_settle_once(bench):
    """A race on real database connections: the job's last attempt fails while the backend is
    recovering its expired lease. Exactly one of them settles the hold."""
    for _ in range(5):
        job_id = bench.enqueue()
        worker = bench.worker()
        job = worker.claim_next()
        bench.expire(job_id)
        with bench.engine.begin() as conn:
            conn.execute(
                text("UPDATE youtube_jobs SET render_attempts = 2 WHERE id = :id"), {"id": job_id}
            )
        gate = threading.Barrier(2)
        results: dict[str, object] = {}

        def fail(w=worker, j=job, g=gate, r=results) -> None:
            g.wait()
            r["worker"] = w._fail_job(j, "broke", capture_charge=False)

        def recover(g=gate, r=results) -> None:
            g.wait()
            r["recovered"] = bench.service.recover_expired_leases()

        threads = [threading.Thread(target=fail), threading.Thread(target=recover)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)
        assert int(bool(results["worker"])) + int(results["recovered"]) == 1, results
        assert bench.job(job_id)["status"] == FAILED
        assert bench.settled(job_id) == ["release"] and bench.wallet() == (500, 0)


# ---- a result that cannot be saved -------------------------------------------------------------


def test_a_video_that_cannot_be_put_in_place_fails_the_job_and_returns_credits(bench, monkeypatch):
    job_id = bench.enqueue()
    _render(monkeypatch, [])

    def broken(*_args, **_kwargs):
        raise OSError("disk is full")

    monkeypatch.setattr(worker_mod, "_publish", broken)
    assert bench.worker().run_once() is True
    assert bench.job(job_id)["status"] == FAILED
    assert bench.settled(job_id) == ["release"] and bench.wallet() == (500, 0)
    assert not bench.folder(job_id).exists()


def test_an_error_after_the_job_was_saved_keeps_it_completed(bench, monkeypatch):
    """The database saved the job but the answer was lost. The old code then marked the delivered
    video failed."""
    job_id = bench.enqueue()
    _render(monkeypatch, [])
    real = StandaloneWorker._complete_job

    def saved_then_lost(self, *args, **kwargs):
        real(self, *args, **kwargs)
        raise ConnectionError("connection lost after commit")

    monkeypatch.setattr(StandaloneWorker, "_complete_job", saved_then_lost)
    assert bench.worker().run_once() is True
    assert bench.job(job_id)["status"] == COMPLETED
    assert (bench.folder(job_id) / "final.mp4").is_file()
    assert bench.settled(job_id) == ["capture"] and bench.wallet() == (475, 0)


# ---- lease recovery and retries ----------------------------------------------------------------


def test_retries_stop_at_the_limit_and_return_the_credits_once(bench):
    """Unchanged behaviour: two requeues after a lost worker, then the job fails and the hold is
    returned. A repeated recovery changes nothing."""
    job_id = bench.enqueue()
    for attempt in (1, 2):
        claimed = bench.worker().claim_next()
        assert claimed["attempts"] == attempt
        bench.take_back(job_id)
        assert bench.wallet() == (500, 25)
    assert bench.worker().claim_next()["attempts"] == 3
    bench.expire(job_id)
    assert bench.service.recover_expired_leases() == 1
    assert bench.job(job_id)["status"] == FAILED
    assert bench.service.recover_expired_leases() == 0
    assert bench.settled(job_id) == ["release"] and bench.wallet() == (500, 0)


def test_a_lost_premium_attempt_is_charged_once_and_never_retried(bench):
    """Money rule 5: the outcome of the paid step is unknown."""
    job_id = bench.enqueue("premium")
    worker = bench.worker()
    job = worker.claim_next()
    bench.expire(job_id)
    assert bench.service.recover_expired_leases() == 1
    assert worker._fail_job(job, "late", capture_charge=True) is False
    lost = bench.job(job_id)
    assert lost["status"] == FAILED and lost["needs_review"] is True
    assert bench.worker().claim_next() is None
    assert bench.settled(job_id) == ["capture"] and bench.wallet() == (350, 0)


def test_one_job_with_a_contradicting_ledger_does_not_block_other_recoveries(bench):
    """All expired jobs were recovered in one transaction, so one bad ledger stopped them all on
    every tick. The bad one is failed and flagged; the other goes back to the queue."""
    bad, good = bench.enqueue(), bench.enqueue()
    worker = bench.worker()
    assert worker.claim_next()["id"] == bad and worker.claim_next()["id"] == good
    with bench.engine.begin() as conn:
        ledger.youtube_capture(conn, USER, bad)
        conn.execute(
            text("UPDATE youtube_jobs SET render_attempts = 2 WHERE id = :id"), {"id": bad}
        )
    bench.expire(bad)
    bench.expire(good)
    assert bench.service.recover_expired_leases() == 2
    flagged = bench.job(bad)
    assert flagged["status"] == FAILED and flagged["needs_review"] is True
    assert flagged["credits_captured"] is True  # what the ledger says, not what was hoped
    assert bench.job(good)["status"] == QUEUED
    assert bench.settled(bad) == ["capture"] and bench.wallet() == (475, 25)


# ---- the backend's own in-process worker (development) -----------------------------------------


@pytest.mark.parametrize("a_breaks", [True, False])
def test_stale_in_process_worker_changes_nothing(bench, monkeypatch, a_breaks):
    job_id = bench.enqueue()
    a, b = bench.new_service(), bench.new_service()
    b._worker_id = "api-other"
    real = YouTubeService._render_local
    folders: list[Path] = []

    def render(self, job, plan, work_dir, audio_path, **kwargs):
        folders.append(work_dir)
        if self is a:
            bench.take_back(job_id)
            assert asyncio.run(b.process_one_queued()) is True
            (bench.folder(job_id) / "final.mp4").write_bytes(b"made by b")
            if a_breaks:
                raise RuntimeError("A broke after losing the job")
        return real(self, job, plan, work_dir, audio_path, **kwargs)

    monkeypatch.setattr(YouTubeService, "_render_local", render)
    assert asyncio.run(a.process_one_queued()) is True

    done = bench.job(job_id)
    assert done["status"] == COMPLETED and done["error"] is None
    assert len(set(folders)) == 2
    assert (bench.folder(job_id) / "final.mp4").read_bytes() == b"made by b"
    assert bench.settled(job_id) == ["capture"] and bench.wallet() == (475, 0)


def test_stale_in_process_worker_cannot_advance_a_new_attempt(bench):
    """Both attempts pass through the same statuses, so a status check alone lets the old one
    push the new one forward."""
    job_id = bench.enqueue()
    store = bench.service.store
    old = store.claim_next_queued("api-1", 180)
    bench.take_back(job_id)
    new = store.claim_next_queued("api-1", 180)
    assert not store.transition(job_id, "planning", "assets_ready", owner=old)
    assert bench.job(job_id)["status"] == "planning"
    assert store.renew_lease(job_id, "api-1", 180, attempt=old["attempts"]) is False
    assert store.transition(job_id, "planning", "assets_ready", owner=new)


def test_in_process_attempts_upload_to_different_keys(bench):
    puts: list[str] = []

    class Storage:
        def put(self, _path, key):
            puts.append(key)

        def url(self, key, filename=None):
            return f"https://signed/{key}"

        def delete(self, key):
            puts.remove(key)

    bench.service.storage = Storage()
    first = bench.enqueue()
    assert asyncio.run(bench.service.process_one_queued()) is True
    retried = bench.enqueue()
    bench.service.store.claim_next_queued("lost", 180)
    bench.take_back(retried)
    assert asyncio.run(bench.service.process_one_queued()) is True
    assert puts == [bench.job(first)["output_key"], bench.job(retried)["output_key"]]
    assert puts[0].endswith("/attempt-1/final.mp4") and puts[1].endswith("/attempt-2/final.mp4")
