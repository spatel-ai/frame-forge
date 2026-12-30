"""Claude via `claude -p` and the YouTube prompt scheduler (D-089).

A fake `claude` executable stands in for Claude Code: these tests make no network call and cost
nothing (D-021). They prove the arguments, stdin, isolation and error handling of the CLI call,
not the behaviour of the real model (that needs an approved live run, D-076).
"""

from __future__ import annotations

import json
import logging
import os
import stat
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text

from app.core.config import CLAUDE_MODEL, CLAUDE_PLANNER_MODEL, Settings
from app.providers import MockProvider
from app.scripts import claude_cli as claude_cli_mod
from app.scripts.claude_cli import (
    AUTONOMOUS_PREAMBLE,
    ClaudeCliError,
    resolve_claude_cli,
    run_claude_print,
)
from app.scripts.generator import (
    ClaudeCliScriptClient,
    MockScriptClient,
    ScriptGenerationError,
    build_script_client,
    is_live_claude_client,
)
from app.wallet import ledger
from app.youtube.scheduler import YouTubeScheduler, next_slot_after
from app.youtube.schemas import CreateYouTubeScheduleIn
from app.youtube.service import YouTubeService

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from openmontage_worker import agent_render as worker_agent_render  # noqa: E402
from openmontage_worker import atelier as worker_atelier  # noqa: E402
from openmontage_worker.config import WorkerSettings  # noqa: E402

# Every way Claude Code could bill an API account instead of the subscription.
_PAID_ENV = {
    "ANTHROPIC_API_KEY": "sk-test-key",
    "ANTHROPIC_AUTH_TOKEN": "bearer-test",
    "ANTHROPIC_BASE_URL": "https://gateway.example",
    "CLAUDE_CODE_USE_BEDROCK": "1",
    "CLAUDE_CODE_USE_VERTEX": "1",
    "CLAUDE_CODE_USE_FOUNDRY": "1",
}

_FAKE_CLAUDE = """#!{python}
import json, os, sys, time
mode = os.environ.get("FAKE_CLAUDE_MODE", "ok")
args = sys.argv[1:]
prompt = sys.stdin.read()
sys_file = args[args.index("--system-prompt-file") + 1]
record = {{
    "args": args,
    "stdin": prompt,
    "cwd": os.getcwd(),
    "system": open(sys_file, encoding="utf-8").read(),
    "has_key": os.environ.get("ANTHROPIC_API_KEY") == "sk-test-key",
    "has_token": bool(os.environ.get("CLAUDE_CODE_OAUTH_TOKEN")),
    "paid_env": sorted(k for k in {paid_keys!r} if os.environ.get(k)),
}}
with open(os.environ["FAKE_CLAUDE_LOG"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps(record) + "\\n")
if mode == "sleep":
    time.sleep(5)
if mode == "not_logged_in":
    print(json.dumps({{"type": "result", "subtype": "success", "is_error": True,
        "api_error": "no_credential", "result": "Not logged in · Please run /login",
        "usage": {{}}, "total_cost_usd": 0}}))
    sys.exit(1)
if mode == "garbage":
    print("segfault-ish noise", file=sys.stderr)
    sys.exit(2)
reply = os.environ.get("FAKE_CLAUDE_REPLY", "hello from fake claude")
# Same line-by-line shape as `--output-format stream-json --verbose --include-partial-messages`.
print(json.dumps({{"type": "system", "subtype": "init", "model": args[args.index("--model") + 1],
    "claude_code_version": "fake"}}), flush=True)
print("warning: fake slow network", file=sys.stderr, flush=True)
print(json.dumps({{"type": "stream_event", "event": {{"type": "content_block_delta",
    "delta": {{"type": "thinking_delta", "thinking": "SECRET-THOUGHT"}}}}}}), flush=True)
for i in range(0, len(reply), 5):
    print(json.dumps({{"type": "stream_event", "event": {{"type": "content_block_delta",
        "delta": {{"type": "text_delta", "text": reply[i:i + 5]}}}}}}), flush=True)
print(json.dumps({{"type": "result", "subtype": "success", "is_error": False,
    "result": reply, "total_cost_usd": 0.0042,
    "usage": {{"input_tokens": 11, "output_tokens": 22,
               "cache_creation_input_tokens": 3, "cache_read_input_tokens": 4}},
    "modelUsage": {{os.environ.get("FAKE_CLAUDE_ANSWER_MODEL",
                    args[args.index("--model") + 1]): {{}}}}}}))
"""


