"""The M5.6 contract (T-571): voice choice routes and fields. R-89, R-90, R-91. Mock only.

Unbuilt behaviour answers 501 `not_implemented` and charges nothing (docs/M5.6-PLAN.md)."""

from dataclasses import replace
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.core.config import Settings
from app.main import create_app
from tests.conftest import CONSENT_FORM

HTTPS = "https://testserver"


def _openapi():
    return create_app().openapi()


def png() -> bytes:
    out = BytesIO()
    Image.new("RGB", (512, 512), "teal").save(out, "PNG")
    return out.getvalue()


def test_sample_route_is_in_the_contract():
    path = _openapi()["paths"]["/api/v1/voice-presets/{preset_id}/sample"]["get"]
    assert set(path["responses"]) >= {"200", "401", "404"}
    assert {p["name"] for p in path["parameters"]} == {"preset_id", "language"}


def test_create_job_takes_the_voice_fields():
    doc = _openapi()
    create = doc["paths"]["/api/v1/jobs"]["post"]
    ref = create["requestBody"]["content"]["multipart/form-data"]["schema"]["$ref"]
    form = doc["components"]["schemas"][ref.rsplit("/", 1)[1]]["properties"]
    assert {
        "voice_kind",
        "voice_preset_id",
        "voice_recording",
        "voice_consent",
        "voice_consent_version",
    } <= set(form)
    assert "501" in create["responses"]


def test_shapes():
    schemas = _openapi()["components"]["schemas"]
    assert {"voice_kind", "voice_preset_id"} <= set(schemas["JobOut"]["properties"])
    assert "voice_options" in schemas["ConfigOut"]["properties"]
    assert set(schemas["VoiceOptionsOut"]["properties"]) == {
        "presets",
        "sample_texts",
        "spoken",
        "clone",  # M5.7 (T-591, D-079)
    }
    preset = schemas["VoicePresetOut"]
    assert set(preset["properties"]) == {
        "id",
        "name",
        "gender",
        "style",  # the provider's one-word description, added with the 30-voice catalogue
        "languages",
        "sample_languages",
    }
    # `style` is a plain string that defaults to "", so a client that predates it still parses.
    assert preset["properties"]["style"]["type"] == "string"
    assert preset["properties"]["style"]["default"] == ""
    assert set(preset["required"]) == {"id", "name", "gender", "languages", "sample_languages"}
    assert preset["properties"]["gender"]["enum"] == ["female", "male"]
    assert set(schemas["SpokenVoiceOut"]["properties"]) == {
        "languages",
        "consent_text",
        "consent_version",
        "max_seconds",
    }


@pytest.fixture
def client(tmp_path, database_url):
    settings = replace(Settings(), provider="mock", data_dir=tmp_path, database_url=database_url)
    with TestClient(create_app(settings, start_poller=False), base_url=HTTPS) as c:
        yield c


def test_sample_needs_a_session_then_says_the_clip_is_not_ready(client, sign_up):
    path = "/api/v1/voice-presets/kore/sample?language=English"
    assert client.get(path).status_code == 401
    sign_up(client)
    r = client.get(path)
    assert r.status_code == 404, r.text
    assert r.json()["code"] == "sample_not_found"


@pytest.mark.parametrize(
    "extra",
    [
        {"voice_from_job_id": "abc"},  # a saved voice (M5); my_voice is built in M5.7
    ],
)
def test_unbuilt_voice_choices_answer_501_and_charge_nothing(client, sign_up, grant, extra):
    user = sign_up(client)
    grant(client, user, 100)
    r = client.post(
        "/api/v1/jobs",
        files={"image": ("me.png", png(), "image/png")},
        data={"script": "Hello there.", "language": "English", **CONSENT_FORM, **extra},
    )
    assert r.status_code == 501, r.text
    assert r.json()["code"] == "not_implemented"


@pytest.mark.parametrize(
    "extra",
    [
        {"voice_preset_id": "kore"},
        {"voice_consent": "true"},
        {"voice_consent_version": "2026-11-17"},
    ],
)
def test_voice_fields_without_voice_kind_answer_422(client, sign_up, grant, extra):
    user = sign_up(client)
    grant(client, user, 100)
    r = client.post(
        "/api/v1/jobs",
        files={"image": ("me.png", png(), "image/png")},
        data={"script": "Hello there.", "language": "English", **CONSENT_FORM, **extra},
    )
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "validation_error"
    assert "voice_kind" in r.json()["fields"]


def test_voice_recording_without_voice_kind_answers_422(client, sign_up, grant):
    user = sign_up(client)
    grant(client, user, 100)
    r = client.post(
        "/api/v1/jobs",
        files={
            "image": ("me.png", png(), "image/png"),
            "voice_recording": ("v.wav", b"RIFF", "audio/wav"),
        },
        data={"script": "Hello there.", "language": "English", **CONSENT_FORM},
    )
    assert r.status_code == 422, r.text
    assert "voice_kind" in r.json()["fields"]
