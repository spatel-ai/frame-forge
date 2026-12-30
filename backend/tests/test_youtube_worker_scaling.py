"""Scaling down and deploying never stop a worker that is making a video (D-109).

Idle workers are stopped by name; a worker that claims a job at that moment finishes it, because
SIGTERM only stops it from claiming more and Docker waits `DRAIN_SECONDS` before killing it."""

from __future__ import annotations

import re
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

from app.core.config import Settings
from app.providers import MockProvider
from app.wallet import ledger
from app.youtube.db import COMPLETED, QUEUED
from app.youtube.schemas import CreateYouTubeJobIn
from app.youtube.service import YouTubeService

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import openmontage_worker.scaler as scaler_mod  # noqa: E402
import openmontage_worker.worker as worker_mod  # noqa: E402
from openmontage_worker.config import WorkerSettings  # noqa: E402
from openmontage_worker.runner import RenderOutcome  # noqa: E402
from openmontage_worker.scaler import (  # noqa: E402
    DRAIN_SECONDS,
    DockerComposeBackend,
    ThresholdScaler,
    worker_host,
)
from openmontage_worker.worker import StandaloneWorker, queue_state  # noqa: E402

A, B, C = "a" * 64, "b" * 64, "c" * 64


class FakePool:
    def __init__(self, *ids: str) -> None:
        self.ids = list(ids)
        self.stopped: list[str] = []
        self.scaled: list[int] = []
        self.still_draining = 0

    def current_workers(self) -> list[str]:
        return list(self.ids)

    def draining(self) -> int:
        return self.still_draining

    def scale_to(self, count: int) -> None:
        self.scaled.append(count)

    def stop(self, container_ids: list[str]) -> None:
        self.stopped += container_ids
        self.ids = [i for i in self.ids if i not in container_ids]


def _scaler(pool: FakePool, **kwargs) -> ThresholdScaler:
    return ThresholdScaler(
        pool, min_workers=1, max_workers=3, scale_down_idle_seconds=300, **kwargs
    )


def _cool(scaler: ThresholdScaler, active: int, busy: set[str]):
    scaler.reconcile(queued_jobs=0, active_jobs=active, busy_hosts=busy, now=0.0)
    return scaler.reconcile(queued_jobs=0, active_jobs=active, busy_hosts=busy, now=301.0)


# ---- which workers are stopped ------------------------------------------------------------------


def test_scale_down_stops_the_idle_workers_and_leaves_the_busy_one():
    """The old code asked Compose for one container and Compose kept the lowest number, busy or
    not. Here the first container is idle and the last one is rendering."""
    pool = FakePool(A, B, C)
    decision = _cool(_scaler(pool), active=1, busy={C[:12]})
    assert decision.action == "scale_down"
    assert pool.stopped == [B, A] and pool.ids == [C]
    assert pool.scaled == []  # Compose never chooses which container goes


def test_no_worker_is_stopped_when_every_surplus_worker_is_busy():
    """A worker finishing a job that is not counted (just completed) is still protected."""
    pool = FakePool(A, B)
    decision = _cool(_scaler(pool), active=0, busy={A[:12], B[:12]})
    assert decision.action == "cooldown" and pool.stopped == []


def test_draining_workers_count_towards_the_maximum():
    """A stopped worker may still be rendering, so new ones must not push the server past MAX."""
    pool = FakePool(A)
    pool.still_draining = 2
    assert _scaler(pool).reconcile(queued_jobs=9, active_jobs=1, now=0.0).action == "noop"
    pool.still_draining = 1
    decision = _scaler(pool).reconcile(queued_jobs=9, active_jobs=1, now=0.0)
    assert (decision.action, decision.desired, pool.scaled) == ("scale_up", 2, [2])


def test_worker_host_is_the_container_id_in_the_worker_id():
    assert worker_host("om-0123456789ab-1-a1b2c3") == "0123456789ab"
    assert worker_host("om-my-dev-pc-4242-a1b2c3") == "my-dev-pc"
    assert worker_host("api-77-a1b2c3") is None and worker_host(None) is None


# ---- the docker commands ------------------------------------------------------------------------


class FakeDocker:
    def __init__(self) -> None:
        self.runs: list[list[str]] = []
        self.stops: list[list[str]] = []
        self.running = [A, B]
        self.finished: set[str] = set()

    def run(self, cmd, **_kwargs):
        self.runs.append(cmd)
        out = "\n".join(self.running) if "ps" in cmd else ""
        return subprocess.CompletedProcess(cmd, 0, stdout=out, stderr="")

    def popen(self, cmd, **_kwargs):
        self.stops.append(cmd)
        docker = self

        class Proc:
            returncode = 0

            def poll(self):
                return 0 if cmd[-1] in docker.finished else None

        return Proc()


