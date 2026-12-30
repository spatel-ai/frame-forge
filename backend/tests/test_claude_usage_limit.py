"""D-114: a Claude usage limit is told apart from every other failure, in both CLI copies."""

from __future__ import annotations

import json
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import openmontage_worker.claude_agent as worker_agent  # noqa: E402
import openmontage_worker.claude_cli as worker_cli  # noqa: E402
import openmontage_worker.live_process as worker_live  # noqa: E402

import app.core.live_process as backend_live  # noqa: E402
import app.scripts.claude_cli as backend_cli  # noqa: E402
from app.core.config import CLAUDE_MODEL, CLAUDE_PLANNER_MODEL  # noqa: E402
from app.core.live_process import LiveResult  # noqa: E402

RESETS_AT = 1798747200
LIMIT = "You've reached your Fable limit. Switch to another model to continue."


def _event(status: str) -> dict:
    # As printed by Claude Code 2.1.296 on 2026-12-30, shortened.
    info = {"status": status, "resetsAt": RESETS_AT, "rateLimitType": "seven_day_overage_included"}
    return {"type": "rate_limit_event", "rate_limit_info": info}


def _call(cli, monkeypatch, *events: dict):
    result = {
        "type": "result",
        "is_error": True,
        "api_error": "model_requires_usage_credits",
        "result": LIMIT,
    }
    out = "\n".join(json.dumps(e) for e in (*events, result))
    monkeypatch.setattr(cli, "run_live", lambda *a, **k: LiveResult(1, out, "", 1.0))
    return cli.run_claude_print(
        cli="claude", model="m", system_prompt="s", user_prompt="u", timeout_seconds=5
    )


@pytest.mark.parametrize("cli", [backend_cli, worker_cli])
def test_a_refusal_by_the_limit_says_when_it_resets(cli, monkeypatch):
    with pytest.raises(cli.ClaudeLimitError, match="reached your Fable limit") as refused:
        _call(cli, monkeypatch, _event("allowed"), _event("rejected"))
    assert refused.value.resets_at == datetime.fromtimestamp(RESETS_AT, timezone.utc)


@pytest.mark.parametrize("cli", [backend_cli, worker_cli])
@pytest.mark.parametrize("events", [[], [_event("allowed")], [{"type": "rate_limit_event"}]])
def test_any_other_failure_is_an_ordinary_error(cli, monkeypatch, events):
    with pytest.raises(cli.ClaudeCliError) as failed:
        _call(cli, monkeypatch, *events)
    assert not isinstance(failed.value, cli.ClaudeLimitError)


def _models(module, monkeypatch, refused: dict[str, int], *, first: tuple[dict, ...] = ()) -> list:
    """Claude refuses the models in `refused` until the given time; the others answer."""
    asked: list[str] = []

    def fake(args, **kwargs):
        model = args[args.index("--model") + 1]
        asked.append(model)
        if model in refused:
            limit = _event("rejected")
            limit["rate_limit_info"]["resetsAt"] = refused[model]
            events = [*first, limit, {"type": "result", "is_error": True, "result": LIMIT}]
        else:
            events = [{"type": "result", "result": "done", "modelUsage": {model: {}}}]
        lines = [json.dumps(e) for e in events]
        for line in lines:
            kwargs["on_stdout_line"](line)
        return LiveResult(1 if model in refused else 0, "\n".join(lines), "", 1.0)

    monkeypatch.setattr(module, "run_live", fake)
    return asked


def _print(cli, model: str):
    return cli.run_claude_print(
        cli="claude", model=model, system_prompt="s", user_prompt="u", timeout_seconds=5
    )


@pytest.mark.parametrize("cli", [backend_cli, worker_cli])
def test_opus_does_the_call_while_fable_is_at_its_limit(cli, monkeypatch):
    """D-116: and Fable is asked first again every time, so it returns after its reset."""
    asked = _models(cli, monkeypatch, {CLAUDE_MODEL: RESETS_AT})
    assert _print(cli, CLAUDE_MODEL).model == CLAUDE_PLANNER_MODEL
    assert asked == [CLAUDE_MODEL, CLAUDE_PLANNER_MODEL]

    asked = _models(cli, monkeypatch, {})
    assert _print(cli, CLAUDE_MODEL).model == CLAUDE_MODEL
    assert asked == [CLAUDE_MODEL]


