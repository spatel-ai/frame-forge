"""Scene-by-scene editing of YouTube videos (D-106): free edit jobs, recipes, the edit run."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text

from app.core.config import Settings
from app.providers import MockProvider
from app.wallet import ledger
from app.youtube.db import CANCELLED, QUEUED, YouTubeJobConflict
from app.youtube.schemas import CreateYouTubeJobIn
from app.youtube.service import YouTubeService
from app.youtube.style_guide import strip_cartoon_kit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))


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


def _service(database_url: str, tmp_path: Path, **overrides: Any) -> tuple[Any, YouTubeService]:
    engine = create_engine(database_url)
    settings = Settings(database_url=database_url, data_dir=tmp_path, **overrides)
    return engine, YouTubeService(settings, engine, MockProvider(settings))


def _ledger_count(engine) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text("SELECT count(*) FROM ledger_entries")).scalar_one())


def _reserved(engine, user_id: str) -> int:
    return ledger.get_wallet(engine, user_id).reserved_credits


def _completed_original(engine, service, user_id: str) -> dict[str, Any]:
    job = service.enqueue(user_id, CreateYouTubeJobIn(prompt="How do bees make honey for winter"))
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE youtube_jobs SET status = 'completed' WHERE id = :id"), {"id": job["id"]}
        )
    return service.store.get(job["id"])


# ---- Task 1: columns and free edit rows ---------------------------------------------------


def test_migration_0026_adds_edit_columns_and_downgrades(empty_schema, admin_engine):
    """D-106: 0026 adds `edited_from_id`, `edit_request` and `recipe_expires_at`, all nullable;
    downgrade to 0025 removes them."""
    cfg = empty_schema.alembic_config()
    command.upgrade(cfg, "0026")
    cols = {
        c["name"]: c for c in inspect(admin_engine).get_columns("youtube_jobs", empty_schema.name)
    }
    for name in ("edited_from_id", "edit_request", "recipe_expires_at"):
        assert cols[name]["nullable"] is True
    command.downgrade(cfg, "0025")
    cols = {c["name"] for c in inspect(admin_engine).get_columns("youtube_jobs", empty_schema.name)}
    assert not {"edited_from_id", "edit_request", "recipe_expires_at"} & cols


def test_edit_row_is_free_and_one_at_a_time(database_url, tmp_path):
    """D-106: an edit is a new queued row that copies the original, holds 0 credits and never
    touches the wallet; a second edit of the same video waits until the first is finished."""
    engine, service = _service(database_url, tmp_path)
    _seed_user(engine, "u-e", 500)
    original = _completed_original(engine, service, "u-e")
    reserved, entries = _reserved(engine, "u-e"), _ledger_count(engine)

    edit = service.store.create_edit(
        job_id="edit-1",
        original=original,
        user_id="u-e",
        edit_request=[{"source_index": 1, "narration": None, "instruction": "jump"}],
    )
    assert edit["status"] == QUEUED and edit["credits_held"] == 0
    assert edit["edited_from_id"] == original["id"]
    assert edit["mode"] == original["mode"] and edit["prompt"] == original["prompt"]
    assert edit["edit_request"][0]["instruction"] == "jump"
    with pytest.raises(YouTubeJobConflict, match="already has an edit"):
        service.store.create_edit(
            job_id="edit-2", original=original, user_id="u-e", edit_request=[]
        )
    assert _reserved(engine, "u-e") == reserved
    assert _ledger_count(engine) == entries


def test_cancel_and_lease_recovery_of_an_edit_never_touch_the_ledger(database_url, tmp_path):
    """D-106 (Review Focus 5): cancelling a queued edit, or recovering one whose worker died,
    writes no ledger row: there is no hold to release or capture."""
    engine, service = _service(database_url, tmp_path)
    _seed_user(engine, "u-c", 500)
    original = _completed_original(engine, service, "u-c")
    entries = _ledger_count(engine)

    first = service.store.create_edit(
        job_id="edit-c1", original=original, user_id="u-c", edit_request=[]
    )
    assert service.cancel_job("u-c", first["id"]).status == CANCELLED

    second = service.store.create_edit(
        job_id="edit-c2", original=original, user_id="u-c", edit_request=[]
    )
    past = datetime.now(timezone.utc) - timedelta(minutes=5)
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE youtube_jobs SET status = 'rendering', tier = 'premium', "
                "render_attempts = 5, lease_expires_at = :past WHERE id = :id"
            ),
            {"past": past, "id": second["id"]},
        )
    assert service.recover_expired_leases() == 1
    assert service.store.get(second["id"])["status"] == "failed"
    assert _ledger_count(engine) == entries


# ---- Task 2: scenes and edit API ----------------------------------------------------------

_SCENES = [
    {"start_seconds": 0.0, "end_seconds": 10.0, "description": "Bees leave the hive",
     "narration": "Every morning the bees leave."},
    {"start_seconds": 10.0, "end_seconds": 20.0, "description": "A bee on a sunflower",
     "narration": "One bee lands on a sunflower."},
    {"start_seconds": 20.0, "end_seconds": 30.0, "description": "Honey in the comb",
     "narration": "Back home it makes honey."},
]  # fmt: skip


def _make_editable(engine, job_id: str, *, days: int = 1, narration: bool = True) -> None:
    scenes = [dict(s, narration=s["narration"] if narration else "") for s in _SCENES]
    plan = {
        "editable": True,
        "narration": " ".join(s["narration"] for s in scenes),
        "scenes": scenes,
    }
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE youtube_jobs SET status = 'completed', plan_json = CAST(:p AS json), "
                "recipe_expires_at = :exp WHERE id = :id"
            ),
            {
                "p": __import__("json").dumps(plan),
                "exp": datetime.now(timezone.utc) + timedelta(days=days),
                "id": job_id,
            },
        )


def _api_error(fn, *args) -> Any:
    from app.core.errors import ApiError

    with pytest.raises(ApiError) as info:
        fn(*args)
    return info.value


def test_scenes_route_lists_the_scenes_of_an_editable_video(database_url, tmp_path):
    """D-106: an editable video lists its scenes with their times; once its recipe has expired,
    or while it is archived, it is not editable and has no scene list."""
    from app.youtube.edits import scenes_from_plan  # noqa: F401  (the module must exist)

    engine, service = _service(database_url, tmp_path, youtube_in_process_worker=False)
    _seed_user(engine, "u-s", 500)
    job = _completed_original(engine, service, "u-s")
    _make_editable(engine, job["id"])

    out = service.list_scenes("u-s", job["id"])
    assert [s.index for s in out.scenes] == [1, 2, 3]
    assert out.scenes[1].start_seconds == 10.0 and out.scenes[1].end_seconds == 20.0
    assert out.scenes[2].description == "Honey in the comb" and out.has_narration is True
    assert service.to_out(service.store.get(job["id"])).editable is True

    _make_editable(engine, job["id"], days=-1)
    assert service.to_out(service.store.get(job["id"])).editable is False
    assert _api_error(service.list_scenes, "u-s", job["id"]).code == "job_not_editable"

    _make_editable(engine, job["id"])
    service.archive_job("u-s", job["id"])
    assert _api_error(service.list_scenes, "u-s", job["id"]).code == "job_not_editable"
    assert _api_error(service.list_scenes, "someone-else", job["id"]).code == "job_not_found"


def test_edit_route_queues_a_free_edit_and_keeps_the_original(database_url, tmp_path):
    """D-106: an edit is queued as a new free video; a scene left out is removed; the original
    is untouched; a second edit waits for the first."""
    from app.youtube.schemas import EditYouTubeJobIn

    engine, service = _service(database_url, tmp_path, youtube_in_process_worker=False)
    _seed_user(engine, "u-q", 500)
    job = _completed_original(engine, service, "u-q")
    _make_editable(engine, job["id"])
    before = service.store.get(job["id"])

    edit = service.edit_job(
        "u-q",
        job["id"],
        EditYouTubeJobIn.model_validate(
            {
                "scenes": [
                    {"source_index": 1, "narration": "  New words here.  "},
                    {"source_index": 3},
                ]
            }
        ),
    )
    assert edit["edited_from_id"] == job["id"] and edit["credits_held"] == 0
    assert edit["edit_request"] == {
        "scenes": [
            {"source_index": 1, "narration": "New words here.", "instruction": None},
            {"source_index": 3, "narration": None, "instruction": None},
        ],
        "video_instruction": None,
    }
    assert service.to_out(edit).edited_from_id == job["id"]
    assert service.store.get(job["id"]) == before
    again = _api_error(
        service.edit_job,
        "u-q",
        job["id"],
        EditYouTubeJobIn.model_validate({"scenes": [{"source_index": 3}]}),
    )
    assert again.status_code == 409 and again.code == "edit_in_progress"


@pytest.mark.parametrize(
    ("scenes", "narration"),
    [
        ([], True),
        ([{"source_index": 1}, {"source_index": 1}], True),
        ([{"source_index": 4}], True),
        ([{"source_index": 1}, {"source_index": 2}, {"source_index": 3}], True),
        ([{"source_index": 1, "narration": "Every morning the bees leave."},
          {"source_index": 2}, {"source_index": 3}], True),
        ([{"source_index": 1, "narration": "Words for a silent video."}], False),
        ([{"source_index": 2}, {"source_index": 1}, {"source_index": 3}], True),
    ],
)  # fmt: skip
def test_edit_validation_refuses_bad_lists(database_url, tmp_path, scenes, narration):
    """D-106 (Review Focus 1, 4): no scene left, a scene twice, a scene that does not exist, no
    change at all, narration for a video without a voice, or scenes in a new order are refused,
    naming the field."""
    from app.youtube.schemas import EditYouTubeJobIn

    engine, service = _service(database_url, tmp_path, youtube_in_process_worker=False)
    _seed_user(engine, "u-v", 500)
    job = _completed_original(engine, service, "u-v")
    _make_editable(engine, job["id"], narration=narration)
    try:
        payload = EditYouTubeJobIn.model_validate({"scenes": scenes})
    except Exception:
        assert scenes == []  # an empty list is refused by the schema itself
        return
    err = _api_error(service.edit_job, "u-v", job["id"], payload)
    assert err.status_code == 422 and "scenes" in (err.fields or {})


def test_edit_is_refused_when_the_backend_renders_itself(database_url, tmp_path):
    """D-106: edits run only on the standalone worker."""
    from app.youtube.schemas import EditYouTubeJobIn

    engine, service = _service(database_url, tmp_path, youtube_in_process_worker=True)
    _seed_user(engine, "u-i", 500)
    job = _completed_original(engine, service, "u-i")
    _make_editable(engine, job["id"])
    err = _api_error(
        service.edit_job,
        "u-i",
        job["id"],
        EditYouTubeJobIn.model_validate({"scenes": [{"source_index": 1, "instruction": "jump"}]}),
    )
    assert err.status_code == 409 and err.code == "edit_unavailable"


# ---- Task 3: the worker -- free edit jobs, recipes kept, sweep ------------------------------


def _worker_bits(database_url, tmp_path, user_id: str):
    from openmontage_worker.config import WorkerSettings
    from openmontage_worker.worker import StandaloneWorker

    engine, service = _service(database_url, tmp_path, youtube_worker_mode="mock")
    _seed_user(engine, user_id, 500)
    settings = WorkerSettings(database_url=database_url, data_dir=tmp_path, worker_mode="mock")
    return engine, service, settings, StandaloneWorker


def test_worker_completes_and_fails_edit_jobs_without_any_ledger_row(
    database_url, tmp_path, monkeypatch
):
    """D-106: the worker finishes or fails an edit like any video, but moves no credits."""
    import openmontage_worker.worker as worker_mod

    engine, service, settings, worker_cls = _worker_bits(database_url, tmp_path, "u-w")
    original = _completed_original(engine, service, "u-w")
    entries, reserved = _ledger_count(engine), _reserved(engine, "u-w")

    ok = service.store.create_edit(
        job_id="edit-ok", original=original, user_id="u-w", edit_request=[]
    )
    assert worker_cls(settings).run_once() is True
    assert service.store.get(ok["id"])["status"] == "completed"

    def broken(*_args, **_kwargs):
        raise RuntimeError("render broke")

    monkeypatch.setattr(worker_mod, "render_youtube_job", broken)
    bad = service.store.create_edit(
        job_id="edit-bad", original=original, user_id="u-w", edit_request=[]
    )
    assert worker_cls(settings).run_once() is True
    assert service.store.get(bad["id"])["status"] == "failed"
    assert _ledger_count(engine) == entries and _reserved(engine, "u-w") == reserved


def test_completed_video_keeps_its_recipe_until_swept(database_url, tmp_path, monkeypatch):
    """D-106, D-096 in part: a completed video keeps `final.mp4` and its `recipe/` for 15 days;
    the sweep then deletes the recipe, keeps the video and clears `recipe_expires_at`."""
    import openmontage_worker.worker as worker_mod
    from openmontage_worker.recipe import sweep_recipes
    from openmontage_worker.runner import RenderOutcome

    engine, service, settings, worker_cls = _worker_bits(database_url, tmp_path, "u-r")

    def fake_render(job, work_dir, _settings, _progress=None):
        (work_dir / "recipe").mkdir(parents=True)
        (work_dir / "recipe" / "index.html").write_text("<html></html>")
        (work_dir / "voiceover.wav").write_bytes(b"wav")
        (work_dir / "final.mp4").write_bytes(b"video")
        return RenderOutcome(work_dir / "final.mp4", 0.0, "mock", recipe_saved=True)

    monkeypatch.setattr(worker_mod, "render_youtube_job", fake_render)
    job = service.enqueue("u-r", CreateYouTubeJobIn(prompt="Explain how bees make honey"))
    started = datetime.now(timezone.utc)
    assert worker_cls(settings).run_once() is True
    folder = tmp_path / "youtube" / job["id"]
    assert sorted(p.name for p in folder.iterdir()) == ["final.mp4", "recipe"]
    expires = datetime.fromisoformat(service.store.get(job["id"])["recipe_expires_at"])
    assert timedelta(days=14, hours=23) < expires - started < timedelta(days=15, hours=1)

    assert sweep_recipes(engine, tmp_path / "youtube", max_bytes=10**9, now=started) == 0
    assert (folder / "recipe").is_dir()
    later = started + timedelta(days=16)
    assert sweep_recipes(engine, tmp_path / "youtube", max_bytes=10**9, now=later) == 1
    assert sorted(p.name for p in folder.iterdir()) == ["final.mp4"]
    assert service.store.get(job["id"])["recipe_expires_at"] is None


def test_sweep_keeps_recipes_under_the_size_cap_oldest_first(database_url, tmp_path):
    """D-106: when all recipes together pass the size limit, the one that expires first goes."""
    from openmontage_worker.recipe import sweep_recipes

    engine, service = _service(database_url, tmp_path)
    _seed_user(engine, "u-z", 500)
    now = datetime.now(timezone.utc)
    ids = []
    for days in (3, 1, 2):
        job = _completed_original(engine, service, "u-z")
        recipe = tmp_path / "youtube" / job["id"] / "recipe"
        recipe.mkdir(parents=True)
        (recipe / "page.html").write_bytes(b"x" * 1000)
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE youtube_jobs SET recipe_expires_at = :e WHERE id = :id"),
                {"e": now + timedelta(days=days), "id": job["id"]},
            )
        ids.append(job["id"])
    assert sweep_recipes(engine, tmp_path / "youtube", max_bytes=2500, now=now) == 1
    kept = {i for i in ids if (tmp_path / "youtube" / i / "recipe").is_dir()}
    assert kept == {ids[0], ids[2]}
    assert service.store.get(ids[1])["recipe_expires_at"] is None


# ---- Task 4: Standard videos keep their page and scene times ------------------------------

_RIG = '<svg><g class="ff-char ff-bunny"><g class="ff-ear"></g></g></svg>'


def _page(count: int, marker: str = "") -> str:
    sections = "".join(
        f'<section id="scene-{i}" class="clip" data-start="0" data-duration="3">{_RIG}'
        f"{marker}</section>"
        for i in range(1, count + 1)
    )
    return (
        '<!DOCTYPE html><html><body><div data-composition-id="root">'
        f'{sections}<audio id="nar-0" src="assets/voiceover.wav"></audio>'
        "<script>window.__timelines={}; FF.camera(tl); FF.actor(tl)"
        + '.pose("wave", 0)'
        * 40
        + ";</script>"
        "</div></body></html>"
    )


_PLAN = {
    "title": "Solar roofs",
    "narration": "Pip finds the sun. The roof hums.",
    "scenes": [
        {"duration_seconds": 15, "on_screen_text": "Sun!", "narration": "Pip finds the sun."},
        {"duration_seconds": 15, "on_screen_text": "", "visual_query": "a humming roof",
         "narration": "The roof hums."},
    ],
}  # fmt: skip


def _standard_worker(database_url, tmp_path, monkeypatch, claude_replies: list[str]):
    """A Standard worker whose Claude answers from `claude_replies` in turn and whose compose
    step writes a small video; returns (engine, service, make_worker, claude_calls)."""
    from openmontage_worker import atelier as worker_atelier
    from openmontage_worker import runner as worker_runner
    from openmontage_worker.config import WorkerSettings
    from openmontage_worker.worker import StandaloneWorker

    engine, service = _service(
        database_url, tmp_path, youtube_worker_mode="mock", youtube_in_process_worker=False
    )
    calls: list[dict[str, Any]] = []

    def fake_claude(**kwargs):
        calls.append(kwargs)
        return claude_replies[len(calls) - 1], 0.0

    def fake_compose(**kwargs):
        out = kwargs["output_path"]
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"ftypmp42")
        return 0.0

    from openmontage_worker import edit_render

    for module in (worker_atelier, edit_render):
        monkeypatch.setattr(module, "call_claude_sync", fake_claude)
    for module in (worker_runner, edit_render):
        monkeypatch.setattr(module, "_invoke_openmontage_compose", fake_compose)

    def make_worker() -> Any:
        return StandaloneWorker(
            WorkerSettings(
                database_url=database_url,
                data_dir=tmp_path,
                worker_mode="openmontage",
                render_runtime="hyperframes",
                voice_engine="fal",  # no key: the silent voice, no Mithi model in tests
                claude_mode_setting="cli",
                claude_cli_path=sys.executable,
            )
        )

    return engine, service, make_worker, calls


def test_standard_video_saves_its_page_and_timed_scenes(database_url, tmp_path, monkeypatch):
    """D-106: a Standard video keeps its page and voice as its recipe, and stores its scenes with
    start and end times and a description, marked editable."""
    import json as _json

    engine, service, make_worker, _calls = _standard_worker(
        database_url, tmp_path, monkeypatch, [_json.dumps(_PLAN), _page(2)]
    )
    _seed_user(engine, "u-std", 500)
    job = service.enqueue("u-std", CreateYouTubeJobIn(prompt="Explain solar roofs in a story"))
    assert make_worker().run_once() is True
    done = service.store.get(job["id"])
    assert done["status"] == "completed" and done["recipe_expires_at"]
    plan = done["plan_json"]
    assert plan["editable"] is True
    first, second = plan["scenes"]
    assert first["start_seconds"] == 0.0 and first["description"] == "Sun!"
    assert second["start_seconds"] == first["end_seconds"]
    assert second["description"] == "a humming roof"
    recipe = tmp_path / "youtube" / job["id"] / "recipe"
    assert strip_cartoon_kit((recipe / "index.html").read_text()) == _page(2)
    assert (recipe / plan["voice_file"]).is_file()
    assert service.to_out(done).editable is True


# ---- Task 5: Studio and Cinematic keep the agent's project and a checked scene list ---------

_GOOD_SCENES = [
    {"start_seconds": 0.0, "end_seconds": 7.5, "description": "The fox looks up",
     "narration": "The fox jumps"},
    {"start_seconds": 7.5, "end_seconds": 15.0, "description": "The star falls",
     "narration": "for the star."},
]  # fmt: skip


@pytest.mark.parametrize(
    ("scenes", "problem"),
    [
        (_GOOD_SCENES, None),
        ("not a list", "list"),
        ([dict(_GOOD_SCENES[0]), dict(_GOOD_SCENES[1], start_seconds=9.0)], "gap"),
        ([dict(_GOOD_SCENES[0]), dict(_GOOD_SCENES[1], start_seconds=6.0)], "gap"),
        ([dict(_GOOD_SCENES[0]), dict(_GOOD_SCENES[1], end_seconds=12.0)], "end"),
        ([dict(_GOOD_SCENES[0], description=" "), dict(_GOOD_SCENES[1])], "description"),
        ([dict(_GOOD_SCENES[0], narration="The cat"), dict(_GOOD_SCENES[1])], "narration"),
    ],
)
def test_scene_list_problems(scenes, problem):
    """D-106: the agent's scene list must cover the video in order, describe every scene and
    hold exactly the narration that was voiced; otherwise the video is not editable."""
    from openmontage_worker.recipe import scene_list_problems

    found = scene_list_problems(scenes, narration="The fox jumps for the star.", video_seconds=15.0)
    if problem is None:
        assert found == []
    else:
        assert found and problem in " ".join(found).lower()


def _agent_setup(database_url, tmp_path, monkeypatch, *, scenes: Any, calls: list[dict]):
    """A Studio worker whose fake agent writes a project (code, a render, a composer folder and,
    unless `scenes` is None, frameforge_scenes.json)."""
    import json as _json
    import subprocess

    from openmontage_worker import agent_render
    from openmontage_worker.claude_agent import ClaudeAgentResult
    from openmontage_worker.claude_cli import ClaudeCliResult
    from openmontage_worker.config import WorkerSettings
    from openmontage_worker.worker import StandaloneWorker

    engine, service = _service(
        database_url, tmp_path, youtube_worker_mode="mock", youtube_in_process_worker=False
    )
    repo, data = tmp_path / "openmontage", tmp_path / "data"
    repo.mkdir()
    data.mkdir()

    def narration(**_kwargs):
        return ClaudeCliResult(
            text=_json.dumps({"title": "Fox", "narration": "The fox jumps for the star."}),
            model="m", input_tokens=1, output_tokens=1, cache_creation_input_tokens=0,
            cache_read_input_tokens=0, cost_usd=0.0,
        )  # fmt: skip

    def agent(**kwargs):
        import re

        found = re.search(r"(\S+/previous_project)\b", str(kwargs["prompt"]))
        kwargs["had_previous"] = (
            bool(found) and (Path(found.group(1)) / "src" / "Scene.tsx").is_file()
        )
        calls.append(kwargs)
        project_id = str(kwargs["prompt"]).split("Project id: ")[1].split(" ")[0]
        project = Path(kwargs["cwd"]) / "projects" / project_id
        (project / "src").mkdir(parents=True, exist_ok=True)
        (project / "src" / "Scene.tsx").write_text("export const Scene = () => null;")
        (project / "renders").mkdir(exist_ok=True)
        subprocess.run(  # noqa: S603
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=320x180:d=2",
             "-pix_fmt", "yuv420p", str(project / "renders" / "final.mp4")],
            check=True,
        )  # fmt: skip
        composer = Path(kwargs["cwd"]) / "remotion-composer" / "projects" / project_id
        composer.mkdir(parents=True, exist_ok=True)
        (composer / "Comp.tsx").write_text("export const Comp = () => null;")
        if scenes is not None:
            (project / "frameforge_scenes.json").write_text(_json.dumps(scenes))
        return ClaudeAgentResult(
            final_message=f"DONE projects/{project_id}/renders/final.mp4",
            model="m", turns=1, output_tokens=1, cost_usd=0.0, seconds=1.0,
        )  # fmt: skip

    monkeypatch.setattr(agent_render, "run_claude_print", narration)
    monkeypatch.setattr(agent_render, "run_claude_agent", agent)

    def make_worker() -> Any:
        return StandaloneWorker(
            WorkerSettings(
                database_url=database_url,
                data_dir=data,
                openmontage_repo_dir=repo,
                worker_mode="openmontage",
                voice_engine="fal",  # no key: the silent voice, no Mithi model in tests
                claude_mode_setting="cli",
                claude_cli_path=sys.executable,
            )  # fmt: skip
        )

    return engine, service, make_worker, repo, data


needs_ffmpeg = pytest.mark.skipif(
    __import__("shutil").which("ffmpeg") is None, reason="needs ffmpeg"
)


@needs_ffmpeg
def test_agent_video_keeps_its_project_without_renders_and_is_editable(
    database_url, tmp_path, monkeypatch
):
    """D-106: a Studio video keeps the agent's project and composer folder (no renders) and its
    voice as the recipe; with a good scene list it is editable."""
    calls: list[dict] = []
    engine, service, make_worker, repo, data = _agent_setup(
        database_url, tmp_path, monkeypatch, scenes=_GOOD_SCENES, calls=calls
    )
    _seed_user(engine, "u-ag", 500)
    job = service.enqueue(
        "u-ag",
        CreateYouTubeJobIn(mode="studio", prompt="A fox tries to catch a star",
                           target_duration_seconds=15),
    )  # fmt: skip
    assert make_worker().run_once() is True
    done = service.store.get(job["id"])
    assert done["status"] == "completed", done
    recipe = data / "youtube" / job["id"] / "recipe"
    assert (recipe / "project" / "src" / "Scene.tsx").is_file()
    assert not (recipe / "project" / "renders").exists()
    assert (recipe / "composer" / "Comp.tsx").is_file()
    assert (recipe / "narration.wav").is_file()
    assert done["plan_json"]["editable"] is True
    assert [s["description"] for s in done["plan_json"]["scenes"]] == [
        "The fox looks up",
        "The star falls",
    ]
    assert service.to_out(done).editable is True
    assert not any((repo / "projects").iterdir())  # the agent's own folder still goes


@needs_ffmpeg
@pytest.mark.parametrize("scenes", [None, [{"start_seconds": 0}]])
def test_agent_video_with_a_bad_scene_list_is_delivered_but_not_editable(
    database_url, tmp_path, monkeypatch, scenes
):
    """D-106 (Review Focus 3): a missing or wrong scene list never fails the video; it is only
    not editable, and keeps no recipe."""
    calls: list[dict] = []
    engine, service, make_worker, _repo, data = _agent_setup(
        database_url, tmp_path, monkeypatch, scenes=scenes, calls=calls
    )
    _seed_user(engine, "u-bad", 500)
    job = service.enqueue(
        "u-bad",
        CreateYouTubeJobIn(mode="studio", prompt="A fox tries to catch a star",
                           target_duration_seconds=15),
    )  # fmt: skip
    assert make_worker().run_once() is True
    done = service.store.get(job["id"])
    assert done["status"] == "completed"
    assert done["plan_json"]["editable"] is False
    assert done["recipe_expires_at"] is None
    assert [p.name for p in (data / "youtube" / job["id"]).iterdir()] == ["final.mp4"]


@needs_ffmpeg
def test_a_recipe_that_cannot_be_copied_never_fails_the_video(database_url, tmp_path, monkeypatch):
    """D-106: copying the agent's project for edits is extra; if it fails (for example files the
    worker may not read), the video is still delivered, only not editable."""
    from openmontage_worker import agent_render

    calls: list[dict] = []
    engine, service, make_worker, _repo, data = _agent_setup(
        database_url, tmp_path, monkeypatch, scenes=_GOOD_SCENES, calls=calls
    )

    def unreadable(*_args, **_kwargs):
        raise PermissionError("not allowed")

    monkeypatch.setattr(agent_render.shutil, "copytree", unreadable)
    _seed_user(engine, "u-perm", 500)
    job = service.enqueue(
        "u-perm",
        CreateYouTubeJobIn(mode="studio", prompt="A fox tries to catch a star",
                           target_duration_seconds=15),
    )  # fmt: skip
    assert make_worker().run_once() is True
    done = service.store.get(job["id"])
    assert done["status"] == "completed" and done["plan_json"]["editable"] is False


# ---- Task 6: the edit run; Standard edits ---------------------------------------------------


def test_apply_edits_and_retime_move_whole_scenes():
    """D-106 (user, 2026-12-23): when scene 2's words get longer, scene 2 gets longer and scene 3
    keeps its length, only starting later; removing and reordering keep each scene's own words."""
    from openmontage_worker.recipe import apply_edits, needs_new_voice, retime

    scenes = [
        {"start_seconds": 0, "end_seconds": 10, "duration_seconds": 10, "description": "a",
         "narration": "a" * 20},
        {"start_seconds": 10, "end_seconds": 20, "duration_seconds": 10, "description": "b",
         "narration": "b" * 20},
        {"start_seconds": 20, "end_seconds": 30, "duration_seconds": 10, "description": "c",
         "narration": "c" * 20},
    ]  # fmt: skip
    longer = apply_edits(
        scenes,
        [
            {"source_index": 1, "narration": None, "instruction": None},
            {"source_index": 2, "narration": "b" * 28, "instruction": None},
            {"source_index": 3, "narration": None, "instruction": None},
        ],
    )
    assert [s["changed"] for s in longer] == [False, True, False]
    assert needs_new_voice(scenes, longer) is True
    timed = retime(longer, 34.0)
    assert [(s["start_seconds"], s["end_seconds"]) for s in timed] == [
        (0.0, 10.0),
        (10.0, 24.0),
        (24.0, 34.0),
    ]
    moved = apply_edits(
        scenes,
        [
            {"source_index": 3, "narration": None, "instruction": None},
            {"source_index": 2, "narration": None, "instruction": None},
        ],
    )
    assert [s["source_index"] for s in moved] == [3, 2]
    assert [s["narration"] for s in moved] == ["c" * 20, "b" * 20]
    assert needs_new_voice(scenes, moved) is True
    only_look = apply_edits(
        scenes,
        [
            {"source_index": 1, "narration": None, "instruction": None},
            {"source_index": 2, "narration": None, "instruction": "make the bee spin"},
            {"source_index": 3, "narration": None, "instruction": None},
        ],
    )
    assert only_look[1]["changed"] is True and only_look[1]["instruction"] == "make the bee spin"
    assert needs_new_voice(scenes, only_look) is False


