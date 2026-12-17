"""M5.6 preset voices on `POST /jobs` (T-580; R-89, D-071). Mock only: a recording provider
double captures exactly what the service passes to voice generation. Real fal.ai behaviour is
NOT tested here."""

import time
from dataclasses import replace
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text

from app.core.config import Settings
from app.main import create_app
from app.providers import MockProvider, ProviderError
from tests.conftest import CONSENT_FORM

HTTPS = "https://testserver"
SCRIPTS = {
    "English": "Hello there, this is my video.",
    "Hindi": "नमस्ते, यह मेरा वीडियो है।",
    "Punjabi": "ਸਤ ਸ੍ਰੀ ਅਕਾਲ, ਇਹ ਮੇਰੀ ਵੀਡੀਓ ਹੈ।",
}


def png() -> bytes:
    out = BytesIO()
    Image.new("RGB", (512, 512), "teal").save(out, "PNG")
    return out.getvalue()


class Recorder(MockProvider):
    """Records every `synthesize_speech` call exactly as it was made."""

    def __init__(self, settings):
        super().__init__(settings)
        self.calls: list[tuple[tuple, dict]] = []

    async def synthesize_speech(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return await super().synthesize_speech(*args, **kwargs)


class Refusing(Recorder):
    async def synthesize_speech(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        raise ProviderError("Voice generation failed: refused")


class Broken(Recorder):
    async def synthesize_speech(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        raise RuntimeError("connection reset mid-call")


@pytest.fixture
def settings(tmp_path, database_url):
    return replace(
        Settings(),
        provider="mock",
        data_dir=tmp_path,
        database_url=database_url,
        poll_interval_seconds=0.05,
    )


def started(settings, provider):
    return TestClient(create_app(settings, provider=provider, start_poller=True), base_url=HTTPS)


def fund(client, sign_up, grant):
    grant(client, sign_up(client), 1000)


def post(client, language="English", **form):
    return client.post(
        "/api/v1/jobs",
        files={"image": ("me.png", png(), "image/png")},
        data={"script": SCRIPTS[language], "language": language, **CONSENT_FORM, **form},
    )


def wait_for(client, job_id, status, seconds=30):
    deadline = time.monotonic() + seconds
    state = {}
    while time.monotonic() < deadline:
        state = client.get(f"/api/v1/jobs/{job_id}").json()
        if state["status"] == status:
            return state
        time.sleep(0.05)
    raise AssertionError(f"job never reached {status}: {state}")


def rows(client, sql: str) -> list:
    engine = client.app.state.service.store.engine
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(text(sql)).all()]


def snapshot(client, settings) -> tuple:
    return (
        rows(client, "SELECT count(*) FROM jobs"),
        rows(client, "SELECT count(*) FROM ledger_entries"),
        sorted(p.name for p in settings.jobs_dir.glob("*")),
    )


# The six pairs checked since M5.6, then every other catalogue preset once, with the language
# rotating, so all 30 preset ids go through `POST /jobs` to a finished video.
_ORIGINAL_PAIRS = [
    ("kore", "English"),
    ("puck", "Hindi"),
    ("kore", "Punjabi"),
    ("charon", "English"),
    ("aoede", "Hindi"),
    ("puck", "Punjabi"),
]
_LANGUAGES = ("English", "Hindi", "Punjabi")
_REST = [p.id for p in Settings().voice_presets if p.id not in {i for i, _ in _ORIGINAL_PAIRS}]
PRESET_PAIRS = _ORIGINAL_PAIRS + [
    (preset_id, _LANGUAGES[n % len(_LANGUAGES)]) for n, preset_id in enumerate(_REST)
]


def test_the_job_pairs_cover_every_catalogue_preset():
    """R-89: the parametrised job test below runs each of the 30 preset ids at least once."""
    covered = {preset_id for preset_id, _ in PRESET_PAIRS}
    assert covered == {p.id for p in Settings().voice_presets} and len(covered) == 30
    assert PRESET_PAIRS[:6] == _ORIGINAL_PAIRS
    assert {language for _, language in PRESET_PAIRS} == set(_LANGUAGES)


@pytest.mark.parametrize("preset_id, language", PRESET_PAIRS)
def test_preset_reaches_the_provider_once_and_job_completes(
    settings, sign_up, grant, preset_id, language
):
    provider = Recorder(settings)
    with started(settings, provider) as client:
        fund(client, sign_up, grant)
        r = post(client, language, voice_kind="preset", voice_preset_id=preset_id)
        assert r.status_code == 201, r.text
        job = r.json()
        assert job["status"] == "audio_generating"
        assert job["voice_kind"] == "preset" and job["voice_preset_id"] == preset_id
        state = wait_for(client, job["id"], "audio_ready")
        assert state["voice_kind"] == "preset" and state["voice_preset_id"] == preset_id
        expected = settings.preset_by_id(preset_id).provider_voice
        assert provider.calls == [((SCRIPTS[language], language), {"preset_voice": expected})]
        assert sorted(rows(client, "SELECT kind, credits FROM ledger_entries")) == [
            ("grant", 1000),
            ("voice_charge", -10),
        ]
        assert state["voice_credits"] == 10 and state["charged_credits"] == 10
        approved = client.post(f"/api/v1/jobs/{job['id']}/approve")
        assert approved.status_code == 200, approved.text
        done = wait_for(client, job["id"], "completed")
        assert done["voice_kind"] == "preset" and done["video_url"]
        assert len(provider.calls) == 1  # approving made no second voice


def test_default_flow_passes_two_positional_arguments(settings, sign_up, grant):
    provider = Recorder(settings)
    with started(settings, provider) as client:
        fund(client, sign_up, grant)
        job = post(client).json()
        state = wait_for(client, job["id"], "audio_ready")
        assert state["voice_kind"] is None and state["voice_preset_id"] is None
        assert provider.calls == [((SCRIPTS["English"], "English"), {})]
        assert state["charged_credits"] == 10


@pytest.mark.parametrize("provider_class, flagged", [(Refusing, False), (Broken, True)])
def test_failure_with_a_preset_returns_the_charge_without_retry(
    settings, sign_up, grant, provider_class, flagged
):
    provider = provider_class(settings)
    with started(settings, provider) as client:
        fund(client, sign_up, grant)
        job = post(client, voice_kind="preset", voice_preset_id="kore").json()
        state = wait_for(client, job["id"], "failed")
        assert state["needs_review"] is flagged
        assert state["charged_credits"] == 0
        assert rows(client, "SELECT balance_credits FROM wallets") == [(1000,)]
        time.sleep(0.3)
        assert len(provider.calls) == 1  # a paid call is never retried


def test_preset_removed_before_generation_fails_without_a_provider_call(settings, sign_up, grant):
    provider = Recorder(settings)
    with started(settings, provider) as client:
        fund(client, sign_up, grant)
        # The route still knows kore; the service sees a catalogue that no longer has it.
        service = client.app.state.service
        service.settings = replace(
            service.settings,
            voice_presets=tuple(p for p in settings.voice_presets if p.id != "kore"),
        )
        job = post(client, voice_kind="preset", voice_preset_id="kore").json()
        state = wait_for(client, job["id"], "failed")
        assert provider.calls == []
        assert "no longer available" in state["error"]
        assert state["charged_credits"] == 0
        assert rows(client, "SELECT balance_credits FROM wallets") == [(1000,)]


@pytest.mark.parametrize(
    "form",
    [{"voice_kind": "preset"}, {"voice_kind": "preset", "voice_preset_id": "nobody"}],
)
def test_unknown_or_missing_preset_leaves_nothing(settings, sign_up, grant, form):
    provider = Recorder(settings)
    with started(settings, provider) as client:
        fund(client, sign_up, grant)
        before = snapshot(client, settings)
        r = post(client, **form)
        assert r.status_code == 422 and r.json()["code"] == "voice_not_available"
        assert snapshot(client, settings) == before
        assert provider.calls == []


def test_mock_audio_differs_between_presets(settings, sign_up, grant):
    audio = {}
    with started(settings, Recorder(settings)) as client:
        fund(client, sign_up, grant)
        for preset_id in ("kore", "puck"):
            job = post(client, voice_kind="preset", voice_preset_id=preset_id).json()
            wait_for(client, job["id"], "audio_ready")
            audio[preset_id] = client.get(f"/api/v1/jobs/{job['id']}/audio").content
    assert audio["kore"] != audio["puck"]


def test_all_ninety_preset_language_combinations_and_unsupported_language(settings, sign_up, grant):
    """US-038 (R-89): every preset-language combination (30 x 3 = 90) generates audio with the
    selected voice; an unsupported language returns 422 and charges nothing."""
    provider = Recorder(settings)
    with started(settings, provider) as client:
        grant(client, sign_up(client), 2000)
        bad = post(client, "English", voice_kind="preset", voice_preset_id="kore")
        assert bad.status_code == 201
        wait_for(client, bad.json()["id"], "audio_ready")

        unsupported = client.post(
            "/api/v1/jobs",
            files={"image": ("me.png", png(), "image/png")},
            data={
                "script": "Hello there.",
                "language": "Tamil",
                **CONSENT_FORM,
                "voice_kind": "preset",
                "voice_preset_id": "kore",
            },
        )
        assert unsupported.status_code == 422
        # The jobs API answers a bad language with `invalid_input` (as test_api.py checks).
        assert unsupported.json()["code"] == "invalid_input"
        assert "language" in unsupported.json()["fields"]

        provider.calls.clear()
        expected_calls = []
        for preset in settings.voice_presets:
            for language in _LANGUAGES:
                r = post(client, language, voice_kind="preset", voice_preset_id=preset.id)
                assert r.status_code == 201, f"{preset.id}/{language}: {r.text}"
                job = r.json()
                assert job["voice_kind"] == "preset"
                assert job["voice_preset_id"] == preset.id
                assert job["voice_name"] == preset.name
                state = wait_for(client, job["id"], "audio_ready")
                assert state["voice_preset_id"] == preset.id
                audio_res = client.get(f"/api/v1/jobs/{job['id']}/audio")
                assert audio_res.status_code == 200 and audio_res.content[:4] == b"RIFF"
                expected_calls.append(
                    ((SCRIPTS[language], language), {"preset_voice": preset.provider_voice})
                )
        assert provider.calls == expected_calls