@pytest.fixture
def fake_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    exe = bin_dir / "claude"
    exe.write_text(
        _FAKE_CLAUDE.format(python=sys.executable, paid_keys=list(_PAID_ENV)), encoding="utf-8"
    )
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    log_file = tmp_path / "calls.jsonl"
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log_file))
    monkeypatch.delenv("FAKE_CLAUDE_MODE", raising=False)
    monkeypatch.delenv("FAKE_CLAUDE_ANSWER_MODEL", raising=False)

    def calls() -> list[dict[str, Any]]:
        if not log_file.exists():
            return []
        return [json.loads(line) for line in log_file.read_text("utf-8").splitlines()]

    return {"path": str(exe), "dir": str(bin_dir), "calls": calls}


# ---- The CLI call ---------------------------------------------------------------------------


def test_run_claude_print_sends_prompt_on_stdin_with_isolated_flags(fake_claude) -> None:
    """D-089: prompt on stdin, system prompt via file, no tools, one turn, clean empty cwd."""
    res = run_claude_print(
        cli=fake_claude["path"],
        model="claude-fable-5-2",
        system_prompt="SYSTEM: multi\nline ✓ prompt",
        user_prompt="Customer idea: héllo\nsecond line",
        timeout_seconds=30,
        extra_env={"ANTHROPIC_API_KEY": "sk-test-key"},
    )
    assert res.text == "hello from fake claude"
    assert res.model == "claude-fable-5-2"
    assert (res.input_tokens, res.output_tokens) == (11, 22)
    assert (res.cache_creation_input_tokens, res.cache_read_input_tokens) == (3, 4)
    assert res.cost_usd == pytest.approx(0.0042)

    (call,) = fake_claude["calls"]()
    args = call["args"]
    assert args[0] == "-p"
    assert args[args.index("--output-format") + 1] == "stream-json"
    assert "--verbose" in args and "--include-partial-messages" in args
    assert args[args.index("--permission-prompts") + 1] == "none"  # never waits for approval
    assert args[args.index("--model") + 1] == "claude-fable-5-2"
    assert args[args.index("--tools") + 1] == ""
    assert args[args.index("--max-turns") + 1] == "1"
    assert args[args.index("--setting-sources") + 1] == ""
    assert "--no-session-persistence" in args and "--strict-mcp-config" in args
    assert "--bare" not in args  # --bare would refuse OAuth/subscription credentials
    assert call["stdin"] == "Customer idea: héllo\nsecond line"
    # D-091: the autonomy preamble leads every system prompt, then the caller's prompt follows.
    assert call["system"] == AUTONOMOUS_PREAMBLE + "\nSYSTEM: multi\nline ✓ prompt"
    assert call["has_key"] is True
    # Runs outside the repository, so no project CLAUDE.md, hooks or MCP config is picked up.
    assert not Path(call["cwd"]).exists()
    assert str(ROOT_DIR) not in call["cwd"]


@pytest.mark.parametrize(
    ("mode", "expected"),
    [("not_logged_in", "no_credential"), ("garbage", "without a JSON result")],
)
def test_run_claude_print_failures_raise_clean_errors(
    fake_claude, monkeypatch, mode: str, expected: str
) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)
    with pytest.raises(ClaudeCliError, match=expected):
        run_claude_print(
            cli=fake_claude["path"],
            model="m",
            system_prompt="s",
            user_prompt="secret customer idea",
            timeout_seconds=30,
        )


def test_run_claude_print_timeout_and_missing_binary(fake_claude, monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "sleep")
    with pytest.raises(ClaudeCliError, match="timed out"):
        run_claude_print(
            cli=fake_claude["path"], model="m", system_prompt="s", user_prompt="u",
            timeout_seconds=0.5,
        )  # fmt: skip
    with pytest.raises(ClaudeCliError, match="not found"):
        run_claude_print(
            cli=str(tmp_path / "nope" / "claude"), model="m", system_prompt="s",
            user_prompt="u", timeout_seconds=5,
        )  # fmt: skip


def test_answer_from_another_model_is_rejected(fake_claude, monkeypatch) -> None:
    """D-090/D-103: one model only. Live on 2026-12-17 the CLI answered `--model claude-opus-4-1`
    with claude-fable-5-2; any such substitution is now an error, never a silent result."""
    monkeypatch.setenv("FAKE_CLAUDE_ANSWER_MODEL", "claude-sonnet-5-5")
    with pytest.raises(ClaudeCliError, match="instead of the required claude-fable-5-2"):
        run_claude_print(
            cli=fake_claude["path"], model=CLAUDE_MODEL, system_prompt="s",
            user_prompt="u", timeout_seconds=30,
        )  # fmt: skip