def _finished_standard_video(database_url, tmp_path, monkeypatch, extra_replies: list[str]):
    import json as _json

    engine, service, make_worker, calls = _standard_worker(
        database_url, tmp_path, monkeypatch, [_json.dumps(_PLAN), _page(2), *extra_replies]
    )
    _seed_user(engine, "u-ed", 500)
    job = service.enqueue("u-ed", CreateYouTubeJobIn(prompt="Explain solar roofs in a story"))
    assert make_worker().run_once() is True
    return engine, service, make_worker, calls, service.store.get(job["id"])


def test_standard_edit_sends_the_old_page_and_only_the_changed_scenes(
    database_url, tmp_path, monkeypatch
):
    """D-106: a Standard edit gives Claude the kept page and the new scene list, with only the
    edited scene marked changed; an animation-only edit keeps the voice as it was. The edit is
    completed with its own recipe, so it can be edited again."""
    import json as _json

    from openmontage_worker import edit_render

    from app.youtube.schemas import EditYouTubeJobIn

    voiced: list[str] = []
    real_voice = edit_render.prepare_voiceover_sync

    def counting_voice(**kwargs):
        voiced.append(kwargs["narration"])
        return real_voice(**kwargs)

    monkeypatch.setattr(edit_render, "prepare_voiceover_sync", counting_voice)
    new_page = _page(2, marker="<b>spin</b>")
    engine, service, make_worker, calls, original = _finished_standard_video(
        database_url, tmp_path, monkeypatch, [new_page]
    )
    entries = _ledger_count(engine)
    edit = service.edit_job(
        "u-ed",
        original["id"],
        EditYouTubeJobIn.model_validate(
            {"scenes": [{"source_index": 1}, {"source_index": 2, "instruction": "make it spin"}]}
        ),
    )
    assert make_worker().run_once() is True
    done = service.store.get(edit["id"])
    assert done["status"] == "completed", done["error"]
    request = calls[2]["messages"][0]["content"]
    assert _page(2) in request
    sent = _json.loads(request.split("<scenes>")[1].split("</scenes>")[0])
    assert [s["changed"] for s in sent] == [False, True]
    assert sent[1]["instruction"] == "make it spin"
    assert voiced == []  # the voice did not change, so it was not made again
    assert done["plan_json"]["edited"] is True and done["plan_json"]["editable"] is True
    recipe = tmp_path / "youtube" / edit["id"] / "recipe"
    assert strip_cartoon_kit((recipe / "index.html").read_text()) == new_page
    assert (recipe / done["plan_json"]["voice_file"]).is_file()
    assert _ledger_count(engine) == entries