@pytest.mark.parametrize("cli", [backend_cli, worker_cli])
def test_when_both_are_at_their_limit_the_sooner_reset_counts(cli, monkeypatch):
    sooner = RESETS_AT - 5000
    _models(cli, monkeypatch, {CLAUDE_MODEL: RESETS_AT, CLAUDE_PLANNER_MODEL: sooner})
    with pytest.raises(cli.ClaudeLimitError) as refused:
        _print(cli, CLAUDE_MODEL)
    assert refused.value.resets_at == datetime.fromtimestamp(sooner, timezone.utc)


@pytest.mark.parametrize("cli", [backend_cli, worker_cli])
def test_opus_at_its_limit_is_not_replaced(cli, monkeypatch):
    asked = _models(cli, monkeypatch, {CLAUDE_PLANNER_MODEL: RESETS_AT})
    with pytest.raises(cli.ClaudeLimitError):
        _print(cli, CLAUDE_PLANNER_MODEL)
    assert asked == [CLAUDE_PLANNER_MODEL]


def _agent(tmp_path):
    return worker_agent.run_claude_agent(
        cli="claude", model=CLAUDE_MODEL, prompt="p", cwd=tmp_path, timeout_seconds=5
    )


def test_the_agent_starts_with_opus_when_fable_is_at_its_limit(monkeypatch, tmp_path):
    asked = _models(worker_agent, monkeypatch, {CLAUDE_MODEL: RESETS_AT})
    assert _agent(tmp_path).model == CLAUDE_PLANNER_MODEL
    assert asked == [CLAUDE_MODEL, CLAUDE_PLANNER_MODEL]


def test_an_agent_stopped_in_the_middle_is_not_started_again(monkeypatch, tmp_path):
    step = {"type": "assistant", "message": {"content": []}}
    asked = _models(worker_agent, monkeypatch, {CLAUDE_MODEL: RESETS_AT}, first=(step,))
    with pytest.raises(worker_cli.ClaudeCliError):
        _agent(tmp_path)
    assert asked == [CLAUDE_MODEL]


@pytest.mark.parametrize("live", [backend_live, worker_live])
def test_a_running_process_is_killed_when_it_is_not_needed_any_more(live):
    stop = threading.Event()
    threading.Timer(0.5, stop.set).start()
    args = [sys.executable, "-c", "import time; time.sleep(30)"]
    started = time.monotonic()
    for _ in range(2):  # the second one is not even started
        with pytest.raises(live.ProcessStopped):
            live.run_live(args, label="t", logger=backend_cli.log, timeout_seconds=30, stop=stop)
    assert time.monotonic() - started < 10


@pytest.mark.skipif(sys.platform != "win32", reason="npm's claude.cmd exists only on Windows")
@pytest.mark.parametrize("live", [backend_live, worker_live])
def test_the_program_behind_a_cmd_file_is_killed_too(live, tmp_path):
    started, late = tmp_path / "started", tmp_path / "late"
    (tmp_path / "work.py").write_text(
        "import sys, time\nopen(sys.argv[1], 'w').close()\ntime.sleep(3)\n"
        "open(sys.argv[2], 'w').close()\n"
    )
    shim = tmp_path / "claude.cmd"
    shim.write_text(f'@"{sys.executable}" "%~dp0work.py" "{started}" "{late}"\n')
    stop = threading.Event()

    def stop_once_it_runs() -> None:
        while not started.exists():
            time.sleep(0.05)
        stop.set()

    threading.Thread(target=stop_once_it_runs, daemon=True).start()
    with pytest.raises(live.ProcessStopped):
        live.run_live([str(shim)], label="t", logger=backend_cli.log, timeout_seconds=20, stop=stop)
    time.sleep(3.5)
    assert started.exists() and not late.exists()