def test_each_kind_of_claude_call_is_pinned_to_its_model(monkeypatch, tmp_path) -> None:
    """D-090, D-115: Opus plans, Fable does the rest; other models cannot be configured, and one
    kind's model is refused for the other."""
    assert (CLAUDE_MODEL, CLAUDE_PLANNER_MODEL) == ("claude-fable-5-2", "claude-opus-5-6")
    monkeypatch.setenv("AVATAR_SCRIPT_DRAFT_MODEL", "claude-sonnet-4-5")
    monkeypatch.setenv("AVATAR_SCRIPT_FINAL_MODEL", "claude-opus-4-1")
    settings = Settings(data_dir=tmp_path / "d")
    assert settings.script_draft_model == settings.script_final_model == CLAUDE_MODEL
    with pytest.raises(ValueError, match="claude-fable-5-2"):
        Settings(data_dir=tmp_path / "d", script_final_model="claude-sonnet-4-5")
    assert WorkerSettings().claude_model == CLAUDE_MODEL
    with pytest.raises(ValueError, match="claude-fable-5-2"):
        WorkerSettings(claude_model="claude-sonnet-4-5")
    assert settings.youtube_planner_model == CLAUDE_PLANNER_MODEL
    assert WorkerSettings().claude_planner_model == CLAUDE_PLANNER_MODEL
    for build in (
        lambda: Settings(data_dir=tmp_path / "d", youtube_planner_model=CLAUDE_MODEL),
        lambda: WorkerSettings(claude_planner_model=CLAUDE_MODEL),
    ):
        with pytest.raises(ValueError, match="claude-opus-5-6"):
            build()
    with pytest.raises(ValueError, match="claude-fable-5-2"):
        WorkerSettings(claude_model=CLAUDE_PLANNER_MODEL)


def test_resolve_claude_cli_by_name_on_path_or_full_path(fake_claude, monkeypatch) -> None:
    monkeypatch.setenv("PATH", fake_claude["dir"] + os.pathsep + os.environ.get("PATH", ""))
    assert resolve_claude_cli("claude") == fake_claude["path"]
    assert resolve_claude_cli(fake_claude["path"]) == fake_claude["path"]
    assert resolve_claude_cli("definitely-not-a-claude-binary") is None


def test_build_script_client_modes(fake_claude, tmp_path) -> None:
    """AVATAR_CLAUDE_MODE=mock (set for every test) gives the mock; `cli` uses the CLI even with
    the mock voice provider (D-092); a missing CLI gives the mock."""
    base = {"data_dir": tmp_path / "d", "claude_cli_path": fake_claude["path"]}
    assert isinstance(build_script_client(Settings(provider="fal", **base)), MockScriptClient)
    live = build_script_client(Settings(provider="mock", claude_mode_setting="cli", **base))
    assert isinstance(live, ClaudeCliScriptClient) and is_live_claude_client(live)
    missing = Settings(
        provider="fal",
        data_dir=tmp_path / "d",
        claude_cli_path=str(tmp_path / "missing"),
        claude_mode_setting="cli",
    )
    assert isinstance(build_script_client(missing), MockScriptClient)
    with pytest.raises(ValueError, match="AVATAR_CLAUDE_MODE"):
        Settings(data_dir=tmp_path / "d", claude_mode_setting="api")


@pytest.mark.anyio
async def test_cli_client_runs_real_subprocess_and_maps_failure_to_502(
    fake_claude, monkeypatch
) -> None:
    client = ClaudeCliScriptClient(fake_claude["path"], timeout=30)
    res = await client.complete(
        model="claude-fable-5-2",
        system_blocks=[{"type": "text", "text": "SYS", "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": "Customer idea: x"}],
    )
    assert res.raw_text == "hello from fake claude" and res.cost_usd == pytest.approx(0.0042)
    assert fake_claude["calls"]()[-1]["system"].endswith("\nSYS")

    monkeypatch.setenv("FAKE_CLAUDE_MODE", "not_logged_in")
    with pytest.raises(ScriptGenerationError) as err:
        await client.complete(
            model="m", system_blocks=[], messages=[{"role": "user", "content": "x"}]
        )
    assert err.value.status_code == 502 and err.value.code == "script_provider_error"
    assert "login" not in err.value.detail.lower()