def test_edit_of_an_expired_original_fails_with_a_plain_message(
    database_url, tmp_path, monkeypatch
):
    """D-106 (Review Focus 2): if the original's recipe is gone by the time the edit runs, the
    edit fails with a message the customer understands, and no credits move."""
    import shutil

    from app.youtube.schemas import EditYouTubeJobIn

    engine, service, make_worker, _calls, original = _finished_standard_video(
        database_url, tmp_path, monkeypatch, []
    )
    edit = service.edit_job(
        "u-ed",
        original["id"],
        EditYouTubeJobIn.model_validate({"scenes": [{"source_index": 2}]}),
    )
    shutil.rmtree(tmp_path / "youtube" / original["id"] / "recipe")
    entries = _ledger_count(engine)
    assert make_worker().run_once() is True
    failed = service.store.get(edit["id"])
    assert failed["status"] == "failed"
    assert failed["error"] == (
        "The original video's source has expired, so it can no longer be edited."
    )
    assert _ledger_count(engine) == entries


def test_new_words_are_voiced_with_mithi_never_fal(database_url, tmp_path, monkeypatch):
    """D-106, D-104: when the words change, the whole narration is voiced again with Mithi and
    no fal key, whatever voice settings the worker has; the scene gets its new length."""
    from openmontage_worker import atelier, edit_render

    from app.youtube.schemas import EditYouTubeJobIn

    voiced: list[dict[str, Any]] = []
    real_voice = edit_render.prepare_voiceover_sync

    def counting_voice(**kwargs):
        voiced.append(kwargs)
        return real_voice(**kwargs)

    def fake_mithi(*, narration, out_path, **_kwargs):
        # No Mithi model in tests: a silent 40 s voice.
        return atelier.write_silent_wav(out_path, 40.0)

    monkeypatch.setattr(edit_render, "prepare_voiceover_sync", counting_voice)
    monkeypatch.setattr(atelier, "synthesize_narration", fake_mithi)
    engine, service, make_worker, calls, original = _finished_standard_video(
        database_url, tmp_path, monkeypatch, [_page(2)]
    )
    edit = service.edit_job(
        "u-ed",
        original["id"],
        EditYouTubeJobIn.model_validate(
            {"scenes": [{"source_index": 1}, {"source_index": 2, "narration": "The roof hums a "
                                                                              "long happy song."}]}
        ),
    )  # fmt: skip
    assert make_worker().run_once() is True
    done = service.store.get(edit["id"])
    assert done["status"] == "completed", done["error"]
    assert len(voiced) == 1
    assert voiced[0]["voice_engine"] == "mithi" and voiced[0]["fal_key"] == ""
    assert voiced[0]["narration"] == "Pip finds the sun. The roof hums a long happy song."
    first, second = done["plan_json"]["scenes"]
    before = original["plan_json"]["scenes"][0]
    assert second["narration"] == "The roof hums a long happy song."
    # Scene 1's words did not change: it keeps its length. Scene 2 takes the rest of the voice.
    assert first["end_seconds"] - first["start_seconds"] == before["end_seconds"]
    assert second["start_seconds"] == first["end_seconds"] and second["end_seconds"] == 40.0


