"""`server.sh` runs one deploy at a time and always with its newest version (D-109). Runs the real
script on Linux; every program that would change the machine is replaced by one that only writes
down how it was called."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.skipif(
    os.name == "nt" or os.geteuid() == 0, reason="runs a Linux server script as a normal user"
)

FAKES = {
    "sudo": """case "$1" in
 docker) exec "$@";;
 tee) cat > "$OUT/$(basename "$2")"; echo "$RUN tee $2" >> "$OUT/calls";;
 *) echo "$RUN $*" >> "$OUT/calls";;
esac""",
    "docker": """echo "$RUN docker $*" >> "$OUT/calls"
case " $* " in
 *" build openmontage-worker "*) sleep 0.5; exit "${BUILD_EXIT:-0}";;
esac""",
    # The pull brings the newest server.sh, as git does: a new file under the same name.
    "git": """echo "$RUN git $*" >> "$OUT/calls"
case " $* " in
 *" pull "*) cp "$NEWEST" "$APP_DIR/new"; mv "$APP_DIR/new" "$APP_DIR/server.sh";;
esac""",
    "curl": "exit 0",
    "swapon": "echo /swapfile",
}


class Machine:
    def __init__(self, tmp_path: Path) -> None:
        self.out = tmp_path / "out"
        self.app = tmp_path / "frameforge"
        fakes = tmp_path / "bin"
        for folder in (self.out, fakes, self.app / ".git", self.app / "backend"):
            folder.mkdir(parents=True)
        for name, body in FAKES.items():
            (fakes / name).write_text(f"#!/bin/bash\n{body}\n")
            (fakes / name).chmod(0o755)
        self.newest = (ROOT_DIR / "server.sh").read_text(encoding="utf-8")
        (tmp_path / "newest.sh").write_text(self.newest)
        (self.app / "server.sh").write_text(self.newest)
        (self.app / "docker-compose.server.yml").touch()
        (self.app / "server.env").write_text("API_DOMAIN=x\nPOSTGRES_PASSWORD=x\n")
        names = ("ENV", "PROVIDER", "PAYMENTS", "APP_URL", "ALLOWED_ORIGINS")
        (self.app / "backend" / ".env").write_text("".join(f"AVATAR_{n}=x\n" for n in names))
        self.env = {
            **os.environ,
            "PATH": f"{fakes}:{os.environ['PATH']}",
            "OUT": str(self.out),
            "APP_DIR": str(self.app),
            "NEWEST": str(tmp_path / "newest.sh"),
            "RUN": "1",
        }

    def start(self, **env) -> subprocess.Popen:
        return subprocess.Popen(
            ["bash", str(self.app / "server.sh"), "api.example.com", "https://example.com/x.git"],
            env={**self.env, **env},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

    @property
    def calls(self) -> list[str]:
        return (self.out / "calls").read_text().splitlines()

    def place(self, part: str) -> int:
        found = [n for n, call in enumerate(self.calls) if part in call]
        assert found, (part, self.calls)
        return found[0]


@pytest.fixture
def machine(tmp_path) -> Machine:
    return Machine(tmp_path)


def test_the_version_that_was_just_pulled_does_the_deploy(machine):
    """bash goes on reading the old file after git replaced it, so without this a new way to deploy
    is first used one deploy too late."""
    old = machine.newest.replace("DONE. The API", "OLD VERSION. The API")
    assert old != machine.newest
    (machine.app / "server.sh").write_text(old)
    run = machine.start()
    output, _ = run.communicate(timeout=30)
    assert run.returncode == 0, output
    assert "DONE. The API" in output and "OLD VERSION" not in output
    assert sum(" pull " in call for call in machine.calls) == 1


def test_a_deploy_is_recorded_so_that_a_cut_off_one_can_be_finished(machine):
    run = machine.start()
    output, _ = run.communicate(timeout=30)
    assert run.returncode == 0, output
    steps = [
        "up -d --build db backend caddy",
        "systemctl enable --quiet frameforge-workers",
        "touch /var/lib/frameforge/workers-pending",
        "build openmontage-worker",
        "touch /var/lib/frameforge/workers-deployed",
        "rm -f /var/lib/frameforge/workers-pending",
        "systemctl restart --no-block frameforge-workers",
    ]
    places = [machine.place(step) for step in steps]
    assert places == sorted(places)


def test_a_worker_build_that_fails_replaces_nothing_and_is_not_done(machine):
    run = machine.start(BUILD_EXIT="1")
    output, _ = run.communicate(timeout=30)
    assert run.returncode != 0 and "DONE" not in output
    assert "workers were not changed" in output
    calls = "\n".join(machine.calls)
    assert "workers-deployed" not in calls and "systemctl restart" not in calls
    # The old version goes on; the service must not build the broken one again at the next boot.
    assert "rm -f /var/lib/frameforge/workers-pending" in calls


def test_a_second_deploy_waits_for_the_first(machine):
    runs = [machine.start(RUN="1"), machine.start(RUN="2")]
    for run in runs:
        output, _ = run.communicate(timeout=60)
        assert run.returncode == 0, output
    order = [call.split()[0] for call in machine.calls]
    assert sorted(set(order)) == ["1", "2"]
    assert order == sorted(order, key=order.index), order  # all of one, then all of the other