@pytest.fixture
def docker(monkeypatch) -> FakeDocker:
    fake = FakeDocker()
    monkeypatch.setattr(scaler_mod.subprocess, "run", fake.run)
    monkeypatch.setattr(scaler_mod.subprocess, "Popen", fake.popen)
    return fake


def test_stopping_a_worker_waits_for_its_job_without_blocking_the_scaler(docker):
    backend = DockerComposeBackend()
    backend.stop([B])
    cmd = docker.stops[0]
    assert cmd[-1] == B and str(DRAIN_SECONDS) in cmd and "docker stop" in " ".join(cmd)
    # Still rendering: not counted as a worker, and never asked to stop twice.
    assert backend.current_workers() == [A] and backend.draining() == 1
    backend.stop([B])
    assert len(docker.stops) == 1
    docker.finished.add(B)
    docker.running = [A]
    assert backend.current_workers() == [A] and backend.draining() == 0


def test_scaling_up_never_recreates_or_removes_a_running_worker(docker):
    """After a deploy the image or settings differ; plain `up` would replace busy containers. A
    draining container is still one of Compose's, so it is added to the count."""
    backend = DockerComposeBackend()
    backend.stop([B])
    backend.scale_to(2)
    cmd = docker.runs[-1]
    assert "--no-recreate" in cmd and "--no-build" in cmd and "--no-deps" in cmd
    assert cmd[cmd.index("--scale") + 1] == "openmontage-worker=3"


# ---- the worker itself ---------------------------------------------------------------------------


def _service(database_url: str, tmp_path: Path):
    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, email, name, password_hash, email_verified_at, created_at)"
                " VALUES ('u-s', 's@example.com', 's', 'hash', now(), now())"
            )
        )
        ledger.grant(conn, "u-s", 500, ref_id="seed", created_by="test")
    settings = Settings(database_url=database_url, data_dir=tmp_path, youtube_worker_mode="mock")
    return engine, YouTubeService(settings, engine, MockProvider(settings))


def test_a_worker_told_to_stop_finishes_its_video_and_claims_no_more(
    database_url, tmp_path, monkeypatch
):
    """What SIGTERM does (`main` calls request_stop). While the job runs, the scaler sees the
    container as busy."""
    engine, service = _service(database_url, tmp_path)
    first = service.enqueue("u-s", CreateYouTubeJobIn(prompt="Explain how bees make honey"))
    second = service.enqueue("u-s", CreateYouTubeJobIn(prompt="Explain how ants find food"))
    worker = StandaloneWorker(
        WorkerSettings(database_url=database_url, data_dir=tmp_path, worker_mode="mock")
    )
    worker.worker_id = f"om-{A[:12]}-1-a1b2c3"
    seen = []

    def render(_job, work_dir, _settings, _progress=None):
        seen.append(queue_state(engine))
        worker.request_stop()
        work_dir.mkdir(parents=True)
        (work_dir / "final.mp4").write_bytes(b"video")
        return RenderOutcome(work_dir / "final.mp4", 0.0, "mock")

    monkeypatch.setattr(worker_mod, "render_youtube_job", render)
    loop = threading.Thread(target=worker.run_forever, daemon=True)
    loop.start()
    loop.join(timeout=20)
    assert not loop.is_alive()
    assert seen == [(1, 1, {A[:12]})]
    assert service.store.get(first["id"])["status"] == COMPLETED
    assert service.store.get(second["id"])["status"] == QUEUED


def test_a_stop_signal_during_the_hourly_cleanup_claims_no_job(database_url, tmp_path, monkeypatch):
    _engine, service = _service(database_url, tmp_path)
    job = service.enqueue("u-s", CreateYouTubeJobIn(prompt="Explain how bees make honey"))
    worker = StandaloneWorker(
        WorkerSettings(database_url=database_url, data_dir=tmp_path, worker_mode="mock")
    )
    monkeypatch.setattr(worker, "sweep", worker.request_stop)
    worker.run_forever()
    assert service.store.get(job["id"])["status"] == QUEUED


def _ready_worker(database_url: str, tmp_path: Path) -> tuple[StandaloneWorker, Path]:
    ready = tmp_path / "ready"
    settings = WorkerSettings(
        database_url=database_url, data_dir=tmp_path, worker_mode="mock", ready_file=ready
    )
    return StandaloneWorker(settings), ready


def test_a_worker_is_ready_as_soon_as_it_holds_a_job_not_when_the_video_is_done(
    database_url, tmp_path, monkeypatch
):
    _engine, service = _service(database_url, tmp_path)
    service.enqueue("u-s", CreateYouTubeJobIn(prompt="Explain how bees make honey"))
    worker, ready = _ready_worker(database_url, tmp_path)
    seen = []

    def render(*_args):
        seen.append(ready.is_file())
        worker.request_stop()
        raise RuntimeError("enough")

    monkeypatch.setattr(worker_mod, "render_youtube_job", render)
    worker.run_forever()
    assert seen == [True]