# ---- Task 7: Studio and Cinematic edits -----------------------------------------------------


def test_agent_edit_brief_starts_from_the_previous_project(tmp_path):
    """D-106: the agent is told to start from its previous project (copied into its inbox), to
    rename the old project id, and to change only the scenes marked changed."""
    from openmontage_worker.agent_render import build_agent_edit_section

    scenes = [
        dict(_GOOD_SCENES[0], source_index=1, changed=False, instruction=None),
        dict(_GOOD_SCENES[1], source_index=2, changed=True, instruction="the star spins"),
    ]
    section = build_agent_edit_section(
        previous_project=tmp_path / "inbox" / "previous_project",
        previous_composer=tmp_path / "inbox" / "previous_composer",
        previous_project_id="ff-old",
        scenes=scenes,
    )
    assert str(tmp_path / "inbox" / "previous_project") in section
    assert str(tmp_path / "inbox" / "previous_composer") in section
    assert "ff-old" in section and "Change only the scenes marked" in section
    listed = __import__("json").loads(section.split("<scenes>")[1].split("</scenes>")[0])
    assert [s["changed"] for s in listed] == [False, True]
    assert listed[1]["instruction"] == "the star spins"


def test_the_previous_project_id_is_the_one_the_original_was_made_with():
    """D-108 gave retries their own project id. A video made before that has no id in its plan and
    always used the plain one, also when it was retried."""
    from openmontage_worker.edit_render import previous_project_id

    old = {"id": "yt-1", "attempts": 2, "plan_json": {"title": "t"}}
    assert previous_project_id(old) == "ff-yt-1"
    new = {**old, "plan_json": {"title": "t", "project_id": "ff-yt-1-a2"}}
    assert previous_project_id(new) == "ff-yt-1-a2"