def test_worker_planner_uses_cli_and_never_falls_back_offline(fake_claude, monkeypatch) -> None:
    """The standalone worker plans through `claude -p`; a failure fails the job (D-092)."""
    plan = {"title": "T", "narration": "N", "scenes": [{"duration_seconds": 5}]}
    monkeypatch.setenv("FAKE_CLAUDE_REPLY", "```json\n" + json.dumps(plan) + "\n```")
    parsed, cost = worker_atelier.plan_scenes_sync(
        prompt="Explain black holes", language="English", pipeline="cinematic",
        tier="standard", target_duration_seconds=30, claude_cli=fake_claude["path"],
        model="claude-fable-5-2", timeout_seconds=30,
    )  # fmt: skip
    assert parsed["title"] == "T" and cost == pytest.approx(0.0042)
    assert "Topic: Explain black holes" in fake_claude["calls"]()[-1]["stdin"]

    args = {
        "prompt": "Explain black holes", "language": "English", "pipeline": "cinematic",
        "tier": "standard", "target_duration_seconds": 30, "model": "claude-fable-5-2",
        "timeout_seconds": 30,
    }  # fmt: skip
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "not_logged_in")
    with pytest.raises(Exception, match="Not logged in"):
        worker_atelier.plan_scenes_sync(claude_cli=fake_claude["path"], **args)
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    monkeypatch.setenv("FAKE_CLAUDE_REPLY", "Sorry, I cannot plan that.")
    with pytest.raises(worker_atelier.WorkerAtelierError, match="not valid JSON"):
        worker_atelier.plan_scenes_sync(claude_cli=fake_claude["path"], **args)
    with pytest.raises(worker_atelier.WorkerAtelierError, match="Claude is off"):
        worker_atelier.plan_scenes_sync(claude_cli="", **args)


def test_youtube_worker_claude_uses_the_subscription_never_an_api_key(fake_claude, monkeypatch):
    """YouTube runs on the Claude subscription only (owner, 2026-12-23). Even with an API key or a
    cloud-provider switch in the worker's environment, the Standard planner and the Studio and
    Cinematic narration call Claude with the subscription token alone, so an API account is
    never billed. The worker's own environment is left as it was."""
    for key, value in _PAID_ENV.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "subscription-token")
    plan = {"title": "T", "narration": "N", "scenes": [{"duration_seconds": 5}]}
    monkeypatch.setenv("FAKE_CLAUDE_REPLY", json.dumps(plan))

    worker_atelier.plan_scenes_sync(
        prompt="Explain black holes", language="English", pipeline="cinematic",
        tier="standard", target_duration_seconds=30, claude_cli=fake_claude["path"],
        model="claude-opus-5-5", timeout_seconds=30,
    )  # fmt: skip
    worker_agent_render.write_narration_sync(
        prompt="Explain black holes", language="English", target_duration_seconds=30,
        claude_cli=fake_claude["path"], model="claude-opus-5-5", timeout_seconds=30,
    )  # fmt: skip

    calls = fake_claude["calls"]()
    assert len(calls) == 2
    for call in calls:
        assert call["paid_env"] == []
        assert call["has_token"] is True
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-test-key"


def test_worker_settings_claude_mode(fake_claude, monkeypatch) -> None:
    monkeypatch.setenv("CLAUDE_CLI_PATH", fake_claude["path"])
    monkeypatch.delenv("AVATAR_CLAUDE_MODE", raising=False)
    assert WorkerSettings().claude_cli == fake_claude["path"]  # D-092
    assert WorkerSettings(claude_mode_setting="mock").claude_cli == ""


# ---- Scheduler ------------------------------------------------------------------------------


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


def _scheduler(database_url: str, tmp_path: Path) -> tuple[Any, YouTubeScheduler]:
    engine = create_engine(database_url)
    settings = Settings(database_url=database_url, data_dir=tmp_path, youtube_worker_mode="mock")
    service = YouTubeService(settings, engine, MockProvider(settings))
    return engine, YouTubeScheduler(service, engine)


def _sched_in(run_at: datetime, **kw: Any) -> CreateYouTubeScheduleIn:
    return CreateYouTubeScheduleIn(prompt="Explain black holes simply", run_at=run_at, **kw)


def _job_count(engine, user_id: str) -> int:
    with engine.connect() as conn:
        return int(
            conn.execute(
                text("SELECT count(*) FROM youtube_jobs WHERE user_id = :u"), {"u": user_id}
            ).scalar_one()
        )


def test_schedule_migration_creates_and_drops_table(empty_schema, admin_engine) -> None:
    cfg = empty_schema.alembic_config()
    command.upgrade(cfg, "head")
    assert inspect(admin_engine).has_table("youtube_schedules", schema=empty_schema.name)
    command.downgrade(cfg, "0021")
    assert not inspect(admin_engine).has_table("youtube_schedules", schema=empty_schema.name)


def test_next_slot_skips_missed_runs() -> None:
    t0 = datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc)
    assert next_slot_after(t0, 60, t0 + timedelta(minutes=5)) == t0 + timedelta(hours=1)
    # Backend down for 5.5 hours: one run now, the next at the following hourly slot.
    assert next_slot_after(t0, 60, t0 + timedelta(hours=5, minutes=30)) == t0 + timedelta(hours=6)
    assert next_slot_after(t0, 60, t0 + timedelta(hours=2)) == t0 + timedelta(hours=3)


