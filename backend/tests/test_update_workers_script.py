"""`update-workers.sh` replaces the video workers one at a time, keeps each old worker until its
replacement is healthy, and can be cut off at any moment (D-109). Runs the real script on Linux
against a fake `docker` that keeps its containers in a file and follows the Docker and Compose
rules the script depends on."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
DEPLOYED = 4_000_000_000  # when the new image was asked for; later than any real clock

pytestmark = pytest.mark.skipif(os.name == "nt", reason="runs a Linux server script")

FAKE_DOCKER = r"""#!/usr/bin/env python3
import datetime, json, os, sys
path = os.environ["FAKE_STATE"]
state = json.load(open(path))
args = sys.argv[1:]
boxes = state["containers"]

def save(code=0):
    json.dump(state, open(path, "w"))
    sys.exit(code)

def log(event):
    state["log"].append([event, sum(b["state"] == "running" for b in boxes)])
    if state.get("cut_after") == len(state["log"]):
        # The server goes down here: the script dies with it.
        state["cut_after"] = None
        json.dump(state, open(path, "w"))
        os.killpg(0, 9)

def named():
    found = [b for b in boxes if b["id"] in args]
    if not found:
        save(1)
    return found

if args[0] in state.get("broken", []):
    save(1)
elif args[0] == "ps":
    wanted = [a.split("=", 1)[1] for a in args if a.startswith("status=")]
    assert "label=com.docker.compose.service=openmontage-worker" in args
    assert "label=com.docker.compose.project=frameforge" in args
    print("\n".join(b["id"] for b in boxes if not wanted or b["state"] in wanted))
elif args[0] == "inspect":
    for b in named():
        made = datetime.datetime.fromtimestamp(b["created"], datetime.timezone.utc)
        when = state.get("date") or made.strftime("%Y-%m-%dT%H:%M:%S.123456789Z")
        print(when, b["id"], b["state"], b.get("health", "none"))
elif args[0] == "stop":
    assert args[1:3] == ["-t", "14400"], args
    for b in named():
        if b["state"] != "created":
            b["state"] = "exited"
        log("stop " + b["id"])
elif args[0] == "start":
    for b in named():
        bad = b["id"].startswith("new") and state.get("bad_image")
        if bad == "cannot start":
            save(1)
        b["state"] = "restarting" if bad == "crashes" else "running"
        if b["id"].startswith("new"):
            b["health"] = "starting" if bad else "healthy"
        log("start " + b["id"])
elif args[0] == "rm":
    for b in named():
        assert b["state"] not in ("running", "restarting"), "removed a running worker"
        boxes.remove(b)
        log("rm " + b["id"])
elif args[0] == "logs":
    print("the reason it does not start")
elif args[0] == "compose" and "build" in args:
    log("build")
    save(1 if state.get("build_fails") else 0)
elif args[0] == "compose":
    assert "up" in args and args[-1] == "openmontage-worker", args
    for flag in ("--no-start", "--no-recreate", "--no-build", "--no-deps"):
        assert flag in args, args
    if state.get("up_fails"):
        save(1)
    count = int(args[args.index("--scale") + 1].split("=")[1])
    assert len(boxes) <= count, "Compose would remove a worker"
    while len(boxes) < count:
        state["made"] += 1
        made = state.get("now", 4_000_000_100)
        boxes.append({"id": f"new{state['made']}", "created": made, "state": "created"})
        log(f"create new{state['made']}")
else:
    raise SystemExit(f"unexpected docker {args}")
