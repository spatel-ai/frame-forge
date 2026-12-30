"""Threshold autoscaler for `openmontage-worker` containers. Not supported on a server yet: see
the open points in docs/DEPLOY.md (D-109).

Keeps at least `YT_MIN_WORKERS` containers warm, scales up to `YT_MAX_WORKERS` when
queued + active jobs grow, and leaves overflow jobs safely in the PostgreSQL queue.
Only excess idle workers past `scale_down_idle_seconds` are stopped, by name: a container
holding a job is never chosen (D-109). A worker that claims a job just as it is stopped
finishes it first; Docker waits `DRAIN_SECONDS` before killing it.
"""

from __future__ import annotations

import logging
import subprocess
import time
from collections.abc import Collection
from dataclasses import dataclass
from typing import Protocol

log = logging.getLogger("openmontage_scaler")

# How long a stopped worker may take to finish its video before Docker kills it: longer than the
# longest job (a Standard edit's limits add up to about 3.2 hours, plus its voice). Keep equal to
# `stop_grace_period` in docker-compose.server.yml and DRAIN_SECONDS in update-workers.sh.
DRAIN_SECONDS = 14400


def worker_host(worker_id: str | None) -> str | None:
    """The host name in a standalone worker's id (`om-<host>-<pid>-<random>`). In a container that
    is the first 12 characters of the container id. None for the backend's own worker."""
    if not worker_id or not worker_id.startswith("om-"):
        return None
    return worker_id.removeprefix("om-").rsplit("-", 2)[0]


def desired_worker_count(
    *,
    queued_jobs: int,
    active_jobs: int,
    min_workers: int,
    max_workers: int,
    max_concurrent_per_worker: int = 1,
) -> int:
    """Compute bounded target worker container count for current queue depth."""
    total_demand = max(0, queued_jobs) + max(0, active_jobs)
    needed = (total_demand + max_concurrent_per_worker - 1) // max(1, max_concurrent_per_worker)
    return max(min_workers, min(max_workers, needed))


@dataclass(frozen=True)
class ScaleDecision:
    desired: int
    current: int
    action: str  # "noop" | "scale_up" | "scale_down" | "cooldown"
    queued_jobs: int
    active_jobs: int


class ContainerBackend(Protocol):
    def current_workers(self) -> list[str]:
        """Ids of the running worker containers that have not been told to stop."""
        ...

    def draining(self) -> int:
        """How many workers were told to stop and may still be finishing a video."""
        ...

    def scale_to(self, count: int) -> None:
        """Start workers until `count` are running. Never stops one."""
        ...

    def stop(self, container_ids: list[str]) -> None:
        """Tell these workers to stop. Returns at once; they finish their video first."""
        ...


