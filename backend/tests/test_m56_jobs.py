"""M5.6 voice choice on the jobs routes (T-577; R-89, R-91, R-92; D-072, D-073). Mock only.

Covers `voice_options` in `GET /config` and the spoken-script path of `POST /jobs`. Recordings are
made with ffmpeg, as tests/test_recording.py does. Preset voice generation is T-580's.
"""

import shutil
import subprocess
import time
from dataclasses import replace
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text

from app.core.config import Settings
from app.jobs.service import video_price
from app.main import create_app
from tests.conftest import CONSENT_FORM

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg and ffprobe are needed to make test recordings",
)

HTTPS = "https://testserver"
PUNJABI = "ਸਤ ਸ੍ਰੀ ਅਕਾਲ, ਇਹ ਮੇਰੀ ਵੀਡੀਓ ਹੈ।"
VERSION = Settings().voice_consent_version
SPOKEN = {"voice_kind": "spoken", "voice_consent": "true", "voice_consent_version": VERSION}
CREDITS = 1000


def png() -> bytes:
    out = BytesIO()
    Image.new("RGB", (512, 512), "teal").save(out, "PNG")
    return out.getvalue()


def recording(path: Path, seconds: float) -> bytes:
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=44100:duration={seconds}",
            "-ac", "1", "-c:a", "pcm_s16le", str(path),
        ],
        check=True,
        stdin=subprocess.DEVNULL,
    )  # fmt: skip
    return path.read_bytes()


@pytest.fixture
def settings(tmp_path, database_url):
    return replace(
        Settings(),
        provider="mock",
        data_dir=tmp_path,
        database_url=database_url,
        max_audio_seconds=10.0,
        max_recording_mb=2,
        poll_interval_seconds=0.05,
    )


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings, start_poller=True), base_url=HTTPS) as c:
        yield c


@pytest.fixture
def wav3(tmp_path) -> bytes:
    return recording(tmp_path / "three.wav", 3.0)


def post(client, *, recording_bytes=None, script=PUNJABI, language="Punjabi", **form):
    files = {"image": ("me.png", png(), "image/png")}
    if recording_bytes is not None:
        files["voice_recording"] = ("voice.wav", recording_bytes, "audio/wav")
    data = {**CONSENT_FORM, "language": language, **form}
    if script is not None:
        data["script"] = script
    return client.post("/api/v1/jobs", files=files, data=data)


def count(client, sql: str) -> int:
    engine = client.app.state.service.store.engine
    with engine.connect() as conn:
        return conn.execute(text(sql)).scalar_one()


def snapshot(client, settings) -> tuple:
    return (
        count(client, "SELECT count(*) FROM jobs"),
        count(client, "SELECT count(*) FROM ledger_entries"),
        count(client, "SELECT count(*) FROM scripts"),
        sorted(p.name for p in settings.jobs_dir.glob("*")),
    )


@pytest.fixture
def funded(client, sign_up, grant):
    grant(client, sign_up(client), CREDITS)
    return client


# ---- GET /config: voice_options ----------------------------------------------


def test_config_lists_all_thirty_presets_with_gender_and_style(client, settings):
    options = client.get("/api/v1/config").json()["voice_options"]
    presets = options["presets"]
    assert len(presets) == 30
    assert [p["id"] for p in presets] == [p.id for p in settings.voice_presets]
    assert [p["gender"] for p in presets].count("female") == 14
    assert [p["gender"] for p in presets].count("male") == 16
    by_id = {p["id"]: p for p in presets}
    for i in ("kore", "zephyr", "aoede", "leda", "despina", "achernar", "vindemiatrix"):
        assert by_id[i]["gender"] == "female"
    for i in ("puck", "charon", "fenrir", "orus", "achird", "algenib", "zubenelgenubi"):
        assert by_id[i]["gender"] == "male"
    assert by_id["kore"]["name"] == "Kore" and by_id["kore"]["style"] == "Firm"
    assert by_id["zubenelgenubi"]["style"] == "Casual"
    for p in presets:
        assert p["style"]  # every catalogue voice carries the provider's description
        assert p["languages"] == list(settings.languages)
        assert p["sample_languages"] == []  # no clip has been made
    assert options["sample_texts"] == settings.voice_sample_texts
    assert options["spoken"] == {
        "languages": ["Punjabi"],
        "consent_text": settings.voice_consent_text,
        "consent_version": settings.voice_consent_version,
        "max_seconds": settings.max_audio_seconds,
    }