@needs_ffmpeg
def test_agent_edit_hands_over_the_previous_project_and_saves_a_new_recipe(
    database_url, tmp_path, monkeypatch
):
    """D-106: a Studio edit gives the agent a readable copy of the previous project and the edit
    brief; the edit completes, editable, with its own recipe; no credits move."""
    import re

    from app.youtube.schemas import EditYouTubeJobIn

    calls: list[dict] = []
    engine, service, make_worker, _repo, data = _agent_setup(
        database_url, tmp_path, monkeypatch, scenes=_GOOD_SCENES, calls=calls
    )
    _seed_user(engine, "u-ae", 500)
    original = service.enqueue(
        "u-ae",
        CreateYouTubeJobIn(mode="studio", prompt="A fox tries to catch a star",
                           target_duration_seconds=15),
    )  # fmt: skip
    assert make_worker().run_once() is True
    entries = _ledger_count(engine)
    edit = service.edit_job(
        "u-ae",
        original["id"],
        EditYouTubeJobIn.model_validate(
            {"scenes": [{"source_index": 1}, {"source_index": 2, "instruction": "the star spins"}]}
        ),
    )
    assert make_worker().run_once() is True
    done = service.store.get(edit["id"])
    assert done["status"] == "completed", done["error"]
    brief = str(calls[1]["prompt"])
    handed = Path(re.search(r"(\S+/previous_project)\b", brief).group(1))
    assert "the star spins" in brief and "Change only the scenes marked" in brief
    assert len(calls) == 2 and calls[1]["had_previous"] is True
    assert done["plan_json"]["project_id"] == f"ff-{edit['id']}"
    assert done["plan_json"]["editable"] is True and done["plan_json"]["edited"] is True
    assert (data / "youtube" / edit["id"] / "recipe" / "project" / "src" / "Scene.tsx").is_file()
    assert not handed.exists()  # the inbox is cleaned up after the run
    assert _ledger_count(engine) == entries