def test_one_shot_schedule_runs_once_at_its_time_and_holds_credits(database_url, tmp_path):
    engine, scheduler = _scheduler(database_url, tmp_path)
    _seed_user(engine, "u1", 500)
    now = datetime.now(timezone.utc)
    row = scheduler.create("u1", _sched_in(now + timedelta(minutes=10)))

    assert scheduler.run_due(now) == 0  # not due yet
    assert _job_count(engine, "u1") == 0

    later = now + timedelta(minutes=11)
    assert scheduler.run_due(later) == 1
    after = scheduler.store.get_owned(row["id"], "u1")
    assert after is not None
    assert after["status"] == "completed" and after["runs_count"] == 1
    assert after["last_job_id"] and after["last_error"] is None
    job = scheduler.youtube.store.get(after["last_job_id"])
    assert job is not None and job["status"] == "queued"
    assert job["idempotency_key"] == f"sched-{row['id']}-1"
    assert ledger.get_wallet(engine, "u1").reserved_credits == 25

    assert scheduler.run_due(later + timedelta(days=1)) == 0  # never again
    assert _job_count(engine, "u1") == 1


def test_crash_between_enqueue_and_advance_does_not_double_charge(database_url, tmp_path):
    """Money rule 9: re-running the same run number returns the same job, one credit hold."""
    engine, scheduler = _scheduler(database_url, tmp_path)
    _seed_user(engine, "u1", 500)
    now = datetime.now(timezone.utc)
    scheduler.create("u1", _sched_in(now - timedelta(minutes=1), repeat_every_minutes=60))

    original = scheduler.store.record_run
    scheduler.store.record_run = lambda *a, **k: False  # type: ignore[method-assign]
    scheduler.run_due(now)  # job created, schedule not advanced ("crash")
    scheduler.store.record_run = original  # type: ignore[method-assign]
    assert scheduler.run_due(now) == 1
    assert _job_count(engine, "u1") == 1
    assert ledger.get_wallet(engine, "u1").reserved_credits == 25