def test_config_sample_languages_come_from_files_on_disk(client, settings):
    for preset, language in (("kore", "English"), ("kore", "Punjabi"), ("puck", "Hindi")):
        folder = settings.voice_samples_dir / preset
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{language}.wav").write_bytes(b"RIFF")
    presets = {p["id"]: p for p in client.get("/api/v1/config").json()["voice_options"]["presets"]}
    assert presets["kore"]["sample_languages"] == [
        lang for lang in settings.languages if lang in ("English", "Punjabi")
    ]
    assert presets["puck"]["sample_languages"] == ["Hindi"]
    assert presets["zephyr"]["sample_languages"] == []


# ---- no voice fields: unchanged ------------------------------------------------


def test_default_flow_is_unchanged(funded):
    r = post(funded, script="Hello there.", language="English")
    assert r.status_code == 201, r.text
    job = r.json()
    assert job["status"] == "audio_generating"
    assert job["voice_kind"] is None and job["voice_preset_id"] is None
    assert job["charged_credits"] == 10 and job["voice_credits"] == 10


# ---- refusals leave nothing -----------------------------------------------------


@pytest.mark.parametrize(
    "form, status, code, field",
    [
        ({"voice_kind": "robot"}, 422, "validation_error", "voice_kind"),
        ({"voice_kind": "spoken", "voice_from_job_id": "x"}, 422, "validation_error", "voice_kind"),
        ({"voice_preset_id": "kore"}, 422, "validation_error", "voice_kind"),
        ({"voice_consent": "true"}, 422, "validation_error", "voice_kind"),
        ({"voice_consent_version": VERSION}, 422, "validation_error", "voice_kind"),
        # M5.7 (T-591): built; without my_voice_id it is refused.
        ({"voice_kind": "my_voice"}, 422, "validation_error", "my_voice_id"),
        ({"voice_kind": "preset"}, 422, "voice_not_available", "voice_preset_id"),
        (
            {"voice_kind": "preset", "voice_preset_id": "nobody"},
            422,
            "voice_not_available",
            "voice_preset_id",
        ),
    ],
)
def test_voice_kind_refusals(funded, settings, wav3, form, status, code, field):
    before = snapshot(funded, settings)
    r = post(funded, recording_bytes=wav3, **form)
    assert r.status_code == status, r.text
    assert r.json()["code"] == code
    if field:
        assert list(r.json()["fields"]) == [field]
    assert snapshot(funded, settings) == before


def test_voice_recording_without_voice_kind_is_refused(funded, settings, wav3):
    before = snapshot(funded, settings)
    r = post(funded, recording_bytes=wav3)
    assert r.status_code == 422 and r.json()["code"] == "validation_error"
    assert list(r.json()["fields"]) == ["voice_kind"]
    assert snapshot(funded, settings) == before


@pytest.mark.parametrize(
    "form, language, code, field",
    [
        (SPOKEN, "English", "voice_not_available", "voice_kind"),
        (SPOKEN, "Hindi", "voice_not_available", "voice_kind"),
        (
            {**SPOKEN, "voice_consent": "false"},
            "Punjabi",
            "voice_consent_required",
            "voice_consent",
        ),
        (
            {k: v for k, v in SPOKEN.items() if k != "voice_consent"},
            "Punjabi",
            "voice_consent_required",
            "voice_consent",
        ),
        (
            {**SPOKEN, "voice_consent_version": "1999-01-01"},
            "Punjabi",
            "voice_consent_outdated",
            "voice_consent",
        ),
        (
            {k: v for k, v in SPOKEN.items() if k != "voice_consent_version"},
            "Punjabi",
            "voice_consent_outdated",
            "voice_consent",
        ),
    ],
)
def test_spoken_refusals_before_the_recording(funded, settings, wav3, form, language, code, field):
    before = snapshot(funded, settings)
    script = "Hello there." if language == "English" else PUNJABI
    if language == "Hindi":
        script = "नमस्ते दोस्तों"
    r = post(funded, recording_bytes=wav3, script=script, language=language, **form)
    assert r.status_code == 422, r.text
    assert r.json()["code"] == code
    assert list(r.json()["fields"]) == [field]
    assert snapshot(funded, settings) == before


def test_spoken_without_a_recording_is_refused(funded, settings):
    before = snapshot(funded, settings)
    r = post(funded, **SPOKEN)
    assert r.status_code == 422 and r.json()["code"] == "validation_error"
    assert list(r.json()["fields"]) == ["voice_recording"]
    assert snapshot(funded, settings) == before