def test_untouched_scenes_keep_their_length_and_only_move():
    """D-106 (user, 2026-12-23; final review): a scene whose words did not change keeps its own
    length and only moves; only scenes with new words share the rest of the new voice. Original
    lengths here are deliberately not in proportion to their letters."""
    from openmontage_worker.recipe import apply_edits, retime

    scenes = [
        {"start_seconds": 0, "end_seconds": 10, "description": "a", "narration": "a" * 20},
        {"start_seconds": 10, "end_seconds": 20, "description": "b", "narration": "b" * 70},
        {"start_seconds": 20, "end_seconds": 30, "description": "c", "narration": "c" * 6},
    ]
    keep = {"narration": None, "instruction": None}
    # Animation-only change: same voice, every scene keeps its exact times.
    look = apply_edits(
        scenes,
        [{"source_index": 1, **keep}, {"source_index": 2, **keep},
         {"source_index": 3, "narration": None, "instruction": "spin"}],
    )  # fmt: skip
    assert [(s["start_seconds"], s["end_seconds"]) for s in retime(look, 30.0)] == [
        (0.0, 10.0),
        (10.0, 20.0),
        (20.0, 30.0),
    ]
    # Scene 2's new words make the voice 4 s longer: scene 2 grows to 14 s, scene 3 keeps 10 s.
    longer = apply_edits(
        scenes,
        [{"source_index": 1, **keep},
         {"source_index": 2, "narration": "b" * 98, "instruction": None},
         {"source_index": 3, **keep}],
    )  # fmt: skip
    assert [(s["start_seconds"], s["end_seconds"]) for s in retime(longer, 34.0)] == [
        (0.0, 10.0),
        (10.0, 24.0),
        (24.0, 34.0),
    ]
    # Removing and moving keep each scene's own length.
    moved = apply_edits(scenes, [{"source_index": 3, **keep}, {"source_index": 1, **keep}])
    assert [(s["start_seconds"], s["end_seconds"]) for s in retime(moved, 19.0)] == [
        (0.0, 10.0),
        (10.0, 20.0),
    ]
    # A voice shorter than the kept scenes still gives each new-words scene at least 1 s.
    squeezed = retime(longer, 15.0)
    assert squeezed[1]["end_seconds"] - squeezed[1]["start_seconds"] == 1.0


def test_edit_narration_longer_than_the_voice_limit_is_refused(database_url, tmp_path):
    """D-106 (final review): the voice speaks at most 800 characters, so an edit whose narration
    would pass that is refused with a plain message, instead of a voice cut off mid-video."""
    from app.youtube.edits import VOICE_MAX_CHARS
    from app.youtube.schemas import EditYouTubeJobIn

    engine, service = _service(database_url, tmp_path, youtube_in_process_worker=False)
    _seed_user(engine, "u-long", 500)
    job = _completed_original(engine, service, "u-long")
    _make_editable(engine, job["id"], narration=True)
    long_words = ("Bees sing. " * 90).strip()[:VOICE_MAX_CHARS]
    payload = EditYouTubeJobIn.model_validate(
        {"scenes": [{"source_index": 1, "narration": long_words},
                    {"source_index": 2}, {"source_index": 3}]}
    )  # fmt: skip
    err = _api_error(service.edit_job, "u-long", job["id"], payload)
    assert VOICE_MAX_CHARS == 800
    assert err.status_code == 422
    assert err.fields["scenes"] == (
        "The narration is too long for the voice: at most 800 characters in all. "
        "Shorten some scenes' words."
    )
    # Within the limit it is accepted.
    payload = EditYouTubeJobIn.model_validate(
        {"scenes": [{"source_index": 1, "narration": "Bees sing."},
                    {"source_index": 2}, {"source_index": 3}]}
    )  # fmt: skip
    assert service.edit_job("u-long", job["id"], payload)["status"] == "queued"