def test_two_instances_ticking_at_once_create_one_job(database_url, tmp_path):
    """Race case: two backend instances run the same due schedule concurrently."""
    engine, sched_a = _scheduler(database_url, tmp_path)
    _, sched_b = _scheduler(database_url, tmp_path)
    _seed_user(engine, "u1", 500)
    now = datetime.now(timezone.utc)
    sched_a.create("u1", _sched_in(now - timedelta(seconds=5), repeat_every_minutes=30))

    barrier = threading.Barrier(2)
    results: list[int] = []

    def tick(s: YouTubeScheduler) -> None:
        barrier.wait()
        results.append(s.run_due(now))

    threads = [threading.Thread(target=tick, args=(s,)) for s in (sched_a, sched_b)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [0, 1]
    assert _job_count(engine, "u1") == 1
    assert ledger.get_wallet(engine, "u1").reserved_credits == 25


def test_repeating_schedule_records_insufficient_credits_and_keeps_going(database_url, tmp_path):
    engine, scheduler = _scheduler(database_url, tmp_path)
    _seed_user(engine, "u1", 30)  # enough for one 25-credit run
    t0 = datetime.now(timezone.utc) - timedelta(seconds=1)
    row = scheduler.create("u1", _sched_in(t0, repeat_every_minutes=15))

    assert scheduler.run_due(t0 + timedelta(seconds=1)) == 1
    first = scheduler.store.get_owned(row["id"], "u1")
    assert first is not None and first["last_error"] is None
    assert first["next_run_at"] == t0 + timedelta(minutes=15)

    assert scheduler.run_due(t0 + timedelta(minutes=16)) == 1
    second = scheduler.store.get_owned(row["id"], "u1")
    assert second is not None
    assert second["status"] == "active" and second["runs_count"] == 2
    assert "credits" in (second["last_error"] or "")
    assert _job_count(engine, "u1") == 1


def test_schedule_create_rejects_bad_input_and_enforces_limit(database_url, tmp_path):
    engine, scheduler = _scheduler(database_url, tmp_path)
    _seed_user(engine, "u1", 10)
    now = datetime.now(timezone.utc)
    with pytest.raises(ValueError, match="time zone"):
        CreateYouTubeScheduleIn(prompt="Explain black holes", run_at=datetime(2026, 12, 18, 9))
    with pytest.raises(ValueError):
        _sched_in(now, repeat_every_minutes=5)

    from dataclasses import replace

    scheduler.settings = replace(scheduler.settings, youtube_max_schedules_per_user=1)
    scheduler.create("u1", _sched_in(now + timedelta(hours=1)))
    from app.core.errors import ApiError

    with pytest.raises(ApiError) as err:
        scheduler.create("u1", _sched_in(now + timedelta(hours=2)))
    assert err.value.code == "schedule_limit_reached"


def test_schedule_routes_are_owner_only(database_url, tmp_path, make_user) -> None:
    """R-10-style isolation: another user's schedule is a 404, never visible or deletable."""
    from app.main import create_app

    settings = Settings(database_url=database_url, data_dir=tmp_path, youtube_worker_mode="mock")
    app = create_app(settings=settings, start_poller=False)
    with TestClient(app, base_url="https://testserver") as started:
        owner = make_user(started, "owner@example.com")
        other = make_user(started, "other@example.com")
        run_at = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()

        anon = TestClient(app, base_url="https://testserver")
        assert anon.get("/api/v1/youtube/schedules").status_code == 401

        r = owner.post(
            "/api/v1/youtube/schedules",
            json={"prompt": "Explain black holes simply", "run_at": run_at,
                  "repeat_every_minutes": 1440},
        )  # fmt: skip
        assert r.status_code == 201, r.text
        sid = r.json()["id"]
        assert r.json()["status"] == "active" and r.json()["runs_count"] == 0

        bad = owner.post(
            "/api/v1/youtube/schedules",
            json={"prompt": "Explain black holes simply", "run_at": "2026-12-18T09:00:00"},
        )
        assert bad.status_code == 422

        assert [s["id"] for s in owner.get("/api/v1/youtube/schedules").json()["items"]] == [sid]
        assert other.get("/api/v1/youtube/schedules").json()["items"] == []
        assert other.get(f"/api/v1/youtube/schedules/{sid}").status_code == 404
        assert other.delete(f"/api/v1/youtube/schedules/{sid}").status_code == 404
        assert owner.get(f"/api/v1/youtube/schedules/{sid}").status_code == 200
        assert owner.delete(f"/api/v1/youtube/schedules/{sid}").status_code == 204
        assert owner.get(f"/api/v1/youtube/schedules/{sid}").status_code == 404


# ---- D-091: autonomy, live terminal output, reference library ------------------------------


def test_autonomy_preamble_forbids_questions_and_approvals() -> None:
    text = " ".join(AUTONOMOUS_PREAMBLE.lower().split())
    for phrase in (
        "never ask questions",
        "approval",
        "most appropriate recommended option",
        "complete the whole task",
        "no placeholders",
    ):
        assert phrase in text


def test_claude_progress_is_logged_live_without_prompt_or_answer_text(
    fake_claude, monkeypatch, caplog
) -> None:
    """Start, writing progress, stderr warnings and the finish line reach the log as they
    happen; the prompt and Claude's answer never do (backend rule: no script text in logs)."""
    monkeypatch.setattr(claude_cli_mod, "_PROGRESS_EVERY_SECONDS", 0.0)
    monkeypatch.setattr(claude_cli_mod, "_THINKING_EVERY_SECONDS", 0.0)
    monkeypatch.setenv("FAKE_CLAUDE_REPLY", "SECRET-ANSWER-TEXT " * 4)
    caplog.set_level(logging.INFO, logger="avatar")
    run_claude_print(
        cli=fake_claude["path"], model=CLAUDE_MODEL, system_prompt="s",
        user_prompt="SECRET-CUSTOMER-IDEA", timeout_seconds=30, label="youtube j1 | planner",
    )  # fmt: skip
    msgs = [r.getMessage() for r in caplog.records]
    joined = "\n".join(msgs)
    assert any("youtube j1 | planner | calling Claude" in m for m in msgs)
    assert any("| started: model=claude-fable-5-2" in m for m in msgs)
    assert any("| thinking... " in m for m in msgs)  # silent thinking phase is visible
    assert any("| writing... " in m and "characters so far" in m for m in msgs)
    assert any(
        r.levelno == logging.WARNING and "fake slow network" in r.getMessage()
        for r in caplog.records
    )
    assert any("| finished in " in m and "$0.0042" in m for m in msgs)
    assert "SECRET-CUSTOMER-IDEA" not in joined and "SECRET-ANSWER-TEXT" not in joined
    assert "SECRET-THOUGHT" not in joined


def test_run_live_streams_lines_heartbeats_and_times_out(caplog, tmp_path) -> None:
    from app.core.live_process import run_live

    caplog.set_level(logging.INFO, logger="t")
    script = (
        "import sys, time\n"
        "print('step 1', flush=True)\n"
        "print('Traceback: boom', file=sys.stderr, flush=True)\n"
        "time.sleep(1.3)\n"
        "print('step 2', flush=True)\n"
    )
    res = run_live(
        [sys.executable, "-c", script], label="job", logger=logging.getLogger("t"),
        timeout_seconds=20, heartbeat_seconds=0.5,
    )  # fmt: skip
    assert res.returncode == 0 and res.stdout.splitlines() == ["step 1", "step 2"]
    msgs = [(r.levelno, r.getMessage()) for r in caplog.records]
    assert (logging.INFO, "job | step 1") in msgs
    assert (logging.ERROR, "job | Traceback: boom") in msgs
    assert any("job | still running" in m for _, m in msgs)
    import subprocess

    with pytest.raises(subprocess.TimeoutExpired):
        run_live(
            [sys.executable, "-c", "import time; time.sleep(10)"], label="slow",
            logger=logging.getLogger("t"), timeout_seconds=0.6,
        )  # fmt: skip


def test_reference_library_snapshot_matches_sheet_and_brief_is_technique_only() -> None:
    from app.youtube.style_guide import (
        LIBRARY_CSV,
        atelier_style_system_text,
        load_reference_library,
        reference_brief,
        select_references,
    )

    refs = load_reference_library()
    assert len(refs) == 19 and refs[0].ref_id == "REF-001" and refs[-1].ref_id == "PT-009"
    header = LIBRARY_CSV.read_text(encoding="utf-8").splitlines()[0]
    assert header.startswith("Reference ID,Video Title,Video URL,Animation Category")

    explainer = [r.ref_id for r in select_references("Why soap cleans hands", "animated-explainer")]
    assert "PT-008" in explainer  # the hygiene explainer short matches the topic
    cinematic = [r.ref_id for r in select_references("a quiet journey", "cinematic")]
    assert cinematic[0] == "REF-010"

    brief = reference_brief("Explain how solar panels make electricity", "animated-explainer")
    # Technique only: no creator names, no "To Be Reviewed" placeholders.
    for banned in ("Alan Becker", "Zack D. Films", "Ricks Clips", "To Be Reviewed", "Koro"):
        assert banned not in brief
    system = atelier_style_system_text()
    assert "HOUSE CAST" in system and 'class="ff-char ff-pip"' in system
    # Full cartoon characters (owner, 2026-12-29), no line-limbed stick figures.
    assert "NEVER stick figures" in system and "tall stick figure" not in system
    assert "Never reproduce a referenced character" in system


def test_worker_copies_match_backend_files() -> None:
    """The worker imports nothing from backend/app, so these files are copies; keep them equal."""
    backend = ROOT_DIR / "backend" / "app"
    worker = ROOT_DIR / "openmontage_worker"
    pairs = [
        (backend / "youtube" / "style_guide.py", worker / "style_guide.py"),
        (
            backend / "youtube" / "reference" / "reference_library.csv",
            worker / "reference" / "reference_library.csv",
        ),
        (backend / "youtube" / "cartoon_kit.js", worker / "cartoon_kit.js"),
        (backend / "core" / "live_process.py", worker / "live_process.py"),
    ]
    for a, b in pairs:
        assert a.read_bytes() == b.read_bytes(), f"{b} differs from {a}"

    def normalise(text: str) -> list[str]:
        return [
            line
            for line in text.splitlines()
            if "getLogger(" not in line and "import run_live" not in line
        ]

    b_cli = (backend / "scripts" / "claude_cli.py").read_text(encoding="utf-8")
    w_cli = (worker / "claude_cli.py").read_text(encoding="utf-8")
    assert normalise(b_cli)[8:] == normalise(w_cli)[9:]


# ---- D-092: Claude-authored character animation, no template ------------------------------


def _scene(i: int, body: str) -> str:
    attrs = f'id="scene-{i}" class="clip" data-start="{i - 1}" data-duration="1"'
    return f"<section {attrs}>{body}</section>"


_ACTING = 'FF.camera(tl, "#s"); FF.actor(tl, "#fox")' + '.pose("wave", 1)' * 8


def _page(*bodies: str, script: str = _ACTING) -> str:
    sections = "".join(_scene(i, b) for i, b in enumerate(bodies, start=1))
    return (
        '<!DOCTYPE html><html><body><div data-composition-id="root">'
        f'{sections}<audio id="nar-0" src="assets/voiceover.wav"></audio>'
        f"<script>window.__timelines = {{}}; {script}</script></div></body></html>"
    )


def test_character_page_problems_require_a_moving_character_in_every_scene() -> None:
    from app.youtube.style_guide import character_page_problems

    rig = '<svg><g class="ff-char ff-fox"><g class="ff-tail"></g></g></svg>'
    assert character_page_problems(_page(rig, rig), "assets/voiceover.wav", 2) == []

    text_only = _page("<h1>Hook: a fox</h1>", rig)
    assert character_page_problems(text_only, "assets/voiceover.wav", 2) == [
        'Scene 1: no character rig (an element with class "ff-char").'
    ]
    missing = character_page_problems(_page(rig), "assets/voiceover.wav", 2)
    assert 'Scene 2: no <section id="scene-2"> element.' in missing
    still = character_page_problems(
        _page(rig, rig, script="tl.to('.cap', {x: 1});"), "assets/voiceover.wav", 2
    )
    assert any("No character is directed" in p for p in still)
    few = 'FF.camera(tl, "#s"); FF.actor(tl, "#fox").pose("fly", 1).feel("happy", 1)'
    problems = character_page_problems(_page(rig, rig, script=few), "assets/voiceover.wav", 2)
    assert any("2 acting calls for 2 scenes" in p for p in problems)
    assert any('.pose("fly") does not exist' in p for p in problems)
    # A page made before the kit can still be edited.
    old = _page(rig, rig, script='tl.to(".ff-fox .ff-tail", {rotation: 20});')
    assert character_page_problems(old, "assets/voiceover.wav", 2, kit=False) == []
    assert len(character_page_problems("not html", "assets/voiceover.wav", 1)) >= 4


def test_the_cartoon_kit_goes_into_pages_that_use_it_and_never_to_claude() -> None:
    from app.youtube.style_guide import (
        atelier_style_system_text,
        inject_cartoon_kit,
        strip_cartoon_kit,
    )

    page = _page('<g class="ff-char"></g>').replace(
        "<body>", '<script src="gsap.js"></script><body>'
    )
    ready = inject_cartoon_kit(page)
    assert ready.index("gsap.js") < ready.index("window.FF =") < ready.index("window.__timelines =")
    assert inject_cartoon_kit(ready) == ready and strip_cartoon_kit(ready) == page
    old = _page("<g></g>", script="tl.to('.ff-x', {x: 1});")
    assert inject_cartoon_kit(old) == old
    assert "CARTOON KIT" in atelier_style_system_text()
    assert "window.FF = (function" not in atelier_style_system_text()


def test_check_report_problems_keep_errors_and_drop_page_text() -> None:
    from app.youtube.style_guide import check_report_problems

    report = {
        "ok": False,
        "layout": {
            "findings": [
                {
                    "code": "text_occluded",
                    "severity": "error",
                    "time": 1.6,
                    "selector": "#scene-1 text",
                    "message": "Text is hidden beneath an opaque element.",
                    "text": "SECRET CAPTION",
                    "fixHint": "Raise its stacking order.",
                },
                {"code": "container_overflow", "severity": "warning", "message": "w"},
            ]
        },
    }
    problems = check_report_problems(report)
    assert problems == [
        "[layout/text_occluded] #scene-1 text at 1.6s: Text is hidden beneath an opaque "
        "element. Fix: Raise its stacking order."
    ]
    assert "SECRET CAPTION" not in problems[0]


def test_story_prompts_get_their_own_characters_in_house_style() -> None:
    from app.youtube.style_guide import atelier_style_system_text, planner_style_system_text

    for guide in (atelier_style_system_text(), planner_style_system_text()):
        assert "STORY CHARACTERS" in guide and "ff-char ff-<name>" in guide
    assert "REQUIRED IN EVERY SCENE" in atelier_style_system_text()


def test_claude_is_on_by_default_and_off_only_when_set(monkeypatch) -> None:
    """D-092: the voice/video provider no longer switches Claude off."""
    monkeypatch.delenv("AVATAR_CLAUDE_MODE", raising=False)
    monkeypatch.setenv("AVATAR_PROVIDER", "mock")
    assert Settings().claude_mode == "cli"
    monkeypatch.setenv("AVATAR_CLAUDE_MODE", "mock")
    assert Settings().claude_mode == "mock"


def test_schedule_keeps_its_mode_and_refuses_cinematic(database_url, tmp_path):
    """D-098: a Studio schedule makes Studio jobs; a Cinematic schedule is refused when created."""
    from app.core.errors import ApiError

    engine, scheduler = _scheduler(database_url, tmp_path)
    _seed_user(engine, "u1", 500)
    now = datetime.now(timezone.utc)
    row = scheduler.create("u1", _sched_in(now - timedelta(minutes=1), mode="studio"))
    assert scheduler.to_out(row).mode == "studio"
    assert scheduler.run_due(now) == 1
    after = scheduler.store.get_owned(row["id"], "u1")
    assert after is not None
    job = scheduler.youtube.store.get(after["last_job_id"])
    assert job is not None and job["mode"] == "studio"

    with pytest.raises(ApiError) as err:
        scheduler.create("u1", _sched_in(now + timedelta(hours=1), mode="cinematic"))
    assert err.value.status_code == 422 and "mode" in (err.value.fields or {})
