"""Tests for OpenMontage YouTube queue, worker claims, threshold scaling, and money rules."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text

from app.core.config import Settings
from app.providers import MockProvider
from app.wallet import ledger
from app.youtube.db import ASSETS_READY, COMPLETED, FAILED, QUEUED, RENDERING
from app.youtube.schemas import CreateYouTubeJobIn
from app.youtube.service import YouTubeService
from app.youtube.style_guide import strip_cartoon_kit

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from openmontage_worker.config import WorkerSettings  # noqa: E402
from openmontage_worker.runner import build_edit_decisions, render_youtube_job  # noqa: E402
from openmontage_worker.scaler import ThresholdScaler, desired_worker_count  # noqa: E402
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


def test_youtube_migration_creates_and_drops_table(empty_schema, admin_engine):
    cfg = empty_schema.alembic_config()
    command.upgrade(cfg, "head")
    insp = inspect(admin_engine)
    assert insp.has_table("youtube_jobs", schema=empty_schema.name)
    command.downgrade(cfg, "base")
    assert not inspect(admin_engine).has_table("youtube_jobs", schema=empty_schema.name)


def test_enqueue_queue_positions_concurrent_skip_locked_claims_and_worker_execution(
    database_url, tmp_path
):
    engine = create_engine(database_url)
    _seed_user(engine, "u1", 500)
    _seed_user(engine, "u2", 500)
    settings = Settings(database_url=database_url, data_dir=tmp_path, youtube_worker_mode="mock")
    service = YouTubeService(settings, engine, MockProvider(settings))

    j1 = service.enqueue(
        "u1", CreateYouTubeJobIn(prompt="Explain black holes", target_duration_seconds=30)
    )
    j2 = service.enqueue(
        "u2", CreateYouTubeJobIn(prompt="Explain DNS routing", target_duration_seconds=30)
    )
    j3 = service.enqueue(
        "u1", CreateYouTubeJobIn(prompt="Explain databases", target_duration_seconds=60)
    )

    assert [service.store.queue_position(j) for j in (j1, j2, j3)] == [1, 2, 3]
    assert ledger.get_wallet(engine, "u1").reserved_credits == 75
    assert ledger.get_wallet(engine, "u2").reserved_credits == 25

    w_settings = WorkerSettings(database_url=database_url, data_dir=tmp_path, worker_mode="mock")
    worker_a = StandaloneWorker(w_settings)
    worker_b = StandaloneWorker(w_settings)

    claimed_a = worker_a.claim_next()
    claimed_b = worker_b.claim_next()
    assert claimed_a is not None and claimed_b is not None
    assert claimed_a["id"] == j1["id"]
    assert claimed_b["id"] == j2["id"]
    # Third job remains safely queued with position #1 while workers 1..2 are busy.
    assert service.store.queue_position(service.store.get(j3["id"])) == 1
    assert service.queue_stats().model_dump() == {
        "queued": 1,
        "active": 2,
        "desired_workers": 3,
        "min_workers": 1,
        "max_workers": 3,
    }

    # Complete remaining job through StandaloneWorker end-to-end.
    assert worker_a.run_once() is True  # picks j3
    assert worker_a.run_once() is False
    done_j3 = service.store.get(j3["id"])
    assert done_j3 is not None and done_j3["status"] == COMPLETED
    assert done_j3["credits_captured"] is True
    assert (tmp_path / "youtube" / j3["id"] / "final.mp4").is_file()
    # u1: 50 captured for j3, 25 still held for j1 (claimed_a not completed yet).
    u1_wallet = ledger.get_wallet(engine, "u1")
    assert u1_wallet.balance_credits == 450
    assert u1_wallet.reserved_credits == 25


def test_lease_expiry_recovery_requeues_standard_and_flags_paid_premium(database_url, tmp_path):
    engine = create_engine(database_url)
    _seed_user(engine, "u1", 500)
    settings = Settings(database_url=database_url, data_dir=tmp_path)
    service = YouTubeService(settings, engine, MockProvider(settings))

    std = service.enqueue("u1", CreateYouTubeJobIn(prompt="Standard job", tier="standard"))
    prem = service.enqueue("u1", CreateYouTubeJobIn(prompt="Premium job", tier="premium"))

    past = datetime.now(timezone.utc) - timedelta(seconds=60)
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE youtube_jobs "
                "SET status = :st, worker_id = 'dead', lease_expires_at = :past "
                "WHERE id = :id"
            ),
            {"st": RENDERING, "past": past, "id": std["id"]},
        )
        conn.execute(
            text(
                "UPDATE youtube_jobs "
                "SET status = :st, worker_id = 'dead', lease_expires_at = :past "
                "WHERE id = :id"
            ),
            {"st": ASSETS_READY, "past": past, "id": prem["id"]},
        )

    recovered = service.recover_expired_leases()
    assert recovered == 2

    std_after = service.store.get(std["id"])
    prem_after = service.store.get(prem["id"])
    assert std_after is not None and std_after["status"] == QUEUED
    assert std_after["render_attempts"] == 1
    assert prem_after is not None and prem_after["status"] == FAILED
    assert prem_after["needs_review"] is True
    assert prem_after["credits_captured"] is True


def test_threshold_scaler_caps_at_max_and_respects_cooldown():
    assert desired_worker_count(queued_jobs=0, active_jobs=0, min_workers=1, max_workers=3) == 1
    assert desired_worker_count(queued_jobs=2, active_jobs=0, min_workers=1, max_workers=3) == 2
    assert desired_worker_count(queued_jobs=9, active_jobs=1, min_workers=1, max_workers=3) == 3

    class FakeBackend:
        def __init__(self) -> None:
            self.count = 1

        def current_workers(self) -> list[str]:
            return [f"container-{i}" for i in range(self.count)]

        def draining(self) -> int:
            return 0

        def scale_to(self, count: int) -> None:
            self.count = count

        def stop(self, container_ids: list[str]) -> None:
            self.count -= len(container_ids)

    backend = FakeBackend()
    scaler = ThresholdScaler(backend, min_workers=1, max_workers=3, scale_down_idle_seconds=300)

    # Burst of 8 queued jobs caps containers strictly at MAX=3.
    d1 = scaler.reconcile(queued_jobs=8, active_jobs=0, now=100.0)
    assert (d1.action, d1.desired, backend.count) == ("scale_up", 3, 3)

    # Even while 2 are active and 0 queued, safe_target keeps 2 containers running (cooldown first).
    d2 = scaler.reconcile(queued_jobs=0, active_jobs=2, now=150.0)
    assert (d2.action, d2.desired, backend.count) == ("cooldown", 2, 3)

    # Before 300s idle cooldown passes, stays at 3.
    d3 = scaler.reconcile(queued_jobs=0, active_jobs=0, now=350.0)
    assert (d3.action, backend.count) == ("cooldown", 3)

    # Past cooldown -> scales down gracefully to MIN=1.
    d4 = scaler.reconcile(queued_jobs=0, active_jobs=0, now=460.0)
    assert (d4.action, backend.count) == ("scale_down", 1)


def test_openmontage_runner_edit_decisions_and_mock_render(tmp_path):
    plan = {
        "language": "English",
        "pipeline": "animated-explainer",
        "tier": "standard",
        "scenes": [
            {"duration_seconds": 5, "on_screen_text": "Intro", "narration": "Hello"},
            {"duration_seconds": 5, "on_screen_text": "Body", "narration": "World"},
        ],
    }
    ed, manifest = build_edit_decisions(
        job_id="yt-abc",
        plan=plan,
        runtime="hyperframes",
        work_dir=tmp_path,
    )
    assert ed["render_runtime"] == "hyperframes"
    assert len(ed["cuts"]) == 2
    assert len(manifest["assets"]) == 2

    outcome = render_youtube_job(
        {"id": "yt-abc", "plan_json": plan, "target_duration_seconds": 10, "tier": "standard"},
        tmp_path / "yt-abc",
        WorkerSettings(data_dir=tmp_path, worker_mode="mock"),
    )
    assert outcome.output_path.is_file()
    assert outcome.actual_cost_usd == 0.0


def test_short_greeting_prompt_like_hi_is_rejected() -> None:
    import pytest
    from pydantic import ValidationError

    for bad in ("Hi", "Hi ", "Hello", "Test123456"):
        with pytest.raises(ValidationError):
            CreateYouTubeJobIn(prompt=bad)


def test_prompt_accepts_up_to_4000_characters() -> None:
    """A long story prompt fits: 4000 characters are accepted, 4001 are refused."""
    import pytest
    from pydantic import ValidationError

    ok = ("word " * 800).strip()[:3996] + " end"
    assert len(ok) == 4000
    assert CreateYouTubeJobIn(prompt=ok).prompt == ok
    with pytest.raises(ValidationError):
        CreateYouTubeJobIn(prompt=ok + "s")


def test_idempotency_key_deduplicates_without_double_hold(database_url, tmp_path):
    engine = create_engine(database_url)
    _seed_user(engine, "u-idem", 200)
    settings = Settings(database_url=database_url, data_dir=tmp_path, youtube_worker_mode="mock")
    service = YouTubeService(settings, engine, MockProvider(settings))

    first = service.enqueue(
        "u-idem",
        CreateYouTubeJobIn(prompt="Explain DNS caching step by step", target_duration_seconds=30),
        idempotency_key="key-123",
    )
    second = service.enqueue(
        "u-idem",
        CreateYouTubeJobIn(prompt="Explain DNS caching step by step", target_duration_seconds=30),
        idempotency_key="key-123",
    )
    assert second["id"] == first["id"]
    wallet = ledger.get_wallet(engine, "u-idem")
    assert wallet.reserved_credits == 25


def test_mock_youtube_render_builds_scene_cards_and_non_beep_silent_audio(database_url, tmp_path):
    import asyncio
    import wave

    engine = create_engine(database_url)
    _seed_user(engine, "u-vid", 200)
    settings = Settings(
        database_url=database_url,
        data_dir=tmp_path,
        provider="mock",
        youtube_worker_mode="mock",
    )
    service = YouTubeService(settings, engine, MockProvider(settings))

    job = service.enqueue(
        "u-vid",
        CreateYouTubeJobIn(prompt="How photosynthesis powers plants", target_duration_seconds=20),
    )
    assert asyncio.run(service.process_one_queued()) is True

    work_dir = service.job_dir(job["id"])
    scene_png = work_dir / "scene_1.png"
    audio_wav = work_dir / "voiceover.wav"
    assert scene_png.is_file() and scene_png.stat().st_size > 1000
    assert (work_dir / "final.mp4").is_file() and (work_dir / "final.mp4").stat().st_size > 2000
    with wave.open(str(audio_wav), "rb") as wf:
        sample = wf.readframes(1024)
        assert sample == b"\x00" * len(sample)


def test_openmontage_compose_payload_sets_in_out_seconds_and_narration_audio(tmp_path):
    import wave

    from app.youtube.renderer import build_openmontage_compose_payload

    cards = []
    for idx in (1, 2):
        p = tmp_path / f"scene_{idx}.png"
        p.write_bytes(b"png")
        cards.append((p, 3.0))
    wav = tmp_path / "voiceover.wav"
    with wave.open(str(wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(48000)
        wf.writeframes(b"\x00\x00\x00\x00" * 48000 * 10)  # 10s > 6s default scenes

    payload = build_openmontage_compose_payload(
        job={"id": "yt-om-1", "pipeline": "animated-explainer"},
        plan={
            "title": "Test Title",
            "scenes": [
                {"duration_seconds": 3.0, "on_screen_text": "One", "narration": "First"},
                {"duration_seconds": 3.0, "on_screen_text": "Two", "narration": "Second"},
            ],
        },
        cards=cards,
        work_dir=tmp_path,
        audio_path=wav,
        output_path=tmp_path / "final.mp4",
        render_runtime="hyperframes",
    )
    cuts = payload["edit_decisions"]["cuts"]
    assert payload["workspace_path"] == str(tmp_path / "hyperframes")
    assert cuts[0]["in_seconds"] == 0.0 and cuts[0]["out_seconds"] == 5.0
    assert cuts[1]["in_seconds"] == 5.0 and cuts[1]["out_seconds"] == 10.0
    segments = payload["edit_decisions"]["audio"]["narration"]["segments"]
    assert segments == [{"asset_id": "narration_audio", "start_seconds": 0.0, "end_seconds": 10.0}]
    assert any(a["id"] == "narration_audio" for a in payload["asset_manifest"]["assets"])


_RIG = '<svg><g class="ff-char ff-bunny"><g class="ff-ear"></g></g></svg>'


def _character_page(scene_bodies: list[str]) -> str:
    sections = "".join(
        f'<section id="scene-{i}" class="clip" data-start="0" data-duration="3">{b}</section>'
        for i, b in enumerate(scene_bodies, start=1)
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


def test_atelier_uses_claude_page_repairs_rejected_pages_and_never_uses_a_template(tmp_path):
    """D-092: Claude's character page is used; a page without characters goes back to Claude
    with the exact problems; if it is still wrong the job fails (AtelierError), no template."""
    import asyncio
    import wave

    import pytest

    from app.scripts.generator import LlmCallResult
    from app.youtube.atelier import AtelierError, generate_atelier_workspace
    from app.youtube.renderer import build_openmontage_atelier_payload

    wav = tmp_path / "voiceover.wav"
    with wave.open(str(wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(48000)
        wf.writeframes(b"\x00\x00\x00\x00" * 48000 * 6)

    scenes = [
        {"duration_seconds": 3.0, "on_screen_text": "Bunny Hook", "narration": "Cute bunny"},
        {"duration_seconds": 3.0, "on_screen_text": "Bunny Dance", "narration": "Dancing happy"},
    ]
    job = {"id": "yt-at-1", "prompt": "Bunny dancing", "language": "English",
           "pipeline": "animated-explainer"}  # fmt: skip
    plan = {"title": "Bunny Dance", "scenes": scenes}

    class ScriptedLlm:
        def __init__(self, pages: list[str]) -> None:
            self.pages = pages
            self.calls: list[list[dict[str, str]]] = []

        async def complete(self, **kwargs):
            self.calls.append(kwargs["messages"])
            return LlmCallResult(
                raw_text=self.pages[len(self.calls) - 1], model="claude-fable-5-2",
                input_tokens=2000, output_tokens=1500, cost_usd=0.05,
            )  # fmt: skip

    def run(llm, work: str, **extra):
        return asyncio.run(
            generate_atelier_workspace(
                job=job,
                plan=plan,
                scenes=scenes,
                audio_path=wav,
                audio_duration=6.0,
                work_dir=tmp_path / work,
                llm_client=llm,
                **extra,
            )  # fmt: skip
        )

    good = _character_page([_RIG, _RIG])
    ok = ScriptedLlm([good])
    res = run(ok, "good")
    assert res.used_llm is True and len(ok.calls) == 1
    assert res.llm_cost_usd == pytest.approx(0.05)
    page = (res.workspace_dir / "index.html").read_text(encoding="utf-8")
    assert "window.FF = " in page and strip_cartoon_kit(page) == good
    payload = build_openmontage_atelier_payload(
        job_id="yt-at-1", pipeline="animated-explainer", workspace_dir=res.workspace_dir,
        cuts=res.cuts, assets=res.assets, audio_path=wav, output_path=tmp_path / "out.mp4",
    )  # fmt: skip
    assert payload["edit_decisions"]["composition_mode"] == "atelier"

    # A text-only scene is sent back once with the exact problem; the fixed page is used.
    text_only = _character_page(["<h1>Bunny Hook</h1>", _RIG])
    fixed = ScriptedLlm([text_only, good])
    res = run(fixed, "fixed")
    assert len(fixed.calls) == 2 and res.llm_cost_usd == pytest.approx(0.10)
    repair_turn = fixed.calls[1][-1]["content"]
    assert 'Scene 1: no character rig (an element with class "ff-char")' in repair_turn
    assert fixed.calls[1][-2] == {"role": "assistant", "content": text_only}

    # Still wrong after the repair: the job fails; nothing is written in its place.
    with pytest.raises(AtelierError, match="character-animation requirements"):
        run(ScriptedLlm([text_only, text_only]), "bad")
    assert not (tmp_path / "bad" / "hyperframes" / "index.html").exists()

    # Claude off: no template either.
    with pytest.raises(AtelierError, match="Claude is not available"):
        run(None, "off")

    # Quality-check repair: the previous page and the findings go back to Claude.
    rep = ScriptedLlm([good])
    run(rep, "repair", repair=(good, ["[layout/text_occluded] #scene-1 text: hidden"]),
        max_attempts=1)  # fmt: skip
    assert rep.calls[0][-2]["content"] == good
    assert "[layout/text_occluded]" in rep.calls[0][-1]["content"]


def test_standalone_worker_openmontage_pipeline_builds_atelier_and_saves_plan(
    database_url, tmp_path, monkeypatch
):
    """D-092: the worker plans and animates with Claude; a page the quality check rejects goes
    back to Claude once with the findings; with Claude off the job fails (no template)."""
    import json as _json

    from openmontage_worker import atelier as worker_atelier
    from openmontage_worker import runner as worker_runner

    engine = create_engine(database_url)
    _seed_user(engine, "u-sw", 200)
    settings = Settings(database_url=database_url, data_dir=tmp_path, youtube_worker_mode="mock")
    service = YouTubeService(settings, engine, MockProvider(settings))
    job = service.enqueue(
        "u-sw",
        CreateYouTubeJobIn(
            prompt="Explain solar roofs in a short story", target_duration_seconds=30
        ),
    )

    plan = {
        "title": "Solar roofs",
        "narration": "Pip finds the sun. The roof hums.",
        "scenes": [
            {"duration_seconds": 15, "on_screen_text": "Sun!", "narration": "Pip finds the sun.",
             "characters": ["Pip"], "action": "Pip points up"},
            {"duration_seconds": 15, "on_screen_text": "Hum", "narration": "The roof hums.",
             "characters": ["Pip"], "action": "Pip listens"},
        ],
    }  # fmt: skip
    page = _character_page([_RIG, _RIG])
    claude_calls: list[dict[str, object]] = []

    def fake_claude(**kwargs):
        claude_calls.append(kwargs)
        return (_json.dumps(plan), 0.04) if len(claude_calls) == 1 else (page, 0.2)

    monkeypatch.setattr(worker_atelier, "call_claude_sync", fake_claude)

    composes: list[dict[str, object]] = []
    rendered_pages: list[str] = []
    voice_in_assets: list[bool] = []

    def fake_compose(**kwargs):
        composes.append(kwargs)
        index_html = Path(str(kwargs["work_dir"])) / "hyperframes" / "index.html"
        rendered_pages.append(strip_cartoon_kit(index_html.read_text(encoding="utf-8")))
        voice_in_assets.append((index_html.parent / "assets" / "voiceover.wav").is_file())
        if len(composes) == 1:
            raise worker_runner.RenderCheckFailed(["[layout/text_occluded] #scene-1 text: hidden"])
        out = kwargs["output_path"]
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"ftypmp42")
        return 0.0

    monkeypatch.setattr(worker_runner, "_invoke_openmontage_compose", fake_compose)

    def worker(mode: str) -> StandaloneWorker:
        return StandaloneWorker(
            WorkerSettings(
                database_url=database_url,
                data_dir=tmp_path,
                worker_mode="openmontage",
                render_runtime="hyperframes",
                # No Mithi model in tests: the fal engine without a key gives the silent WAV.
                voice_engine="fal",
                claude_mode_setting=mode,
                claude_cli_path=sys.executable,
                claude_cli_timeout_seconds=600,
                claude_atelier_timeout_seconds=2400,
            )  # fmt: skip
        )

    assert worker("cli").run_once() is True
    done = service.store.get(job["id"])
    assert done is not None and done["status"] == COMPLETED
    assert done["plan_json"]["title"] == "Solar roofs"
    assert len(claude_calls) == 3  # plan, page, page fixed after the quality check
    # D-095: the planner keeps the general limit; the page-writing calls get the longer one.
    assert [c["timeout_seconds"] for c in claude_calls] == [600, 2400, 2400]
    fix_turn = claude_calls[2]["messages"][-1]["content"]  # type: ignore[index]
    assert "[layout/text_occluded]" in fix_turn
    assert len(composes) == 2
    assert composes[1]["edit_decisions"]["composition_mode"] == "atelier"  # type: ignore[index]
    assert rendered_pages[-1] == page  # the page that was rendered (the folder is cleaned after)
    # The video and its recipe (the page and voice, for later edits, D-106) stay.
    assert sorted(p.name for p in (tmp_path / "youtube" / job["id"]).iterdir()) == [
        "final.mp4",
        "recipe",
    ]
    assert voice_in_assets[-1] is True  # the voice was in the page's assets at render time

    # Claude off: the job fails with a plain message and the standard-tier hold is returned.
    job2 = service.enqueue(
        "u-sw", CreateYouTubeJobIn(prompt="Another short story here", target_duration_seconds=30)
    )
    assert worker("mock").run_once() is True
    failed = service.store.get(job2["id"])
    assert failed is not None and failed["status"] == FAILED
    assert failed["error"] == "We could not render this video. Please try again."
    assert ledger.get_wallet(engine, "u-sw").reserved_credits == 0


def test_failed_render_shows_customer_a_plain_message_not_raw_output(
    database_url, tmp_path, monkeypatch
):
    """Customer-protection rule 3: a render failure stores a plain message; OpenMontage's own
    output (owner report 2026-12-17: "Per governance: do NOT silently fall back…") stays in
    the log only. Standard tier: the credits are returned."""
    import asyncio

    import app.youtube.service as service_mod

    engine = create_engine(database_url)
    _seed_user(engine, "u1", 500)
    settings = Settings(database_url=database_url, data_dir=tmp_path)
    service = YouTubeService(settings, engine, MockProvider(settings))
    job = service.enqueue("u1", CreateYouTubeJobIn(prompt="A standard job here", tier="standard"))

    async def boom(**_kwargs):
        raise RuntimeError("OpenMontage render failed: hyperframes check exit 1. Per governance")

    monkeypatch.setattr(service_mod, "build_youtube_plan", boom)
    assert asyncio.run(service.process_one_queued()) is True

    after = service.store.get(job["id"])
    assert after is not None and after["status"] == FAILED
    assert "OpenMontage" not in after["error"] and "governance" not in after["error"]
    assert after["error"].startswith("We could not render this video.")
    assert ledger.get_wallet(engine, "u1").reserved_credits == 0


def test_backend_job_uses_claude_repairs_check_failures_and_refuses_when_claude_off(
    database_url, tmp_path, monkeypatch
):
    """D-092, in-process path: Claude plans and animates; a page `hyperframes check` rejects
    goes back to Claude once with the findings, then renders; the job is Ready only then.
    With Claude off, OpenMontage jobs are refused up front (503) instead of falling back."""
    import asyncio
    import json as _json

    import pytest

    import app.youtube.service as service_mod
    from app.core.errors import ApiError
    from app.scripts.claude_cli import ClaudeCliResult
    from app.scripts.generator import ClaudeCliScriptClient

    engine = create_engine(database_url)
    _seed_user(engine, "u-be", 200)
    settings = Settings(
        database_url=database_url, data_dir=tmp_path, youtube_worker_mode="openmontage",
        youtube_render_runtime="hyperframes",
    )  # fmt: skip

    off = YouTubeService(settings, engine, MockProvider(settings))
    with pytest.raises(ApiError) as refused:
        off.enqueue("u-be", CreateYouTubeJobIn(prompt="A fox finds a fallen star"))
    assert refused.value.status_code == 503 and refused.value.code == "youtube_unavailable"
    assert ledger.get_wallet(engine, "u-be").reserved_credits == 0

    plan = {
        "title": "The Fox and the Star",
        "narration": "A fox finds a star. Together they climb.",
        "scenes": [
            {"duration_seconds": 15, "on_screen_text": "A fallen star", "narration": "A fox "
             "finds a star.", "characters": ["Fox", "Star"], "action": "Fox sniffs the star"},
            {"duration_seconds": 15, "on_screen_text": "Up we go", "narration": "Together they "
             "climb.", "characters": ["Fox", "Star"], "action": "They climb the mountain"},
        ],
    }  # fmt: skip
    page = _character_page([_RIG, _RIG])
    prompts: list[str] = []
    models: list[str] = []

    def fake_cli(**kwargs):
        prompts.append(kwargs["user_prompt"])
        models.append(kwargs["model"])
        text = _json.dumps(plan) if len(prompts) == 1 else page
        return ClaudeCliResult(text, kwargs["model"], 10, 20, 0, 0, 0.1)

    claude = ClaudeCliScriptClient("claude", runner=fake_cli)
    service = YouTubeService(settings, engine, MockProvider(settings), script_client=claude)
    job = service.enqueue("u-be", CreateYouTubeJobIn(prompt="A fox finds a fallen star"))

    renders: list[str] = []

    def fake_compose(self, work_dir, payload, output_path):
        page = (work_dir / "hyperframes" / "index.html").read_text(encoding="utf-8")
        renders.append(strip_cartoon_kit(page))
        if len(renders) == 1:
            raise service_mod.RenderCheckFailed(["[layout/text_occluded] #scene-1 text: hidden"])
        output_path.write_bytes(b"ftypmp42")

    monkeypatch.setattr(service_mod.YouTubeService, "_run_openmontage_compose", fake_compose)
    monkeypatch.setattr(service_mod, "media_duration_seconds", lambda _p: 30.0)
    assert asyncio.run(service.process_one_queued()) is True

    done = service.store.get(job["id"])
    assert done is not None and done["status"] == COMPLETED, done.get("error")
    # D-115: Opus plans the scenes, Fable writes and repairs the page.
    assert models[0] == "claude-opus-5-6" and set(models[1:]) == {"claude-fable-5-2"}
    assert len(prompts) == 3  # plan, page, page fixed after the quality check
    assert "[layout/text_occluded]" in prompts[2]
    assert renders == [page, page]
    assert done["plan_json"]["title"] == "The Fox and the Star"


def test_atelier_call_has_its_own_longer_time_limit(monkeypatch):
    """D-095 (owner report 2026-12-18: the page call took 1062 s for one video and timed out at
    1200 s for another): the Atelier call defaults to 2400 s; other Claude calls keep 600 s."""
    monkeypatch.delenv("CLAUDE_CLI_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("CLAUDE_ATELIER_TIMEOUT_SECONDS", raising=False)
    defaults = WorkerSettings()
    assert defaults.claude_cli_timeout_seconds == 600
    assert defaults.claude_atelier_timeout_seconds == 2400
    monkeypatch.setenv("CLAUDE_ATELIER_TIMEOUT_SECONDS", "3600")
    assert WorkerSettings().claude_atelier_timeout_seconds == 3600
    monkeypatch.setenv("CLAUDE_ATELIER_TIMEOUT_SECONDS", "0")
    with pytest.raises(ValueError, match="CLAUDE_ATELIER_TIMEOUT_SECONDS"):
        WorkerSettings()


def test_worker_keeps_only_the_video_and_cleans_up_after_failure_or_s3(
    database_url, tmp_path, monkeypatch
):
    """Disk cleanup (agreed 2026-12-18): a completed job keeps final.mp4 (and its recipe, D-106);
    once the video is in S3 the local video goes too, deleted only after the upload; a failed job
    leaves no folder; a job whose lease another worker took over is never touched."""
    import openmontage_worker.worker as worker_mod
    from openmontage_worker.runner import RenderOutcome

    engine = create_engine(database_url)
    _seed_user(engine, "u-clean", 500)
    settings = Settings(database_url=database_url, data_dir=tmp_path, youtube_worker_mode="mock")
    service = YouTubeService(settings, engine, MockProvider(settings))
    fail_next: list[bool] = []
    with_recipe: list[bool] = []

    def fake_render(job, work_dir, _settings, _progress=None):
        work_dir.mkdir(parents=True, exist_ok=True)
        (work_dir / "voiceover.wav").write_bytes(b"wav")
        (work_dir / "compose_inputs.json").write_text("{}")
        (work_dir / "hyperframes").mkdir(exist_ok=True)
        (work_dir / "hyperframes" / "index.html").write_text("<html></html>")
        saved = bool(with_recipe)
        if saved:
            (work_dir / "recipe").mkdir(exist_ok=True)
            (work_dir / "recipe" / "index.html").write_text("<html></html>")
        if fail_next and fail_next.pop():
            raise RuntimeError("render broke")
        (work_dir / "final.mp4").write_bytes(b"video")
        return RenderOutcome(work_dir / "final.mp4", 0.0, "mock", recipe_saved=saved)

    monkeypatch.setattr(worker_mod, "render_youtube_job", fake_render)

    def run(worker_settings: WorkerSettings) -> str:
        job = service.enqueue("u-clean", CreateYouTubeJobIn(prompt="Explain how bees make honey"))
        assert StandaloneWorker(worker_settings).run_once() is True
        return str(job["id"])

    local = WorkerSettings(database_url=database_url, data_dir=tmp_path, worker_mode="mock")

    # 1. No S3: the backend serves the video from disk, so only final.mp4 stays.
    job_id = run(local)
    assert service.store.get(job_id)["status"] == COMPLETED
    assert sorted(p.name for p in (tmp_path / "youtube" / job_id).iterdir()) == ["final.mp4"]

    # 2. S3: the folder is deleted, and only after the upload had the file.
    uploads: list[tuple[str, bool]] = []

    class FakeS3:
        def upload_file(self, path, _bucket, key, ExtraArgs=None):  # noqa: N803 - boto3's name
            uploads.append((key, Path(path).is_file()))

    monkeypatch.setattr(worker_mod, "_build_s3_client", lambda _region: FakeS3())
    with_s3 = WorkerSettings(
        database_url=database_url, data_dir=tmp_path, worker_mode="mock", s3_bucket="bucket"
    )
    job_id = run(with_s3)
    done = service.store.get(job_id)
    assert done["status"] == COMPLETED and done["output_key"] and done["output_file"] is None
    assert uploads == [(done["output_key"], True)]
    assert not (tmp_path / "youtube" / job_id).exists()

    # 3. A failed render leaves no folder.
    fail_next.append(True)
    job_id = run(local)
    assert service.store.get(job_id)["status"] == FAILED
    assert not (tmp_path / "youtube" / job_id).exists()

    # 4. A failed upload fails the job and removes the folder too (nothing is served from it).
    class BrokenS3:
        def upload_file(self, *_args, **_kwargs):
            raise OSError("S3 is down")

    monkeypatch.setattr(worker_mod, "_build_s3_client", lambda _region: BrokenS3())
    job_id = run(with_s3)
    assert service.store.get(job_id)["status"] == FAILED
    assert not (tmp_path / "youtube" / job_id).exists()

    # 5. D-106: a recipe kept for edits stays next to the video, and alone when the video is in
    # S3; a failed render keeps no recipe.
    monkeypatch.setattr(worker_mod, "_build_s3_client", lambda _region: FakeS3())
    with_recipe.append(True)
    job_id = run(local)
    assert sorted(p.name for p in (tmp_path / "youtube" / job_id).iterdir()) == [
        "final.mp4",
        "recipe",
    ]
    job_id = run(with_s3)
    assert sorted(p.name for p in (tmp_path / "youtube" / job_id).iterdir()) == ["recipe"]
    fail_next.append(True)
    job_id = run(local)
    assert not (tmp_path / "youtube" / job_id).exists()
    with_recipe.clear()

    # 6. Lease taken over by another worker: this worker deletes only its own attempt's folder.
    def taken_over(job, work_dir, _settings, _progress=None):
        work_dir.mkdir(parents=True)
        (work_dir.parent / "attempt-2").mkdir()
        (work_dir.parent / "attempt-2" / "voiceover.wav").write_bytes(b"theirs")
        with engine.begin() as conn:
            conn.execute(
                text("UPDATE youtube_jobs SET worker_id = 'other', attempts = 2 WHERE id = :id"),
                {"id": job["id"]},
            )
        raise RuntimeError("render broke")

    monkeypatch.setattr(worker_mod, "render_youtube_job", taken_over)
    job_id = run(local)
    assert service.store.get(job_id)["status"] == "rendering"
    folder = tmp_path / "youtube" / job_id
    assert [p.name for p in folder.iterdir()] == ["attempt-2"]
    assert (folder / "attempt-2" / "voiceover.wav").read_bytes() == b"theirs"


def test_mode_migration_adds_column_with_standard_for_old_rows(empty_schema, admin_engine):
    """D-098: migration 0023 adds `mode` to jobs and schedules; existing rows become standard,
    and the database refuses an unknown mode. Downgrade removes it."""
    from sqlalchemy.exc import IntegrityError

    cfg = empty_schema.alembic_config()
    command.upgrade(cfg, "0022")
    schema = empty_schema.name
    now = datetime.now(timezone.utc)
    with admin_engine.begin() as conn:
        conn.execute(
            text(
                f'INSERT INTO "{schema}".users (id, email, name, password_hash, created_at) '
                "VALUES ('u-old', 'old@example.com', 'old', 'hash', :now)"
            ),
            {"now": now},
        )
        conn.execute(
            text(
                f'INSERT INTO "{schema}".youtube_jobs (id, user_id, language, prompt, '
                "credits_held, created_at, updated_at) "
                "VALUES ('j-old', 'u-old', 'English', 'An old job', 25, :now, :now)"
            ),
            {"now": now},
        )
    command.upgrade(cfg, "0023")
    with admin_engine.connect() as conn:
        mode = conn.execute(
            text(f"SELECT mode FROM \"{schema}\".youtube_jobs WHERE id = 'j-old'")
        ).scalar_one()
    assert mode == "standard"
    cols = {c["name"] for c in inspect(admin_engine).get_columns("youtube_schedules", schema)}
    assert "mode" in cols
    with pytest.raises(IntegrityError), admin_engine.begin() as conn:
        conn.execute(text(f"UPDATE \"{schema}\".youtube_jobs SET mode = 'turbo'"))
    command.downgrade(cfg, "0022")
    cols = {c["name"] for c in inspect(admin_engine).get_columns("youtube_jobs", schema)}
    assert "mode" not in cols


def test_modes_are_offered_saved_and_cinematic_is_refused(database_url, tmp_path):
    """D-098: the config lists Standard, Studio and Cinematic (Cinematic not available); a job
    keeps its mode; Cinematic is refused before any credits are held; Studio is offered only
    where the OpenMontage worker makes videos (or in mock mode), never by the in-process one."""
    from app.core.errors import ApiError

    engine = create_engine(database_url)
    _seed_user(engine, "u-mode", 500)
    settings = Settings(database_url=database_url, data_dir=tmp_path, youtube_worker_mode="mock")
    service = YouTubeService(settings, engine, MockProvider(settings))

    modes = {m.id: m for m in service.config().modes}
    assert list(modes) == ["standard", "studio", "cinematic"]
    assert modes["studio"].label == "Studio" and modes["studio"].available
    assert modes["cinematic"].available is False and "Coming soon" in modes["cinematic"].description

    default = service.enqueue("u-mode", CreateYouTubeJobIn(prompt="Explain how rain forms"))
    studio = service.enqueue(
        "u-mode", CreateYouTubeJobIn(prompt="A fox catches a falling star", mode="studio")
    )
    assert default["mode"] == "standard" and studio["mode"] == "studio"
    assert service.to_out(studio).mode == "studio"
    held = ledger.get_wallet(engine, "u-mode").reserved_credits
    assert held == 50  # same price for both today

    with pytest.raises(ApiError) as refused:
        service.enqueue(
            "u-mode", CreateYouTubeJobIn(prompt="A film about the moon", mode="cinematic")
        )
    assert refused.value.status_code == 422 and "mode" in (refused.value.fields or {})
    assert ledger.get_wallet(engine, "u-mode").reserved_credits == held  # nothing held

    in_process_live = YouTubeService(
        Settings(
            database_url=database_url,
            data_dir=tmp_path,
            youtube_worker_mode="openmontage",
            youtube_in_process_worker=True,
        ),
        engine,
        MockProvider(settings),
    )
    assert in_process_live.mode_available("studio") is False
    worker_pool = YouTubeService(
        Settings(
            database_url=database_url,
            data_dir=tmp_path,
            youtube_worker_mode="openmontage",
            youtube_in_process_worker=False,
        ),
        engine,
        MockProvider(settings),
    )
    assert worker_pool.mode_available("studio") is True


def test_worker_makes_standard_jobs_the_single_call_way_and_cinematic_needs_a_gpu(
    tmp_path, monkeypatch
):
    """D-098: the job's mode picks the path. Studio goes to the agent, standard never does, and
    a cinematic job that somehow reaches the worker fails instead of being made another way."""
    import openmontage_worker.runner as runner_mod

    calls: list[str] = []

    def fake_agent(job, *_args, **_kwargs):
        calls.append(f"agent:{job['id']}")
        raise RuntimeError("stop here")

    def fake_plan(**kwargs):
        assert kwargs["model"] == "claude-opus-5-6"  # D-115: scene breakdown
        calls.append("single-call")
        raise RuntimeError("stop here")

    monkeypatch.setattr(runner_mod, "_render_with_agent", fake_agent)
    monkeypatch.setattr(runner_mod, "plan_scenes_sync", fake_plan)
    settings = WorkerSettings(data_dir=tmp_path, worker_mode="openmontage")
    base = {"tier": "standard", "target_duration_seconds": 30, "prompt": "A short story here"}

    for job in (
        {**base, "id": "j-studio", "mode": "studio"},
        {**base, "id": "j-standard", "mode": "standard"},
        {**base, "id": "j-old"},  # a row from before the mode column
    ):
        with pytest.raises(RuntimeError, match="stop here"):
            render_youtube_job(job, tmp_path / job["id"], settings)
    assert calls == ["agent:j-studio", "single-call", "single-call"]

    # Cinematic on a worker without a GPU setting fails at once (D-099), never on the CPU.
    with pytest.raises(RuntimeError, match="needs a GPU"):
        render_youtube_job({**base, "id": "j-cine", "mode": "cinematic"}, tmp_path / "c", settings)
    assert calls == ["agent:j-studio", "single-call", "single-call"]


def test_cinematic_is_offered_only_when_switched_on(database_url, tmp_path):
    """D-099: Cinematic stays "Coming soon" and refused until YT_CINEMATIC_ENABLED is set; then
    it is offered without "Coming soon" and a Cinematic job is queued and kept as cinematic."""
    from app.core.errors import ApiError

    engine = create_engine(database_url)
    _seed_user(engine, "u-cine", 500)
    off = Settings(database_url=database_url, data_dir=tmp_path, youtube_worker_mode="mock")
    assert off.youtube_cinematic_enabled is False
    service_off = YouTubeService(off, engine, MockProvider(off))
    cine_off = {m.id: m for m in service_off.config().modes}["cinematic"]
    assert cine_off.available is False and cine_off.description.endswith("Coming soon.")
    with pytest.raises(ApiError):
        service_off.enqueue(
            "u-cine", CreateYouTubeJobIn(prompt="A film about the moon", mode="cinematic")
        )

    on = Settings(
        database_url=database_url,
        data_dir=tmp_path,
        youtube_worker_mode="mock",
        youtube_cinematic_enabled=True,
    )
    service_on = YouTubeService(on, engine, MockProvider(on))
    cine_on = {m.id: m for m in service_on.config().modes}["cinematic"]
    assert cine_on.available is True and "Coming soon" not in cine_on.description
    job = service_on.enqueue(
        "u-cine", CreateYouTubeJobIn(prompt="A film about the moon", mode="cinematic")
    )
    assert job["mode"] == "cinematic"
    # Switched on but the backend makes videos itself (no agent there): still not offered.
    in_process = YouTubeService(
        Settings(
            database_url=database_url,
            data_dir=tmp_path,
            youtube_worker_mode="openmontage",
            youtube_in_process_worker=True,
            youtube_cinematic_enabled=True,
        ),
        engine,
        MockProvider(on),
    )
    assert in_process.mode_available("cinematic") is False