def test_a_premium_edit_is_never_treated_as_paid(database_url, tmp_path, monkeypatch):
    """D-106 (final review): an edit makes no paid call (D-104) and holds no credits, even when the
    original was premium. A worker crash mid-render requeues it instead of flagging a "paid step";
    a final failure says nothing about credits; it is never marked charged or sent for review."""
    import openmontage_worker.worker as worker_mod

    engine, service, settings, worker_cls = _worker_bits(database_url, tmp_path, "u-p")
    original = _completed_original(engine, service, "u-p")
    with engine.begin() as conn:
        conn.execute(text("UPDATE youtube_jobs SET tier = 'premium' WHERE id = :id"),
                     {"id": original["id"]})  # fmt: skip
    original = service.store.get(original["id"])
    entries = _ledger_count(engine)
    edit = service.store.create_edit(
        job_id="edit-p", original=original, user_id="u-p", edit_request=[]
    )
    assert edit["tier"] == "premium"

    def expire(attempts: int) -> None:
        past = datetime.now(timezone.utc) - timedelta(minutes=5)
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE youtube_jobs SET status = 'rendering', render_attempts = :n, "
                     "lease_expires_at = :past WHERE id = 'edit-p'"),
                {"n": attempts, "past": past},
            )  # fmt: skip

    expire(0)
    assert service.recover_expired_leases() == 1
    assert service.store.get("edit-p")["status"] == "queued"

    expire(5)
    assert service.recover_expired_leases() == 1
    failed = service.store.get("edit-p")
    assert failed["status"] == "failed"
    assert failed["error"] == (
        "The edit took too long and was stopped. Your original video is unchanged; "
        "you can try the edit again."
    )
    assert not failed["credits_captured"] and not failed["needs_review"]

    def broken(*_args, **_kwargs):
        raise RuntimeError("render broke")

    monkeypatch.setattr(worker_mod, "render_youtube_job", broken)
    again = service.store.create_edit(
        job_id="edit-p2", original=original, user_id="u-p", edit_request=[]
    )
    assert worker_cls(settings).run_once() is True
    bad = service.store.get(again["id"])
    assert bad["status"] == "failed"
    assert not bad["credits_captured"] and not bad["needs_review"]
    assert _ledger_count(engine) == entries


def test_sweep_never_deletes_a_recipe_an_unfinished_edit_needs(database_url, tmp_path):
    """D-106 (final review): an expired recipe, or the one first in line for the size cap, stays
    while an edit of that video is queued or running; it goes on a sweep after the edit ends."""
    from openmontage_worker.recipe import sweep_recipes

    engine, service = _service(database_url, tmp_path)
    _seed_user(engine, "u-s", 500)
    now = datetime.now(timezone.utc)
    ids = []
    for days in (-1, 1, 2):  # the first is already past its date
        job = _completed_original(engine, service, "u-s")
        recipe = tmp_path / "youtube" / job["id"] / "recipe"
        recipe.mkdir(parents=True)
        (recipe / "page.html").write_bytes(b"x" * 1000)
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE youtube_jobs SET recipe_expires_at = :e WHERE id = :id"),
                {"e": now + timedelta(days=days), "id": job["id"]},
            )
        ids.append(job["id"])
    for n, source in enumerate(ids[:2]):
        service.store.create_edit(
            job_id=f"edit-s{n}", original=service.store.get(source), user_id="u-s",
            edit_request=[],
        )  # fmt: skip
    with engine.begin() as conn:
        conn.execute(text("UPDATE youtube_jobs SET status = 'rendering' WHERE id = 'edit-s1'"))

    # Over the cap and one expired, but both videos have an unfinished edit: only the third goes.
    assert sweep_recipes(engine, tmp_path / "youtube", max_bytes=1500, now=now) == 1
    kept = {i for i in ids if (tmp_path / "youtube" / i / "recipe").is_dir()}
    assert kept == {ids[0], ids[1]}

    with engine.begin() as conn:
        conn.execute(text("UPDATE youtube_jobs SET status = 'completed' WHERE id LIKE 'edit-s%'"))
    assert sweep_recipes(engine, tmp_path / "youtube", max_bytes=1500, now=now) == 1
    assert not (tmp_path / "youtube" / ids[0] / "recipe").exists()
    assert (tmp_path / "youtube" / ids[1] / "recipe").is_dir()


# ---- The edit page: a picture of every scene (D-106) ----------------------------------------


def _video_on_disk(engine, service, job_id: str) -> Path:
    """A real 30 s video (tiny, test pattern) as the job's finished file."""
    import subprocess

    folder = service.job_dir(job_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "final.mp4"
    subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi",
         "-i", "testsrc=size=160x90:rate=5", "-t", "30", "-pix_fmt", "yuv420p", str(path)],
        check=True,
    )  # fmt: skip
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE youtube_jobs SET output_file = 'final.mp4' WHERE id = :id"), {"id": job_id}
        )
    return path


def test_scene_picture_is_made_once_from_the_middle_of_the_scene(
    database_url, tmp_path, monkeypatch
):
    """D-106 edit page: each scene's picture is a JPEG from the middle of the scene, made once
    and saved; the scene list gives its address; only the owner of an editable video gets it."""
    from app.youtube import scene_pictures

    engine, service = _service(database_url, tmp_path, youtube_in_process_worker=False)
    _seed_user(engine, "u-p", 500)
    job = _completed_original(engine, service, "u-p")
    _make_editable(engine, job["id"])
    _video_on_disk(engine, service, job["id"])

    scenes = service.list_scenes("u-p", job["id"]).scenes
    assert scenes[1].picture_url == f"/api/v1/youtube/jobs/{job['id']}/scenes/2/picture"

    seen: list[float] = []
    real = scene_pictures.make_scene_picture
    monkeypatch.setattr(
        scene_pictures,
        "make_scene_picture",
        lambda src, at, out: seen.append(at) or real(src, at, out),
    )
    path = service.scene_picture("u-p", job["id"], 2)
    assert path == service.job_dir(job["id"]) / "scene-pictures" / "2.jpg"
    assert path.read_bytes()[:2] == b"\xff\xd8" and seen == [15.0]

    assert service.scene_picture("u-p", job["id"], 2) == path
    assert seen == [15.0]  # the saved picture is reused

    assert _api_error(service.scene_picture, "u-p", job["id"], 0).code == "scene_not_found"
    assert _api_error(service.scene_picture, "u-p", job["id"], 4).code == "scene_not_found"
    assert _api_error(service.scene_picture, "someone-else", job["id"], 1).code == "job_not_found"
    _make_editable(engine, job["id"], days=-1)
    assert _api_error(service.scene_picture, "u-p", job["id"], 1).code == "job_not_editable"