def test_recording_errors_are_refused_with_their_code(funded, settings, tmp_path):
    before = snapshot(funded, settings)
    cases = {
        "recording_not_audio": b"this is not audio at all",
        "recording_too_short": recording(tmp_path / "short.wav", 1.0),
        "recording_too_long": recording(tmp_path / "long.wav", 12.0),
        "recording_too_large": b"\0" * (2 * 1024 * 1024 + 10),
    }
    for code, data in cases.items():
        r = post(funded, recording_bytes=data, **SPOKEN)
        assert r.status_code == 422, (code, r.text)
        assert r.json()["code"] == code
        assert list(r.json()["fields"]) == ["voice_recording"]
        assert r.json()["detail"]
        assert snapshot(funded, settings) == before


def test_missing_ffmpeg_on_the_server_is_503_and_charges_nothing(
    funded, settings, wav3, monkeypatch
):
    """T-582 F2 (R-91): no ffprobe/ffmpeg gives a plain 503, not a 500; nothing is stored."""
    from app.media import recording as recording_module

    before = snapshot(funded, settings)
    monkeypatch.setattr(recording_module.shutil, "which", lambda _name: None)
    r = post(funded, recording_bytes=wav3, **SPOKEN)
    assert r.status_code == 503 and r.json()["code"] == "recording_unavailable"
    assert "ffmpeg" not in r.json()["detail"]
    assert snapshot(funded, settings) == before


def test_bad_image_or_script_with_a_good_recording_charges_nothing(funded, settings, wav3):
    before = snapshot(funded, settings)
    r = funded.post(
        "/api/v1/jobs",
        files={
            "image": ("x.png", b"junk", "image/png"),
            "voice_recording": ("v.wav", wav3, "audio/wav"),
        },
        data={**CONSENT_FORM, **SPOKEN, "script": PUNJABI, "language": "Punjabi"},
    )
    assert r.status_code == 422 and r.json()["code"] == "invalid_input"
    r = post(funded, recording_bytes=wav3, script="   ", **SPOKEN)
    assert r.status_code == 422 and list(r.json()["fields"]) == ["script"]
    assert snapshot(funded, settings) == before


def test_not_enough_credits_for_the_voice_is_402(client, sign_up, grant, settings, wav3):
    grant(client, sign_up(client), 5)
    before = snapshot(client, settings)
    r = post(client, recording_bytes=wav3, **SPOKEN)
    assert r.status_code == 402 and r.json()["code"] == "insufficient_credits"
    assert snapshot(client, settings) == before


# ---- an accepted spoken job -------------------------------------------------------


def test_spoken_job_is_created_at_audio_ready_and_charged_once(funded, settings, wav3):
    r = post(funded, recording_bytes=wav3, **SPOKEN)
    assert r.status_code == 201, r.text
    job = r.json()
    assert job["status"] == "audio_ready"
    assert job["voice_kind"] == "spoken" and job["voice_preset_id"] is None
    assert job["script"] == PUNJABI
    assert job["audio_duration_seconds"] == pytest.approx(3.0, abs=0.15)
    assert job["price_credits"] == video_price(
        job["audio_duration_seconds"], settings.credits_per_second
    )
    assert job["voice_credits"] == 10 and job["charged_credits"] == 10
    assert job["audio_url"] == f"/api/v1/jobs/{job['id']}/audio"

    kinds = count(funded, "SELECT count(*) FROM ledger_entries WHERE kind = 'voice_charge'")
    assert kinds == 1
    assert funded.get("/api/v1/wallet").json()["balance_credits"] == CREDITS - 10

    engine = funded.app.state.service.store.engine
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT voice_kind, voice_consent_version, voice_consent_at, audio_file "
                "FROM jobs WHERE id = :i"
            ),
            {"i": job["id"]},
        ).one()
    assert row.voice_kind == "spoken"
    assert row.voice_consent_version == VERSION
    assert row.voice_consent_at is not None
    assert row.audio_file == "audio.wav"

    audio = funded.get(f"/api/v1/jobs/{job['id']}/audio")
    assert audio.status_code == 200 and audio.content[:4] == b"RIFF"
    assert count(funded, "SELECT count(*) FROM scripts") == 1  # the script is saved as today


def test_spoken_job_can_be_approved_and_completes(funded, wav3):
    job = post(funded, recording_bytes=wav3, **SPOKEN).json()
    approved = funded.post(f"/api/v1/jobs/{job['id']}/approve")
    assert approved.status_code == 200, approved.text
    deadline = time.monotonic() + 30
    state = approved.json()
    while state["status"] != "completed" and time.monotonic() < deadline:
        time.sleep(0.1)
        state = funded.get(f"/api/v1/jobs/{job['id']}").json()
    assert state["status"] == "completed", state
    assert state["video_url"]
    assert state["voice_kind"] == "spoken"
    assert state["charged_credits"] == 10 + job["price_credits"]
