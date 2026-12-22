"""Live progress for YouTube jobs (D-101): the worker's short, fixed step messages reach the
customer; no prompt, script, command, path or error text does."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

from alembic import command
from sqlalchemy import create_engine, inspect, text

from app.core.config import Settings
from app.providers import MockProvider
from app.wallet import ledger
from app.youtube.schemas import CreateYouTubeJobIn
from app.youtube.service import YouTubeService, progress_steps

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from openmontage_worker.claude_agent import _AgentProgress  # noqa: E402
from openmontage_worker.config import WorkerSettings  # noqa: E402
from openmontage_worker.progress import MAX_EVENTS, JobProgress, agent_step_message  # noqa: E402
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


def _tool(name: str, **params: str) -> dict[str, object]:
    return {"type": "tool_use", "name": name, "input": params}


def test_agent_steps_become_fixed_messages_without_their_input():
    """D-101: each agent tool call maps to a fixed message; commands, paths and prompt words are
    only read to choose it, never shown."""
    secret = "/data/youtube/j1/the-secret-story.tsx"
    cases = {
        "Rendering the video": _tool(
            "Bash", command="npx remotion render projects/ff-1/index.tsx Shots out.mp4 --gl=angle"
        ),
        "Rendering a preview frame": _tool("Bash", command="npx remotion still x Shots f.png"),
        "Checking the video": _tool("Bash", command="ffprobe -v error final.mp4"),
        "Checking the animation code": _tool("Bash", command="npx tsc --noEmit"),
        "Working on the video": _tool("Bash", command="echo 'my secret prompt' > notes.txt"),
        "Animating the scenes": _tool("Write", file_path=secret),
        "Building the 3D scene": _tool("Write", file_path="projects/ff-1/scene.frag"),
        "Planning the scenes": _tool("Write", file_path="projects/ff-1/brief.md"),
        "Reviewing the frames": _tool("Read", file_path="/tmp/lk/frame-0042.png"),
        "Studying the style guides": _tool("Read", file_path="skills/remotion/SKILL.md"),
        "Researching the topic": _tool("WebSearch", query="how bees make honey"),
    }
    for expected, part in cases.items():
        message = agent_step_message(part)
        assert message == expected, (part, message)
        assert "secret" not in message and "/" not in message


def test_agent_stream_reports_start_and_steps_to_the_progress_sink():
    """D-101: the agent's stream-json events drive the customer's messages."""
    seen: list[str] = []
    watcher = _AgentProgress("test", on_step=seen.append)
    watcher('{"type":"system","subtype":"init","model":"m","tools":[]}')
    watcher(
        '{"type":"assistant","message":{"content":[{"type":"tool_use","name":"Bash",'
        '"input":{"command":"npx remotion render a b c"}}]}}'
    )
    watcher("not json")
    assert seen == ["The AI studio is starting", "Rendering the video"]


def test_job_progress_saves_new_steps_dedupes_caps_and_only_for_its_worker(database_url, tmp_path):
    """D-101: repeats are dropped, at most MAX_EVENTS kept, writes are throttled and flushed on
    close, and only the worker holding the job writes."""
    engine = create_engine(database_url)
    _seed_user(engine, "u-p", 500)
    settings = Settings(database_url=database_url, data_dir=tmp_path)
    service = YouTubeService(settings, engine, MockProvider(settings))
    job = service.enqueue("u-p", CreateYouTubeJobIn(prompt="Explain how bees make honey"))
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE youtube_jobs SET worker_id = 'w1' WHERE id = :id"), {"id": job["id"]}
        )

    def stored() -> list[dict[str, str]]:
        return service.store.get(job["id"])["progress"] or []

    progress = JobProgress(engine, job["id"], "w1", min_interval_seconds=60)
    progress("Getting started")
    assert [e["text"] for e in stored()] == ["Getting started"]  # the first step is saved at once
    progress("Getting started")
    progress("Recording the voice")
    assert len(stored()) == 1  # throttled
    for i in range(MAX_EVENTS + 5):
        progress(f"Scene {i}")
    progress.close()
    texts = [e["text"] for e in stored()]
    assert len(texts) == MAX_EVENTS and texts[-1] == f"Scene {MAX_EVENTS + 4}"

    other = JobProgress(engine, job["id"], "w2", min_interval_seconds=60)
    other("Taken over")
    other.close()
    assert "Taken over" not in [e["text"] for e in stored()]


def test_worker_saves_progress_and_a_restart_starts_the_list_again(database_url, tmp_path):
    """D-101 end to end (mock render): the worker saves the steps while it works; a job claimed
    a second time says it restarted."""
    engine = create_engine(database_url)
    _seed_user(engine, "u-w", 500)
    settings = Settings(database_url=database_url, data_dir=tmp_path, youtube_worker_mode="mock")
    service = YouTubeService(settings, engine, MockProvider(settings))
    job = service.enqueue("u-w", CreateYouTubeJobIn(prompt="Explain how bees make honey"))
    worker = StandaloneWorker(
        WorkerSettings(database_url=database_url, data_dir=tmp_path, worker_mode="mock")
    )
    assert worker.run_once() is True
    texts = [e["text"] for e in service.store.get(job["id"])["progress"]]
    assert texts == ["Getting started", "Rendering the video", "Saving the video"]

    job2 = service.enqueue("u-w", CreateYouTubeJobIn(prompt="Explain how ants find food"))
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE youtube_jobs SET attempts = 1 WHERE id = :id"), {"id": job2["id"]}
        )
    assert worker.run_once() is True
    assert service.store.get(job2["id"])["progress"][0]["text"] == "Restarted after an interruption"


def test_api_gives_the_latest_step_in_the_list_and_every_step_in_the_detail(database_url, tmp_path):
    """D-101: the job list carries only the newest step and the start time; the single-job
    answer (GET /youtube/jobs/{id} calls to_out with full_progress) carries all steps. Malformed
    stored items are dropped."""
    settings = Settings(database_url=database_url, data_dir=tmp_path)
    engine = create_engine(database_url)
    service = YouTubeService(settings, engine, MockProvider(settings))
    stored = {
        "progress": [
            {"at": "2026-12-22T10:00:00+00:00", "text": "Getting started"},
            {"at": 5, "text": "bad"},
            "junk",
            {"at": "2026-12-22T10:03:00+00:00", "text": "Rendering the video"},
        ]
    }
    steps = progress_steps(stored["progress"])
    assert [s.text for s in steps] == ["Getting started", "Rendering the video"]
    assert progress_steps(None) == [] and progress_steps({"a": 1}) == []
    _seed_user(engine, "u-api", 500)
    job = service.enqueue("u-api", CreateYouTubeJobIn(prompt="Explain how bees make honey"))
    job = {**job, **stored}
    brief = service.to_out(job)
    full = service.to_out(job, full_progress=True)
    assert brief.progress is None and brief.progress_latest is not None
    assert brief.progress_latest.text == "Rendering the video"
    assert brief.progress_started_at == "2026-12-22T10:00:00+00:00"
    assert full.progress is not None and len(full.progress) == 2


def test_progress_migration_adds_and_drops_the_column(empty_schema, admin_engine):
    """D-101: migration 0024 adds a nullable `progress` column to youtube_jobs; downgrade
    removes it."""
    cfg = empty_schema.alembic_config()
    command.upgrade(cfg, "0024")
    cols = {c["name"] for c in inspect(admin_engine).get_columns("youtube_jobs", empty_schema.name)}
    assert "progress" in cols
    command.downgrade(cfg, "0023")
    cols = {c["name"] for c in inspect(admin_engine).get_columns("youtube_jobs", empty_schema.name)}
    assert "progress" not in cols
