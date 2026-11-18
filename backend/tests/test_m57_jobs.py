"""M5.7 jobs in a cloned voice and `/config` `voice_options.clone` (T-591; D-079). Mock only.
Cloned voices are seeded by SQL, so no ffmpeg or clone is needed here."""

import time
from dataclasses import replace
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text

from app.core.config import Settings
from app.main import create_app
from app.providers import MockProvider
from app.wallet import ledger
from tests.conftest import CONSENT_FORM

HTTPS = "https://testserver"
CREDITS = 1000
PROVIDER_VOICE = "mock-clone-0000beef"


def png() -> bytes:
    out = BytesIO()
    Image.new("RGB", (512, 512), "teal").save(out, "PNG")
    return out.getvalue()


@pytest.fixture
def settings(tmp_path, database_url) -> Settings:
    return replace(Settings(), provider="mock", data_dir=tmp_path, database_url=database_url)


def start(settings):
    return TestClient(
        create_app(settings, provider=MockProvider(settings), start_poller=False), base_url=HTTPS
    )


@pytest.fixture
def client(settings):
    with start(settings) as c:
        yield c


@pytest.fixture
def owner(client, sign_up, grant):
    user = sign_up(client)
    grant(client, user, CREDITS)
    client.user_id = user  # type: ignore[attr-defined]
    return client


def run(client, query: str, **params) -> None:
    with client.app.state.service.store.engine.begin() as conn:
        conn.execute(text(query), params)


def seed_voice(client, user_id, voice_id="voice1", status="ready", deleted=False) -> str:
    run(
        client,
        "INSERT INTO cloned_voices (id, user_id, name, status, provider_voice_id, languages, "
        "sample_seconds, consent_version, consent_at, created_at, updated_at, deleted_at) "
        "VALUES (:i, :u, 'Office voice', :s, :p, 'English,Hindi', 12, '2026-11-17', now(), now(), "
        "now(), CASE WHEN :d THEN now() ELSE NULL END)",
        i=voice_id,
        u=user_id,
        s=status,
        p=PROVIDER_VOICE,
        d=deleted,
    )
    return voice_id


def post_job(client, language="English", script="Hello there, this is my video.", **form):
    return client.post(
        "/api/v1/jobs",
        files={"image": ("me.png", png(), "image/png")},
        data={**CONSENT_FORM, "script": script, "language": language, **form},
    )


def counts(client) -> tuple[int, int]:
    with client.app.state.service.store.engine.connect() as conn:
        return (
            conn.execute(text("SELECT count(*) FROM jobs")).scalar_one(),
            conn.execute(text("SELECT count(*) FROM ledger_entries")).scalar_one(),
        )


def test_job_in_a_ready_cloned_voice_reaches_the_provider(owner):
    """D-079: a ready voice in a language it lists; the 10-credit voice charge; the provider's
    synthesize_speech gets custom_voice_id; JobOut names the voice."""
    voice_id = seed_voice(owner, owner.user_id)
    r = post_job(owner, language="Hindi", script="नमस्ते, यह मेरा वीडियो है।", voice_kind="my_voice",
                 my_voice_id=voice_id)  # fmt: skip
    assert r.status_code == 201, r.text
    job = r.json()
    assert job["voice_kind"] == "my_voice" and job["my_voice_id"] == voice_id
    assert job["voice_name"] == "Office voice" and job["voice_preset_id"] is None
    deadline = time.monotonic() + 10
    while owner.get(f"/api/v1/jobs/{job['id']}").json()["status"] == "audio_generating":
        assert time.monotonic() < deadline
        time.sleep(0.05)
    done = owner.get(f"/api/v1/jobs/{job['id']}").json()
    assert done["status"] == "audio_ready" and done["voice_credits"] == 10
    assert owner.app.state.service.provider.custom_voice_calls == [PROVIDER_VOICE]
    assert ledger.get_wallet(owner.app.state.service.store.engine, owner.user_id) \
        .available_credits == CREDITS - 10  # fmt: skip