save()
"""


class Server:
    def __init__(self, tmp_path: Path) -> None:
        self.state_file = tmp_path / "state.json"
        self.bin = tmp_path / "bin"
        self.bin.mkdir()
        self.dir = tmp_path / "frameforge"
        self.dir.mkdir()
        self.deployed = self.dir / "workers-deployed"
        self.deployed.touch()
        os.utime(self.deployed, (DEPLOYED, DEPLOYED))
        for name, body in (("docker", FAKE_DOCKER), ("sleep", "#!/bin/sh\n")):
            (self.bin / name).write_text(body)
            (self.bin / name).chmod(0o755)
        self.env = {
            **os.environ,
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "FAKE_STATE": str(self.state_file),
            "WORKERS_LOCK": str(tmp_path / "lock"),
            "WORKERS_STATE": str(self.dir),
        }

    def has(self, *containers: tuple[str, int, str], **extra) -> None:
        boxes = [{"id": i, "created": DEPLOYED + age, "state": s} for i, age, s in containers]
        self.state_file.write_text(json.dumps({"containers": boxes, "log": [], "made": 0, **extra}))

    def change(self, **values) -> None:
        self.state_file.write_text(json.dumps({**self.state, **values}))

    def run(self) -> int:
        script = ["bash", str(ROOT_DIR / "update-workers.sh")]
        done = subprocess.run(
            script, env=self.env, timeout=30, start_new_session=True, capture_output=True, text=True
        )
        self.output = done.stdout + done.stderr
        return done.returncode

    @property
    def state(self) -> dict:
        return json.loads(self.state_file.read_text())

    @property
    def workers(self) -> dict[str, str]:
        return {b["id"]: b["state"] for b in self.state["containers"]}

    @property
    def events(self) -> list[str]:
        return [event for event, _ in self.state["log"]]


@pytest.fixture
def server(tmp_path) -> Server:
    return Server(tmp_path)


NEW_PAIR = {"new1": "running", "new2": "running"}
OLD_PAIR = (("b", -50, "running"), ("a", -90, "running"))


# ---- a normal deploy ----------------------------------------------------------------------------


def test_an_old_worker_is_removed_only_after_its_replacement_is_healthy(server):
    server.has(*OLD_PAIR)
    assert server.run() == 0, server.output
    assert server.events == [
        "create new1",  # a replacement that cannot be made stops the deploy before any worker
        "stop a",
        "start new1",
        "rm a",
        "create new2",
        "stop b",
        "start new2",
        "rm b",
    ]
    assert min(running for _, running in server.state["log"]) == 1  # one short, never two
    assert server.workers == NEW_PAIR
    assert "up to date" in server.output


def test_running_it_again_leaves_the_new_workers_alone(server):
    server.has(*OLD_PAIR)
    assert server.run() == 0
    before = server.events
    assert server.run() == 0, server.output
    assert server.events == before


def test_an_empty_server_gets_one_worker(server):
    server.has()
    assert server.run() == 0, server.output
    assert server.workers == {"new1": "running"}


def test_without_a_recorded_deploy_no_worker_is_replaced(server):
    server.deployed.unlink()
    server.has(("a", -90, "running"))
    assert server.run() == 0, server.output
    assert server.workers == {"a": "running"} and server.events == []


# ---- a new version that does not work -----------------------------------------------------------


@pytest.mark.parametrize("problem", ["crashes", "never ready", "cannot start"])
def test_a_broken_new_version_is_rolled_back_and_the_other_workers_are_not_touched(server, problem):
    server.has(*OLD_PAIR, bad_image=problem)
    assert server.run() == 3
    assert server.workers == {"a": "running", "b": "running"}
    assert "stop b" not in server.events
    assert "FAILED" in server.output and "up to date" not in server.output
    assert "the reason it does not start" in server.output
    # A reboot does not try the same version again, and still does not call it a success.
    before = server.events
    assert server.run() == 3
    assert server.events == before and "FAILED" in server.output


def test_the_deploy_after_a_rolled_back_one_replaces_the_workers(server):
    server.has(*OLD_PAIR, bad_image="crashes")
    assert server.run() == 3
    server.change(bad_image=None)
    later = (server.dir / "workers-rolled-back").stat().st_mtime + 1
    os.utime(server.deployed, (later, later))
    boxes = server.state
    boxes["containers"] = [{**b, "created": DEPLOYED} for b in boxes["containers"]]
    server.state_file.write_text(json.dumps(boxes))
    # The fake dates its new containers after this deploy.
    assert server.run() == 0, server.output
    assert sorted(server.workers.values()) == ["running", "running"]
    assert not {"a", "b"} & set(server.workers)


def test_an_unhealthy_worker_with_no_old_one_to_go_back_to_is_kept_and_tried_again(server):
    """For example the database is not up yet at boot. The service runs the script again."""
    server.has(bad_image="never ready")
    assert server.run() == 1
    assert server.workers == {"new1": "running"} and "FAILED" in server.output


# ---- cut off by a reboot, a failure or a newer deploy -------------------------------------------


@pytest.mark.parametrize("step", range(1, 9))
def test_a_deploy_cut_off_after_any_step_is_finished_by_the_next_run(server, step):
    """Also the size of the pool is kept: two workers before, two after."""
    server.has(*OLD_PAIR, cut_after=step)
    assert server.run() == -9
    assert len(server.workers) >= 2  # nothing removed that had no replacement
    assert server.run() == 0, server.output
    assert server.workers == NEW_PAIR


@pytest.mark.parametrize("step", range(1, 9))
def test_a_newer_deploy_takes_over_after_any_step(server, step):
    server.has(*OLD_PAIR, cut_after=step)
    assert server.run() == -9
    first = set(server.workers)
    os.utime(server.deployed, (DEPLOYED + 200, DEPLOYED + 200))
    server.change(now=DEPLOYED + 300)
    assert server.run() == 0, server.output
    assert list(server.workers.values()) == ["running", "running"]
    assert not first & set(server.workers)  # none with the image of the first deploy


def test_after_a_reboot_no_old_worker_is_stopped_before_the_new_one_is_healthy_again(server):
    server.has(("new1", 50, "running"), ("b", -50, "running"), ("new2", 60, "created"))
    boxes = server.state["containers"]
    boxes[0]["health"] = "starting"  # and it stays that way
    server.change(containers=boxes)
    (server.dir / "workers-count").write_text("2")
    assert server.run() == 1
    assert server.events == [] and "FAILED" in server.output


@pytest.mark.parametrize("step", range(1, 7))
def test_a_rollback_cut_off_after_any_step_still_ends_with_the_old_workers(server, step):
    server.has(*OLD_PAIR, bad_image="crashes", cut_after=step)
    assert server.run() == -9
    assert server.run() == 3, server.output
    assert server.workers == {"a": "running", "b": "running"}


def test_a_deploy_cut_off_while_building_is_built_and_finished_by_the_next_run(server):
    server.has(("a", 1_000_000_100 - DEPLOYED, "running"))
    (server.dir / "workers-pending").touch()
    os.utime(server.deployed, (1_000_000_000, 1_000_000_000))  # the deploy before
    assert server.run() == 0, server.output
    assert server.events[0] == "build"
    assert server.workers == {"new1": "running"}
    assert not (server.dir / "workers-pending").exists()


def test_a_build_that_fails_leaves_the_workers_alone_and_is_reported(server):
    server.has(("a", 60, "running"), build_fails=True)
    (server.dir / "workers-pending").touch()
    assert server.run() == 3
    assert server.workers == {"a": "running"} and "FAILED" in server.output
    assert (server.dir / "workers-pending").exists()


# ---- a docker command that fails ----------------------------------------------------------------


@pytest.mark.parametrize("command", ["ps", "inspect", "stop", "rm"])
def test_a_failed_docker_command_is_never_a_success(server, command):
    server.has(*OLD_PAIR, broken=[command])
    assert server.run() == 1, server.output
    assert "up to date" not in server.output
    assert {"a", "b"} <= set(server.workers)
    server.change(broken=[])
    assert server.run() == 0, server.output  # the service runs it again
    assert server.workers == NEW_PAIR


def test_a_replacement_that_cannot_be_made_stops_no_worker(server):
    server.has(*OLD_PAIR, up_fails=True)
    assert server.run() == 1
    assert server.workers == {"a": "running", "b": "running"} and server.events == []


def test_a_creation_date_that_cannot_be_read_is_a_failure(server):
    server.has(("a", -90, "running"), date="garbage")
    assert server.run() == 1
    assert server.workers == {"a": "running"} and "up to date" not in server.output