class DockerComposeBackend:
    """Adds `openmontage-worker` containers with Compose and stops idle ones by container id."""

    def __init__(
        self,
        *,
        compose_file: str = "docker-compose.server.yml",
        env_file: str | None = None,
        service_name: str = "openmontage-worker",
        project_dir: str = ".",
    ) -> None:
        self.compose_file = compose_file
        self.env_file = env_file
        self.service_name = service_name
        self.project_dir = project_dir
        self._stopping: dict[str, subprocess.Popen[bytes]] = {}

    def _base_cmd(self) -> list[str]:
        cmd = ["docker", "compose"]
        if self.env_file:
            cmd.extend(["--env-file", self.env_file])
        cmd.extend(["-f", self.compose_file])
        return cmd

    def current_workers(self) -> list[str]:
        self._reap()
        res = subprocess.run(
            [*self._base_cmd(), "ps", "-q", self.service_name],
            cwd=self.project_dir,
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if res.returncode != 0:
            raise RuntimeError(f"docker compose ps failed: {res.stderr.strip()}")
        ids = [line.strip() for line in res.stdout.splitlines() if line.strip()]
        return [i for i in ids if i not in self._stopping]

    def draining(self) -> int:
        self._reap()
        return len(self._stopping)

    def _reap(self) -> None:
        for container_id, proc in list(self._stopping.items()):
            if proc.poll() is None:
                continue
            del self._stopping[container_id]
            if proc.returncode:
                log.warning("Could not stop worker %s (%s)", container_id[:12], proc.returncode)
            else:
                log.info("Worker %s finished and was removed", container_id[:12])

    def stop(self, container_ids: list[str]) -> None:
        for container_id in container_ids:
            if container_id in self._stopping:
                continue
            # In the background: `docker stop` returns only when the worker has finished. The
            # container is removed so that a later scale-up cannot start its old image again.
            self._stopping[container_id] = subprocess.Popen(
                [
                    "sh",
                    "-c",
                    'docker stop -t "$1" "$2" && docker rm "$2"',
                    "sh",
                    str(DRAIN_SECONDS),
                    container_id,
                ],
                stdout=subprocess.DEVNULL,
            )

    def scale_to(self, count: int) -> None:
        # Compose also counts the workers that are still finishing. --no-recreate: after a deploy
        # a plain `up` would replace running workers, busy ones too.
        total = count + self.draining()
        res = subprocess.run(
            [
                *self._base_cmd(),
                "up",
                "-d",
                "--no-build",
                "--no-deps",
                "--no-recreate",
                "-t",
                str(DRAIN_SECONDS),
                "--scale",
                f"{self.service_name}={total}",
                self.service_name,
            ],
            cwd=self.project_dir,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if res.returncode != 0:
            raise RuntimeError(f"docker compose scale failed: {res.stderr.strip()}")


class ThresholdScaler:
    """Applies `MIN <= workers <= MAX` threshold scaling with idle scale-down cooldown."""

    def __init__(
        self,
        backend: ContainerBackend,
        *,
        min_workers: int,
        max_workers: int,
        max_concurrent_per_worker: int = 1,
        scale_down_idle_seconds: int = 300,
    ) -> None:
        self.backend = backend
        self.min_workers = min_workers
        self.max_workers = max_workers
        self.max_concurrent_per_worker = max_concurrent_per_worker
        self.scale_down_idle_seconds = scale_down_idle_seconds
        self._idle_since: float | None = None

    def reconcile(
        self,
        *,
        queued_jobs: int,
        active_jobs: int,
        busy_hosts: Collection[str] = (),
        now: float | None = None,
    ) -> ScaleDecision:
        """One step. `busy_hosts` are the host names of the workers holding a job."""
        ts = time.monotonic() if now is None else now
        workers = self.backend.current_workers()
        current = len(workers)
        desired = desired_worker_count(
            queued_jobs=queued_jobs,
            active_jobs=active_jobs,
            min_workers=self.min_workers,
            max_workers=self.max_workers,
            max_concurrent_per_worker=self.max_concurrent_per_worker,
        )
        # Never scale below the number of containers still holding active jobs.
        safe_target = max(desired, min(self.max_workers, active_jobs))

        if safe_target > current:
            self._idle_since = None
            # Workers still finishing a video use the server too, so they count towards MAX.
            safe_target = min(safe_target, self.max_workers - self.backend.draining())
            if safe_target <= current:
                return ScaleDecision(current, current, "noop", queued_jobs, active_jobs)
            self.backend.scale_to(safe_target)
            log.info(
                "Scaled openmontage-worker UP %d -> %d (queued=%d, active=%d, max=%d)",
                current,
                safe_target,
                queued_jobs,
                active_jobs,
                self.max_workers,
            )
            return ScaleDecision(safe_target, current, "scale_up", queued_jobs, active_jobs)

        if safe_target < current:
            if self._idle_since is None:
                self._idle_since = ts
                return ScaleDecision(safe_target, current, "cooldown", queued_jobs, active_jobs)
            if ts - self._idle_since < self.scale_down_idle_seconds:
                return ScaleDecision(safe_target, current, "cooldown", queued_jobs, active_jobs)
            idle = [w for w in workers if not any(w.startswith(host) for host in busy_hosts)]
            surplus = idle[::-1][: current - safe_target]
            if not surplus:  # every worker is busy; try again on the next step
                return ScaleDecision(safe_target, current, "cooldown", queued_jobs, active_jobs)
            self._idle_since = None
            self.backend.stop(surplus)
            left = current - len(surplus)
            log.info(
                "Scaled openmontage-worker DOWN %d -> %d after %ds idle",
                current,
                left,
                self.scale_down_idle_seconds,
            )
            return ScaleDecision(left, current, "scale_down", queued_jobs, active_jobs)

        self._idle_since = None
        return ScaleDecision(safe_target, current, "noop", queued_jobs, active_jobs)