@pytest.mark.parametrize(
    "setup, form, language, status, code",
    [
        ("ready", {}, "English", 422, "validation_error"),  # no my_voice_id
        ("needs_review", {"my_voice_id": "voice1"}, "English", 422, "voice_not_available"),
        ("cloning", {"my_voice_id": "voice1"}, "English", 422, "voice_not_available"),
        ("failed", {"my_voice_id": "voice1"}, "English", 422, "voice_not_available"),
        ("deleted", {"my_voice_id": "voice1"}, "English", 422, "voice_not_available"),
        ("ready", {"my_voice_id": "voice1"}, "Punjabi", 422, "voice_not_available"),
        ("ready", {"my_voice_id": "nobody"}, "English", 404, "voice_not_found"),
        ("other", {"my_voice_id": "voice1"}, "English", 404, "voice_not_found"),
    ],
)
def test_my_voice_refusals_charge_nothing(owner, make_user, setup, form, language, status, code):
    """D-079, R-12: not ready, deleted, wrong language -> 422 voice_not_available; unknown or
    another user's -> 404 voice_not_found; missing id -> 422. Nothing is charged or written."""
    if setup == "other":
        other = make_user(owner, "other@example.com")
        seed_voice(owner, other.user_id)
    elif setup == "deleted":
        seed_voice(owner, owner.user_id, deleted=True)
    else:
        seed_voice(owner, owner.user_id, status=setup)
    script = "ਸਤ ਸ੍ਰੀ ਅਕਾਲ, ਇਹ ਮੇਰੀ ਵੀਡੀਓ ਹੈ।" if language == "Punjabi" else "Hello there."
    before = counts(owner)
    r = post_job(owner, language=language, script=script, voice_kind="my_voice", **form)
    assert r.status_code == status, r.text
    assert r.json()["code"] == code
    if status == 422:
        assert list(r.json()["fields"]) == ["my_voice_id"]
    assert counts(owner) == before


def test_my_voice_id_without_my_voice_kind_is_refused(owner):
    seed_voice(owner, owner.user_id)
    before = counts(owner)
    for form in ({"my_voice_id": "voice1"}, {"voice_kind": "preset", "voice_preset_id": "kore",
                                             "my_voice_id": "voice1"}):  # fmt: skip
        r = post_job(owner, **form)
        assert r.status_code == 422 and r.json()["code"] == "validation_error", r.text
    assert counts(owner) == before


def test_my_voice_refused_while_cloning_is_off(settings, sign_up, grant):
    with start(replace(settings, cloning_enabled=False)) as c:
        user = sign_up(c)
        grant(c, user, CREDITS)
        seed_voice(c, user)
        r = post_job(c, voice_kind="my_voice", my_voice_id="voice1")
        assert r.status_code == 422 and r.json()["code"] == "voice_not_available"


def test_old_requests_are_unchanged(owner):
    """M5.6 behaviour stays: the default voice and a preset make no custom-voice call."""
    plain = post_job(owner).json()
    assert plain["voice_kind"] is None and plain["my_voice_id"] is None
    assert plain["voice_name"] is None
    preset = post_job(owner, voice_kind="preset", voice_preset_id="kore").json()
    assert preset["voice_kind"] == "preset" and preset["voice_name"] == "Kore"
    assert preset["my_voice_id"] is None
    time.sleep(0.2)
    assert set(owner.app.state.service.provider.custom_voice_calls) <= {None}


def test_config_lists_the_clone_options(client, settings):
    """D-079: `voice_options.clone` carries the clone rules and the voice consent (D-073)."""
    clone = client.get("/api/v1/config").json()["voice_options"]["clone"]
    assert clone == {
        "languages": ["English", "Hindi"],
        "price_credits": 150,
        "max_voices": 5,
        "min_seconds": 10.0,
        "max_seconds": 60.0,
        "sample_texts": settings.clone_sample_texts,
        "consent_text": settings.voice_consent_text,
        "consent_version": settings.voice_consent_version,
    }
    assert set(clone["sample_texts"]) == {"English", "Hindi"}


def test_config_clone_is_null_when_cloning_is_off(settings):
    with start(replace(settings, cloning_enabled=False)) as c:
        assert c.get("/api/v1/config").json()["voice_options"]["clone"] is None