def test_scene_picture_without_ffmpeg_or_video_is_a_plain_404(database_url, tmp_path, monkeypatch):
    """D-106 edit page: no ffmpeg, or no video file, gives `scene_picture_unavailable`; nothing
    half-written is left behind."""
    from app.youtube import scene_pictures

    engine, service = _service(database_url, tmp_path, youtube_in_process_worker=False)
    _seed_user(engine, "u-n", 500)
    job = _completed_original(engine, service, "u-n")
    _make_editable(engine, job["id"])
    assert (
        _api_error(service.scene_picture, "u-n", job["id"], 1).code == "scene_picture_unavailable"
    )

    _video_on_disk(engine, service, job["id"])
    monkeypatch.setattr(scene_pictures.shutil, "which", lambda name: None)
    err = _api_error(service.scene_picture, "u-n", job["id"], 1)
    assert err.code == "scene_picture_unavailable" and err.status_code == 404
    assert not list((service.job_dir(job["id"]) / "scene-pictures").glob("*"))


def test_scene_picture_of_a_video_kept_in_s3_reads_the_signed_link(database_url, tmp_path):
    """D-106 edit page: with S3 on, the worker deletes the local video (D-075), so the picture
    is taken from the storage's signed link."""
    engine, service = _service(database_url, tmp_path, youtube_in_process_worker=False)
    _seed_user(engine, "u-3", 500)
    job = _completed_original(engine, service, "u-3")
    _make_editable(engine, job["id"])
    video = _video_on_disk(engine, service, job["id"])
    remote = video.rename(tmp_path / "in-the-bucket.mp4")
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE youtube_jobs SET output_file = NULL, output_key = 'k/final.mp4' "
                "WHERE id = :id"
            ),
            {"id": job["id"]},
        )

    class FakeStorage:
        def url(self, key: str, filename: str | None = None) -> str:
            assert key == "k/final.mp4"
            return str(remote)

    service.storage = FakeStorage()  # type: ignore[assignment]
    assert service.scene_picture("u-3", job["id"], 3).read_bytes()[:2] == b"\xff\xd8"


# ---- Scenes keep their order; one change for the whole video (D-106) -------------------------


def test_scenes_can_be_removed_but_never_moved(database_url, tmp_path):
    """D-106: moving scenes would break the story (its words follow each other), so an edit
    that changes the order is refused with a plain message; removing a scene is still fine."""
    from app.youtube.schemas import EditYouTubeJobIn

    engine, service = _service(database_url, tmp_path, youtube_in_process_worker=False)
    _seed_user(engine, "u-o", 500)
    job = _completed_original(engine, service, "u-o")
    _make_editable(engine, job["id"])
    moved = EditYouTubeJobIn.model_validate(
        {"scenes": [{"source_index": 1}, {"source_index": 3}, {"source_index": 2}]}
    )
    err = _api_error(service.edit_job, "u-o", job["id"], moved)
    assert err.status_code == 422
    assert (
        err.detail == "Scenes can't be moved, because the story would no longer fit together. "
        "You can remove a scene."
    )
    removed = EditYouTubeJobIn.model_validate(
        {"scenes": [{"source_index": 1}, {"source_index": 3}]}
    )
    assert (
        service.edit_job("u-o", job["id"], removed)["edit_request"]["scenes"][1]["source_index"]
        == 3
    )


def test_a_change_for_the_whole_video_is_an_edit_on_its_own(database_url, tmp_path):
    """D-106: one change for the whole video (a character, colours, the camera everywhere) is
    an edit even when no scene changed; it is cleaned like the other texts and limited to 500
    characters."""
    from app.youtube.schemas import EditYouTubeJobIn

    engine, service = _service(database_url, tmp_path, youtube_in_process_worker=False)
    _seed_user(engine, "u-w2", 500)
    job = _completed_original(engine, service, "u-w2")
    _make_editable(engine, job["id"])
    unchanged = [{"source_index": n} for n in (1, 2, 3)]

    edit = service.edit_job(
        "u-w2",
        job["id"],
        EditYouTubeJobIn.model_validate(
            {"scenes": unchanged, "video_instruction": "  Make every bee   blue.  "}
        ),
    )
    assert edit["edit_request"]["video_instruction"] == "Make every bee blue."
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        EditYouTubeJobIn.model_validate({"scenes": unchanged, "video_instruction": "x" * 501})
    blank = EditYouTubeJobIn.model_validate({"scenes": unchanged, "video_instruction": "   "})
    assert blank.video_instruction is None


def test_apply_edits_marks_every_scene_changed_for_a_whole_video_change():
    """D-106: the worker reads both the old stored list and the new form, and a change for the
    whole video marks every scene changed (each keeps its own instruction)."""
    from openmontage_worker.recipe import apply_edits, edit_parts

    scenes = [dict(s) for s in _SCENES]
    old_form = [{"source_index": 1, "narration": None, "instruction": "spin"}]
    assert edit_parts(old_form) == (old_form, None)
    new_form = {"scenes": old_form, "video_instruction": "Make every bee blue."}
    assert edit_parts(new_form) == (old_form, "Make every bee blue.")
    assert edit_parts(None) == ([], None)

    items = [{"source_index": n, "narration": None, "instruction": None} for n in (1, 2, 3)]
    items[1]["instruction"] = "zoom in"
    edited = apply_edits(scenes, items, video_instruction="Make every bee blue.")
    assert [e["changed"] for e in edited] == [True, True, True]
    assert [e["words_changed"] for e in edited] == [False, False, False]
    assert edited[1]["instruction"] == "zoom in"
    assert [e["changed"] for e in apply_edits(scenes, items)] == [False, True, False]


def test_the_whole_video_change_reaches_claude_and_the_agent(database_url, tmp_path, monkeypatch):
    """D-106: a Standard edit sends the whole-video change with every scene marked changed, and
    the agent's brief carries it too."""
    import json as _json

    from openmontage_worker.agent_render import build_agent_edit_section

    from app.youtube.schemas import EditYouTubeJobIn

    engine, service, make_worker, calls, original = _finished_standard_video(
        database_url, tmp_path, monkeypatch, [_page(2, marker="<b>blue</b>")]
    )
    edit = service.edit_job(
        "u-ed",
        original["id"],
        EditYouTubeJobIn.model_validate(
            {
                "scenes": [{"source_index": 1}, {"source_index": 2}],
                "video_instruction": "Make everything blue.",
            }
        ),
    )
    assert make_worker().run_once() is True
    assert service.store.get(edit["id"])["status"] == "completed"
    request = calls[2]["messages"][0]["content"]
    assert "Change for the whole video: Make everything blue." in request
    sent = _json.loads(request.split("<scenes>")[1].split("</scenes>")[0])
    assert [s["changed"] for s in sent] == [True, True]

    section = build_agent_edit_section(
        previous_project=tmp_path / "p",
        previous_composer=None,
        previous_project_id="ff-old",
        scenes=[dict(_GOOD_SCENES[0], source_index=1, changed=True, instruction=None)],
        video_instruction="Make everything blue.",
    )
    assert "Change for the whole video: Make everything blue." in section
