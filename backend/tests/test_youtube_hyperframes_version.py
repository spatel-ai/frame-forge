"""The worker renders with one HyperFrames version, the one the image was built with (D-110).

OpenMontage and the agent run plain `npx hyperframes`, which downloads the newest release unless a
global copy exists. So the image installs one exact version globally, and the worker logs it.
"""

from __future__ import annotations

import logging
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT_DIR))

from openmontage_worker import worker as worker_module  # noqa: E402

DOCKERFILE = ROOT_DIR / "openmontage_worker" / "Dockerfile"
CHECK = 'RUN test "$(npx --offline hyperframes --version)" = "$HYPERFRAMES_VERSION"'


def _steps() -> list[tuple[str, str]]:
    """(user, instruction) for each instruction of the worker image, continued lines joined."""
    source = DOCKERFILE.read_text(encoding="utf-8")
    lines = [line for line in source.splitlines() if not line.lstrip().startswith("#")]
    user, steps = "root", []
    for step in re.sub(r"\\\n\s*", " ", "\n".join(lines)).splitlines():
        if step.startswith("USER "):
            user = step.split()[1]
        elif step.strip():
            steps.append((user, step.strip()))
    return steps


def test_the_image_installs_one_exact_version_globally_as_root():
    """Root owns it, so neither the worker nor the agent can replace it."""
    steps = _steps()
    assert ("root", "ARG HYPERFRAMES_VERSION=0.10.46") in steps
    installs = [(user, step) for user, step in steps if "hyperframes@" in step]
    assert len(installs) == 1, installs
    user, step = installs[0]
    assert user == "root"
    assert re.search(r'npm install -g [^&]*"hyperframes@\$HYPERFRAMES_VERSION"', step)


@pytest.mark.parametrize("user", ["agent", "worker"])
def test_the_build_fails_if_plain_npx_does_not_run_that_version(user):
    steps = _steps()
    install = next(i for i, (_, step) in enumerate(steps) if "hyperframes@" in step)
    assert (user, CHECK) in steps[install:]


def _npx(monkeypatch, result):
    calls = []

    def run(args, **kwargs):
        calls.append((args, kwargs))
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(worker_module.shutil, "which", lambda *_a, **_k: "/usr/bin/npx")
    monkeypatch.setattr(worker_module.subprocess, "run", run)
    return calls


def test_the_worker_logs_the_version_without_downloading_one(monkeypatch, caplog):
    calls = _npx(monkeypatch, subprocess.CompletedProcess([], 0, "0.10.46\n", ""))
    with caplog.at_level(logging.INFO, logger="openmontage_worker"):
        worker_module.log_hyperframes_version()
    assert "HyperFrames version: 0.10.46" in caplog.text
    args, kwargs = calls[0]
    assert args == ["/usr/bin/npx", "--offline", "hyperframes", "--version"]
    assert kwargs["timeout"] <= 60


@pytest.mark.parametrize(
    "result",
    [
        subprocess.CompletedProcess([], 1, "", "npm error code ENOTCACHED"),
        subprocess.CompletedProcess([], 0, "", ""),
        subprocess.TimeoutExpired("npx", 30),
        OSError("no npx"),
    ],
)
def test_an_unknown_version_is_a_warning_and_never_stops_the_worker(monkeypatch, caplog, result):
    _npx(monkeypatch, result)
    worker_module.log_hyperframes_version()
    assert [r.levelname for r in caplog.records] == ["WARNING"]
    assert "HyperFrames version: unknown" in caplog.text


def test_a_machine_without_npx_is_a_warning(monkeypatch, caplog):
    monkeypatch.setattr(worker_module.shutil, "which", lambda *_a, **_k: None)
    worker_module.log_hyperframes_version()
    assert "HyperFrames version: unknown" in caplog.text


def test_the_worker_logs_the_version_before_it_takes_a_job(monkeypatch):
    order = []

    class Worker:
        def __init__(self, settings, *, long_only=False):
            pass

        def request_stop(self):
            pass

        def run_forever(self):
            order.append("jobs")

    monkeypatch.setattr(worker_module, "StandaloneWorker", Worker)
    monkeypatch.setattr(worker_module, "log_hyperframes_version", lambda: order.append("version"))
    monkeypatch.setattr(worker_module.signal, "signal", lambda *_a: None)
    monkeypatch.setattr(worker_module.logging, "basicConfig", lambda **_k: None)
    monkeypatch.setattr(worker_module.logging, "captureWarnings", lambda _on: None)
    assert worker_module.main([]) == 0
    assert order == ["version", "jobs"]
