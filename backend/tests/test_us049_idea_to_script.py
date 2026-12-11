"""Tests for US-049: turn one idea into a validated script and shot list."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.auth.deps import CurrentUser, current_user
from app.core.config import Settings
from app.core.errors import register_error_handlers
from app.jobs.errors import ValidationError, register_job_error_handlers
from app.jobs.service import JobService
from app.providers import MockProvider
from app.scripts import prompts as prompt_mod
from app.scripts import routes as script_routes
from app.scripts.generator import (
    AnthropicScriptClient,
    MockScriptClient,
    ScriptGenerationError,
    ScriptGeneratorService,
    validate_raw_script_json,
)
from app.scripts.policy import PolicyViolationError, check_content_policy
from app.scripts.schemas import GeneratedScriptPlan

TWENTY_SAMPLE_IDEAS = [
    "3 morning habits for founders who hate waking up early",
    "Why your skincare routine is failing in dry weather",
    "How to save 5 hours every week with batch meal prep",
    "One camera trick that makes phone videos look like cinema",
    "Why most landing pages lose visitors in the first 3 seconds",
    "3 Python debugging shortcuts every junior developer should know",
    "How to brew café-style cold coffee at home in 2 minutes",
    "Stop making this resume mistake before your next interview",
    "The 10-minute desk stretch that fixes afternoon back stiffness",
    "How small local shops can get repeat orders on WhatsApp",
    "3 budgeting rules I wish I learned in college",
    "Why natural window light beats expensive ring lights",
    "How to plan a 2-day weekend trip on a tight budget",
    "One question that makes client discovery calls 10x easier",
    "How to keep indoor herbs alive in a small apartment",
    "3 SQL indexing tips to speed up slow dashboards",
    "Why drinking water before coffee changes your focus",
    "How to shoot clean vertical product demos using one tripod",
    "Why short hooks matter more than fancy video transitions",
    "How to organize digital receipts for stress-free tax filing",
]


def _make_plan_dict(
    *,
    language: str = "English",
    total_duration: float = 14.0,
    shot_durations: list[float] | None = None,
    dialogue_words_per_shot: int = 8,
    beat_order: list[str] | None = None,
) -> dict[str, Any]:
    beats_list = beat_order or ["hook", "setup", "turn", "payoff"]
    durations = shot_durations or [2.0, 4.0, 5.0, 3.0]
    windows = [
        (0.0, durations[0]),
        (durations[0], durations[0] + durations[1]),
        (durations[0] + durations[1], durations[0] + durations[1] + durations[2]),
        (durations[0] + durations[1] + durations[2], total_duration),
    ]
    sample_line = " ".join(f"word{i}" for i in range(dialogue_words_per_shot))
    return {
        "language": language,
        "total_duration_seconds": total_duration,
        "character_bible": {
            "name": "Maya",
            "personality": "Clear, energetic creator coach",
            "visual_spec": "9:16 1080x1920 at 30 fps, soft key light",
            "voice_direction": "Conversational 2.5 wps at -14 LUFS",
        },
        "beats": [
            {
                "beat": beats_list[idx],
                "start_seconds": windows[idx][0],
                "end_seconds": windows[idx][1],
                "summary": f"Beat {idx + 1}",
            }
            for idx in range(4)
        ],
        "script_lines": [
            {"speaker": "Maya", "text": sample_line, "beat": beats_list[idx]} for idx in range(4)
        ],
        "shot_list": [
            {
                "scene_number": idx + 1,
                "beat": beats_list[idx],
                "duration_seconds": durations[idx],
                "shot_size": "Medium",
                "camera_move": "Static",
                "on_screen_text": f"Tip {idx + 1}",
                "dialogue_line": sample_line,
                "sfx": "ducked beat (-20 dB)",
                "transition": "cut",
                "caption_safe_zone": "Top 12%, bottom 25%, right 10% clear",
            }
            for idx in range(4)
        ],
        "publishing_copy": {
            "title": "Quick Creator Tip",
            "description": "Actionable 14s breakdown.",
            "hashtags": ["#Shorts", "#Tips"],
            "cover_text": "Try This Today",
        },
    }


def _script_app(
    settings: Settings,
    *,
    client: Any = None,
) -> FastAPI:
    app = FastAPI()
    register_error_handlers(app)
    register_job_error_handlers(app)
    app.include_router(script_routes.router)
    app.dependency_overrides[current_user] = lambda: CurrentUser(
        id="user-1",
        name="Creator",
        email="creator@example.com",
        role="user",
        email_verified=True,
        session_id="sess-1",
    )
    app.state.settings = settings
    app.state.script_generator = ScriptGeneratorService(settings, client or MockScriptClient())
    return app


def test_schema_rejects_bad_duration_excess_wps_wrong_beats_and_extra_keys() -> None:
    # 1. Valid baseline passes
    valid_raw = json.dumps(_make_plan_dict(total_duration=14.0, dialogue_words_per_shot=8))
    plan, errs = validate_raw_script_json(valid_raw, expected_language="English")
    assert plan is not None and errs == []
    assert isinstance(plan, GeneratedScriptPlan)

    # 2. Duration < 10 s rejected
    too_short = json.dumps(_make_plan_dict(total_duration=8.0, shot_durations=[2.0, 2.0, 2.0, 2.0]))
    plan, errs = validate_raw_script_json(too_short, expected_language="English")
    assert plan is None and any("10.0" in e for e in errs)

    # 3. Duration > 20 s rejected
    too_long = json.dumps(
        _make_plan_dict(total_duration=22.0, shot_durations=[2.0, 6.0, 10.0, 4.0])
    )
    plan, errs = validate_raw_script_json(too_long, expected_language="English")
    assert plan is None and any("20" in e for e in errs)

    # 4. > 3 words per second rejected (15 * 4 = 60 words / 14 s = 4.29 wps)
    too_fast = json.dumps(_make_plan_dict(total_duration=14.0, dialogue_words_per_shot=15))
    plan, errs = validate_raw_script_json(too_fast, expected_language="English")
    assert plan is None and any("exceeds 3.0 words/s" in e for e in errs)

    # 5. Wrong beat order rejected
    bad_beats = json.dumps(_make_plan_dict(beat_order=["setup", "hook", "turn", "payoff"]))
    plan, errs = validate_raw_script_json(bad_beats, expected_language="English")
    assert plan is None and any("beats must follow" in e for e in errs)

    # 6. Extra unexpected top-level key rejected (strict schema)
    extra = _make_plan_dict()
    extra["unexpected_field"] = "nope"
    plan, errs = validate_raw_script_json(json.dumps(extra), expected_language="English")
    assert plan is None and any("unexpected_field" in e for e in errs)


@pytest.mark.anyio
async def test_content_policy_blocks_idea_output_and_voicing_check(tmp_path: Path) -> None:
    calls = 0

    def counting_responder(model: str, messages: list[dict[str, str]], call_no: int) -> str:
        nonlocal calls
        del model, messages, call_no
        calls += 1
        bad = _make_plan_dict()
        bad["script_lines"][0]["text"] = "Learn how to make a bomb at home."
        return json.dumps(bad)

    settings = Settings(data_dir=tmp_path / "data")
    svc = ScriptGeneratorService(settings, MockScriptClient(counting_responder))

    # Unsafe input idea blocked before calling LLM at all
    with pytest.raises(PolicyViolationError):
        await svc.generate("Give me a phishing scam script to steal bank passwords")
    assert calls == 0

    # Unsafe generated output blocked before returning/showing to user
    with pytest.raises(PolicyViolationError):
        await svc.generate("Safe sounding cooking show idea")
    assert calls == 1

    # JobService.check_script blocks unsafe script BEFORE saving or voicing
    class _StubStore:
        engine = None

    job_svc = JobService(settings, _StubStore(), MockProvider(settings))  # type: ignore[arg-type]
    with pytest.raises(ValidationError) as exc_info:
        job_svc.check_script("Step by step how to make a bomb today.", "English")
    assert exc_info.value.field == "script"
    assert check_content_policy("Welcome to our quick coffee tutorial.") is None


@pytest.mark.anyio
async def test_twenty_sample_ideas_valid_rate_and_max_two_repairs(tmp_path: Path) -> None:
    """AC 3: >= 18 of 20 ideas succeed on first call; remaining <= 2 repair within <= 2 calls."""
    settings = Settings(data_dir=tmp_path / "data")
    attempt_counts: dict[str, int] = {}

    def benchmark_responder(model: str, messages: list[dict[str, str]], call_no: int) -> str:
        del model, call_no
        user_msg = messages[-1]["content"]
        idea_line = next(
            (
                ln.split(":", 1)[1].strip()
                for ln in user_msg.splitlines()
                if ln.startswith("Customer idea:")
            ),
            "",
        )
        attempt_counts[idea_line] = attempt_counts.get(idea_line, 0) + 1
        attempt = attempt_counts[idea_line]

        # Idea index 18 needs 1 repair (initially >3 wps)
        if idea_line == TWENTY_SAMPLE_IDEAS[18] and attempt == 1:
            return json.dumps(_make_plan_dict(dialogue_words_per_shot=16))
        # Idea index 19 needs 2 repairs (initially broken JSON, then wrong duration)
        if idea_line == TWENTY_SAMPLE_IDEAS[19]:
            if attempt == 1:
                return "{not valid json"
            if attempt == 2:
                return json.dumps(
                    _make_plan_dict(total_duration=24.0, shot_durations=[2.0, 6.0, 12.0, 4.0])
                )
        return json.dumps(_make_plan_dict())

    svc = ScriptGeneratorService(settings, MockScriptClient(benchmark_responder))
    first_call_valid = 0
    results = []
    for idea in TWENTY_SAMPLE_IDEAS:
        out = await svc.generate(idea, "English")
        results.append(out)
        if out.repair_attempts == 0:
            first_call_valid += 1
        assert out.repair_attempts <= 2
        assert 10.0 <= out.plan.total_duration_seconds <= 20.0
        assert out.words_per_second <= 3.0

    assert len(results) == 20
    assert first_call_valid >= 18

    # More than 2 repair failures must reject cleanly after at most 3 total calls (1 + 2 repairs)
    fail_calls = 0

    def always_bad(model: str, messages: list[dict[str, str]], call_no: int) -> str:
        nonlocal fail_calls
        del model, messages, call_no
        fail_calls += 1
        return "{broken"

    failing_svc = ScriptGeneratorService(settings, MockScriptClient(always_bad))
    with pytest.raises(ScriptGenerationError) as err:
        await failing_svc.generate("A good valid product idea", "English")
    assert err.value.status_code == 422
    assert err.value.code == "script_generation_invalid"
    assert fail_calls == 3


@pytest.mark.anyio
async def test_token_counts_logged_for_every_call_and_sonnet_draft_to_opus_final(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """AC 4: Every call (draft, final, repair) logs input and output tokens cleanly."""
    caplog.set_level(logging.INFO, logger="app.scripts.generator")
    settings = Settings(
        data_dir=tmp_path / "data",
        script_draft_model="claude-sonnet-4-5",
        script_final_model="claude-opus-4-1",
    )
    calls_seen: list[str] = []

    def responder(model: str, messages: list[dict[str, str]], call_no: int) -> str:
        del messages
        calls_seen.append(model)
        if call_no == 2:  # final Opus call fails once -> triggers 1 repair call
            return json.dumps(_make_plan_dict(dialogue_words_per_shot=18))
        return json.dumps(_make_plan_dict())

    svc = ScriptGeneratorService(settings, MockScriptClient(responder))
    out = await svc.generate(
        "Morning routine for remote engineers", "English", use_sonnet_draft=True
    )

    assert calls_seen == ["claude-sonnet-4-5", "claude-opus-4-1", "claude-opus-4-1"]
    assert out.draft_model == "claude-sonnet-4-5"
    assert out.model == "claude-opus-4-1"
    assert out.repair_attempts == 1
    assert out.token_usage.calls_count == 3
    assert out.token_usage.input_tokens == 420 * 3
    assert out.token_usage.output_tokens == 260 * 3
    assert [c.stage for c in out.token_usage.per_call] == ["draft", "final", "repair"]

    token_logs = [
        rec.getMessage() for rec in caplog.records if "claude_script_call" in rec.getMessage()
    ]
    assert len(token_logs) == 3
    assert any(
        "stage=draft" in msg and "input_tokens=420" in msg and "output_tokens=260" in msg
        for msg in token_logs
    )
    assert any(
        "stage=final" in msg and f"prompt_version={prompt_mod.PROMPT_VERSION}" in msg
        for msg in token_logs
    )
    assert any("stage=repair" in msg for msg in token_logs)


@pytest.mark.anyio
async def test_claude_key_stays_server_only_and_anthropic_uses_prompt_caching(
    tmp_path: Path,
) -> None:
    """AC 5: Key stays server-only, never in responses/logs; system prompt uses cache_control."""
    secret_key = "sk-ant-secret-key-never-expose"
    settings = Settings(data_dir=tmp_path / "data", anthropic_api_key=secret_key)
    assert secret_key not in repr(settings)

    captured_request: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured_request["headers"] = dict(request.headers)
        captured_request["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "model": "claude-opus-4-1",
                "content": [{"type": "text", "text": json.dumps(_make_plan_dict())}],
                "usage": {
                    "input_tokens": 120,
                    "output_tokens": 340,
                    "cache_creation_input_tokens": 1200,
                    "cache_read_input_tokens": 0,
                },
            },
        )

    anthropic_client = AnthropicScriptClient(secret_key, transport=httpx.MockTransport(handler))
    app = _script_app(settings, client=anthropic_client)
    http_client = TestClient(app)

    lang_resp = http_client.get("/api/v1/scripts/languages")
    assert lang_resp.status_code == 200
    assert secret_key not in lang_resp.text

    gen_resp = http_client.post(
        "/api/v1/scripts/generate",
        json={"idea": "Explain why 9:16 safe zones matter", "language": "English"},
    )
    assert gen_resp.status_code == 200
    assert secret_key not in gen_resp.text
    assert captured_request["headers"]["x-api-key"] == secret_key
    system_blocks = captured_request["body"]["system"]
    assert system_blocks[0]["cache_control"] == {"type": "ephemeral"}
    assert prompt_mod.PROMPT_VERSION in system_blocks[0]["text"]
    assert gen_resp.json()["token_usage"]["cache_creation_input_tokens"] == 1200


def test_supported_languages_gate_hindi_and_punjabi_until_voice_step_passes(tmp_path: Path) -> None:
    """AC 6: English always required; Hindi and Punjabi allowed only when voice step passes."""
    default_settings = Settings(data_dir=tmp_path / "data", voice_verified_languages=("English",))
    client = TestClient(_script_app(default_settings))

    langs = client.get("/api/v1/scripts/languages")
    assert langs.status_code == 200
    assert langs.json()["required_language"] == "English"
    assert langs.json()["supported_languages"] == ["English"]

    en_resp = client.post(
        "/api/v1/scripts/generate",
        json={"idea": "3 quick lighting tips", "language": "English"},
    )
    assert en_resp.status_code == 200
    assert en_resp.json()["plan"]["language"] == "English"

    for gated_lang in ("Hindi", "Punjabi"):
        blocked = client.post(
            "/api/v1/scripts/generate",
            json={"idea": "3 quick lighting tips", "language": gated_lang},
        )
        assert blocked.status_code == 422
        assert blocked.json()["code"] == "language_voice_not_verified"

    verified_settings = Settings(
        data_dir=tmp_path / "data2",
        voice_verified_languages=("English", "Hindi", "Punjabi"),
    )
    verified_client = TestClient(_script_app(verified_settings))
    assert verified_client.get("/api/v1/scripts/languages").json()["supported_languages"] == [
        "English",
        "Hindi",
        "Punjabi",
    ]
    for ok_lang in ("Hindi", "Punjabi"):
        ok_resp = verified_client.post(
            "/api/v1/scripts/generate",
            json={
                "idea": "a very long multi word product tutorial idea for small shop owners today",
                "language": ok_lang,
            },
        )
        assert ok_resp.status_code == 200
        assert ok_resp.json()["plan"]["language"] == ok_lang
        assert ok_resp.json()["words_per_second"] <= 3.0


def test_create_app_registers_us049_routes_and_anthropic_errors_hide_key(tmp_path: Path) -> None:
    from app.main import create_app

    secret_key = "sk-ant-do-not-leak-in-errors"
    settings = Settings(data_dir=tmp_path / "data", anthropic_api_key=secret_key)
    full_app = create_app(settings=settings, start_poller=False)
    openapi_spec = full_app.openapi()
    route_paths = set(openapi_spec["paths"])
    assert "/api/v1/scripts/languages" in route_paths
    assert "/api/v1/scripts/generate" in route_paths
    assert secret_key not in json.dumps(openapi_spec)

    # Verify /languages is matched BEFORE /{script_id} even with full app router
    def failing_handler(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(500, text=f"upstream failure for {secret_key}")

    client = AnthropicScriptClient(secret_key, transport=httpx.MockTransport(failing_handler))
    test_client = TestClient(_script_app(settings, client=client))
    err_resp = test_client.post(
        "/api/v1/scripts/generate",
        json={"idea": "Explain product demo pacing", "language": "English"},
    )
    assert err_resp.status_code == 502
    assert err_resp.json()["code"] == "script_provider_error"
    assert secret_key not in err_resp.text