def test_a_worker_that_cannot_read_the_queue_is_not_ready(database_url, tmp_path, monkeypatch):
    """Also not when the file is left from before the container restarted."""
    worker, ready = _ready_worker(database_url, tmp_path)
    ready.touch()

    def no_database():
        worker.request_stop()
        raise RuntimeError("no database")

    monkeypatch.setattr(worker, "sweep", lambda: 0)
    monkeypatch.setattr(worker, "claim_next", no_database)
    worker.run_forever()
    assert not ready.exists()


# ---- compose file and deploy scripts ----------------------------------------------------------


def _compose_service(name: str) -> str:
    compose = (ROOT_DIR / "docker-compose.server.yml").read_text(encoding="utf-8")
    found = re.search(rf"^  {name}:\n(.*?)(?=^  \S|^\S)", compose, re.S | re.M)
    assert found
    return found.group(1)


def test_docker_waits_as_long_as_the_longest_video():
    grace = re.search(r"stop_grace_period: (\d+)s", _compose_service("openmontage-worker"))
    assert grace and int(grace.group(1)) == DRAIN_SECONDS
    settings = WorkerSettings()
    page, render = settings.claude_atelier_timeout_seconds, 900
    # Standard: the plan, three page calls (two tries and one fix) and two renders.
    standard = settings.claude_cli_timeout_seconds + 3 * page + 2 * render
    # A Standard edit is the longest: each of its two rounds may call Claude twice.
    standard_edit = 4 * page + 2 * render
    cinematic = settings.claude_cli_timeout_seconds + settings.cinematic_timeout_seconds + render
    longest = max(standard, standard_edit, cinematic)
    assert longest == standard_edit
    # Recording the voice and the upload have no limit of their own; leave them time.
    assert longest + 1800 < DRAIN_SECONDS
    script = (ROOT_DIR / "update-workers.sh").read_text(encoding="utf-8")
    assert re.search(r"^DRAIN_SECONDS=(\d+)$", script, re.M).group(1) == str(DRAIN_SECONDS)


def test_deploy_updates_the_api_without_the_workers():
    """Compose starts nothing until every old container has stopped, so one `up` for everything
    would keep the API down until the worker's video is ready."""
    script = (ROOT_DIR / "server.sh").read_text(encoding="utf-8")
    ups = re.findall(r'^"\$\{COMPOSE\[@\]\}" up (.*)$', script, re.M)
    assert ups == ["-d --build db backend caddy"]


def test_an_update_of_everything_never_touches_the_video_workers():
    """The `server.sh` that servers have today pulls this file and then runs `up -d --build` for
    every service, with the 10 second limit the running worker was created with. A service behind a
    profile is left alone unless it is named."""
    assert re.search(
        r"^    profiles:\n      - workers$", _compose_service("openmontage-worker"), re.M
    )
    others = {name: _compose_service(name) for name in ("db", "backend", "caddy")}
    assert not [name for name, body in others.items() if "profiles:" in body]


def test_a_worker_is_healthy_when_it_can_read_the_queue():
    service = _compose_service("openmontage-worker")
    ready = re.search(r"YT_WORKER_READY_FILE: (\S+)", service)
    assert ready and f'test: ["CMD", "test", "-f", "{ready.group(1)}"]' in service


def test_the_replacement_is_a_service_that_runs_again_after_a_reboot_or_a_failure():
    """A background process dies with the server and leaves the stopped workers stopped."""
    script = (ROOT_DIR / "server.sh").read_text(encoding="utf-8")
    unit = re.search(
        r"frameforge-workers\.service >/dev/null <<EOF\n(.*?)^EOF$", script, re.S | re.M
    )
    assert unit
    lines = unit.group(1).splitlines()
    assert 'ExecStart=/usr/bin/env bash "$APP_DIR/update-workers.sh"' in lines
    # 3: this version was rolled back or cannot be built; trying it again would not help.
    assert "RestartPreventExitStatus=3" in lines
    assert "Restart=on-failure" in lines and "WantedBy=multi-user.target" in lines
    assert "After=docker.service" in lines
    # Not `oneshot`: the server would count as still starting until the last video is ready.
    assert "Type=exec" in lines
    assert "systemctl enable" in script and "setsid" not in script


def test_a_stop_signal_during_startup_ends_the_worker():
    """As process 1 Python ignores SIGTERM until its handler is installed, so an early stop was
    lost and the worker went on taking jobs. Docker's init as process 1 lets it end the worker."""
    assert re.search(r"^    init: true$", _compose_service("openmontage-worker"), re.M)


def test_the_scaler_image_has_the_docker_cli():
    assert "openmontage_worker/scaler.Dockerfile" in _compose_service("worker-scaler")
    image = (ROOT_DIR / "openmontage_worker" / "scaler.Dockerfile").read_text(encoding="utf-8")
    assert "/usr/local/bin/docker" in image and "docker-compose" in image
