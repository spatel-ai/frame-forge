"""M5.7 "My voices" (T-591; D-079, D-073): create, background clone, recovery, staff, ownership.
Mock provider only: nothing reaches fal.ai. Samples are made with ffmpeg, as in test_m56_jobs.py.
Covers R-94 only as far as the mock can (MOCK-VERIFIED)."""

import asyncio
import math
import shutil
import struct
import subprocess
import threading
import time
import wave
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from fal_client.client import Completed
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text

from app import providers
from app.core.config import Settings
from app.main import create_app
from app.my_voices import staff
from app.providers import CloneLockInFailed, FalProvider, MockProvider
from app.wallet import ledger
from tests.conftest import CONSENT_FORM

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg and ffprobe are needed to make test samples",
)

HTTPS = "https://testserver"
VERSION = Settings().clone_consent_version  # the clone's own consent (not the M5.6 voice one)
CONSENT = {"voice_consent": "true", "voice_consent_version": VERSION}
CREDITS = 1000


def make_sample(path: Path, seconds: float, silent: bool = False) -> bytes:
    source = (
        f"anullsrc=r=44100:cl=mono:d={seconds}"
        if silent
        else f"sine=frequency=330:sample_rate=44100:duration={seconds}"
    )
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", source, "-ac", "1", "-c:a", "pcm_s16le", str(path),
        ],
        check=True,
        stdin=subprocess.DEVNULL,
    )  # fmt: skip
    return path.read_bytes()


@pytest.fixture(scope="module")
def samples(tmp_path_factory) -> dict[str, bytes]:
    folder = tmp_path_factory.mktemp("samples")
    return {
        "good": make_sample(folder / "good.wav", 12),
        "short": make_sample(folder / "short.wav", 5),
        "silent": make_sample(folder / "silent.wav", 12, silent=True),
    }


@pytest.fixture
def settings(tmp_path, database_url) -> Settings:
    return replace(
        Settings(),
        provider="mock",
        data_dir=tmp_path,
        database_url=database_url,
        max_recording_mb=2,
    )


class UnknownOutcome(MockProvider):
    async def clone_voice(self, sample, lock_in_text, language):
        self.clone_count += 1
        raise RuntimeError("connection reset after the request was sent")


class LockInFails(MockProvider):
    async def clone_voice(self, sample, lock_in_text, language):
        self.clone_count += 1
        raise CloneLockInFailed("fal-voice-123")


class FolderGone(MockProvider):
    """The clone succeeds, but the voice's folder disappears meanwhile (as a DELETE would do),
    so the preview cannot be stored."""

    async def clone_voice(self, sample, lock_in_text, language):
        cloned = await super().clone_voice(sample, lock_in_text, language)
        shutil.rmtree(sample.parent)
        return cloned


class SlowClone(MockProvider):
    """The clone takes `seconds` before it returns (to be still running at shutdown)."""

    def __init__(self, settings, seconds):
        super().__init__(settings)
        self.seconds = seconds

    async def clone_voice(self, sample, lock_in_text, language):
        await asyncio.sleep(self.seconds)
        return await super().clone_voice(sample, lock_in_text, language)


def start(settings, provider=None):
    return TestClient(
        create_app(settings, provider=provider or MockProvider(settings), start_poller=False),
        base_url=HTTPS,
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


def post(
    client, sample: bytes | None, name: str | None = "My voice", headers: dict | None = None, **form
):
    data = {**CONSENT, **form}
    if name is not None:
        data["name"] = name
    files = {"sample": ("voice.webm", sample, "audio/webm")} if sample is not None else None
    return client.post("/api/v1/my-voices", data=data, files=files, headers=headers)


def sql(client, query: str, **params):
    with client.app.state.service.store.engine.begin() as conn:
        result = conn.execute(text(query), params)
        return result.all() if result.returns_rows else []


def scalar(client, query: str, **params):
    return sql(client, query, **params)[0][0]


def balance(client, user_id) -> int:
    return ledger.get_wallet(client.app.state.service.store.engine, user_id).available_credits


def wait_status(client, voice_id: str, *, leaving: str = "cloning", timeout: float = 10) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = client.get(f"/api/v1/my-voices/{voice_id}").json()
        if body["status"] != leaving:
            return body
        time.sleep(0.05)
    raise AssertionError(f"voice {voice_id} stayed {leaving}")


def seed_voice(client, user_id, status="ready", deleted=False, voice_id=None) -> str:
    voice_id = voice_id or f"seed{time.monotonic_ns()}"
    sql(
        client,
        "INSERT INTO cloned_voices (id, user_id, name, status, provider_voice_id, languages, "
        "sample_seconds, consent_version, consent_at, created_at, updated_at, deleted_at) "
        "VALUES (:i, :u, 'Seed', :s, 'mock-clone-seed', 'English,Hindi', 12, :v, now(), now(), "
        "now(), CASE WHEN :d THEN now() ELSE NULL END)",
        i=voice_id,
        u=user_id,
        s=status,
        v=VERSION,
        d=deleted,
    )
    return voice_id


def nothing_written(client) -> tuple:
    return (
        scalar(client, "SELECT count(*) FROM cloned_voices"),
        scalar(client, "SELECT count(*) FROM ledger_entries WHERE kind LIKE 'clone%'"),
    )


# ---- refusals before anything is charged ----------------------------------------------------


@pytest.mark.parametrize(
    "form, code",
    [
        ({"voice_consent": "false"}, "voice_consent_required"),
        ({"voice_consent_version": "2000-01-01"}, "voice_consent_outdated"),
    ],
)
def test_consent_required_and_current(owner, settings, samples, form, code):
    """D-073, D-079: no voice consent or an old version: 422, nothing charged or stored."""
    r = post(owner, samples["good"], **form)
    assert r.status_code == 422, r.text
    assert r.json()["code"] == code and list(r.json()["fields"]) == ["voice_consent"]
    assert nothing_written(owner) == (0, 0)
    assert not settings.cloned_voices_dir.exists()


def test_consent_missing_entirely(owner, samples):
    r = owner.post(
        "/api/v1/my-voices",
        data={"name": "x"},
        files={"sample": ("v.wav", samples["good"], "audio/wav")},
    )
    assert r.status_code == 422 and r.json()["code"] == "voice_consent_required"


def test_the_m56_voice_consent_version_is_not_the_clone_consent(owner, samples, settings):
    """The clone has its own consent wording and version; the M5.6 one is refused as outdated,
    and a created voice stores the clone version."""
    assert settings.clone_consent_version != settings.voice_consent_version
    old = post(owner, samples["good"], voice_consent_version=settings.voice_consent_version)
    assert old.status_code == 422 and old.json()["code"] == "voice_consent_outdated"
    r = post(owner, samples["good"])
    assert r.status_code == 202, r.text
    stored = scalar(
        owner, "SELECT consent_version FROM cloned_voices WHERE id = :i", i=r.json()["id"]
    )
    assert stored == settings.clone_consent_version == "2026-11-18"


def test_unconfirmed_email_is_403_and_charges_nothing(client, sign_up, grant, samples):
    """Same rule as POST /jobs: a confirmed email is needed, checked right after consent."""
    user = sign_up(client, confirmed=False)
    grant(client, user, CREDITS)
    r = post(client, samples["good"])
    assert r.status_code == 403, r.text
    assert r.json()["code"] == "email_not_verified"
    assert nothing_written(client) == (0, 0)
    assert balance(client, user) == CREDITS


def test_unconfirmed_email_allowed_only_in_local_dev_mock_with_flag(
    settings, sign_up, grant, samples
):
    """Local testing exception allows unverified POST /my-voices only when
    allow_unverified_voice_cloning_local=True, environment=development, and provider=mock.
    Consent, credits, cap, and other email-verified endpoints (POST /jobs) remain enforced."""
    local_settings = replace(
        settings,
        environment="development",
        provider="mock",
        allow_unverified_voice_cloning_local=True,
    )
    with start(local_settings) as c:
        user = sign_up(c, confirmed=False)
        grant(c, user, CREDITS)
        # Consent still required.
        bad = post(c, samples["good"], voice_consent="false")
        assert bad.status_code == 422 and bad.json()["code"] == "voice_consent_required"
        # Valid clone succeeds and charges 150 credits.
        r = post(c, samples["good"], name="Local test voice")
        assert r.status_code == 202, r.text
        wait_status(c, r.json()["id"])
        assert balance(c, user) == CREDITS - 150
        # Other email-verification-protected endpoints (e.g. POST /jobs) remain protected.
        job_resp = c.post(
            "/api/v1/jobs",
            data={"script": "Hello world.", "language": "English", "consent": "true"},
        )
        assert job_resp.status_code == 403 and job_resp.json()["code"] == "email_not_verified"


@pytest.mark.parametrize(
    "env, provider",
    [
        ("production", "mock"),
        ("development", "fal"),
    ],
)
def test_unconfirmed_email_rejected_when_not_dev_and_mock_even_with_flag(
    settings, sign_up, grant, samples, env, provider
):
    """Even if allow_unverified_voice_cloning_local=True, production or non-mock rejects 403."""
    extra: dict[str, object] = {}
    if env == "production":
        extra.update(
            payments="razorpay",
            razorpay_key_id="rzp_live_test",
            razorpay_key_secret="secret",
            smtp_username="t@example.com",
            smtp_password="pw",
            s3_bucket="test-bucket",
        )
    s = replace(
        settings,
        environment=env,
        provider=provider,
        cloning_enabled=True,
        allow_unverified_voice_cloning_local=True,
        **extra,  # type: ignore[arg-type]
    )
    assert s.allows_unverified_voice_cloning is False
    with start(s) as c:
        user = sign_up(c, confirmed=False)
        grant(c, user, CREDITS)
        r = post(c, samples["good"])
        assert r.status_code == 403 and r.json()["code"] == "email_not_verified"


@pytest.mark.parametrize(
    "env, provider, expected",
    [
        ({}, "mock", True),
        ({}, "fal", False),
        ({"AVATAR_CLONING_ENABLED": "true"}, "fal", True),
        ({"AVATAR_CLONING_ENABLED": "false"}, "mock", False),
        ({"AVATAR_CLONING_ENABLED": " TRUE "}, "mock", True),
    ],
)
def test_cloning_switch_default_rule(monkeypatch, env, provider, expected):
    """R-94: unset, cloning is on only with the mock provider; AVATAR_CLONING_ENABLED decides
    otherwise. No provider is built, so nothing reaches fal."""
    monkeypatch.delenv("AVATAR_CLONING_ENABLED", raising=False)
    monkeypatch.setenv("AVATAR_PROVIDER", provider)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    assert Settings().cloning_enabled is expected


def test_cloning_switch_refuses_other_values(monkeypatch):
    monkeypatch.setenv("AVATAR_CLONING_ENABLED", "yes")
    with pytest.raises(ValueError, match="AVATAR_CLONING_ENABLED"):
        Settings()


@pytest.mark.parametrize("name", ["", "   ", "x" * 41, None])
def test_name_empty_or_too_long(owner, samples, name):
    """D-079: a name of 1 to 40 characters."""
    r = post(owner, samples["good"], name=name)
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "validation_error" and list(r.json()["fields"]) == ["name"]
    assert nothing_written(owner) == (0, 0)


def test_sample_under_ten_seconds_is_too_short(owner, settings, samples):
    """D-079: at least 10 seconds of sample."""
    r = post(owner, samples["short"])
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "sample_too_short" and list(r.json()["fields"]) == ["sample"]
    assert nothing_written(owner) == (0, 0)


def test_missing_or_unreadable_sample(owner, samples):
    r = post(owner, None)
    assert r.status_code == 422 and list(r.json()["fields"]) == ["sample"]
    r = post(owner, b"not audio at all")
    assert r.status_code == 422 and r.json()["code"] == "recording_not_audio"
    assert nothing_written(owner) == (0, 0)


def test_cap_of_five_gives_voice_limit_reached(owner, samples):
    """D-079: up to 5 voices; ready, cloning and needs_review all count."""
    for status in ("ready", "ready", "cloning", "needs_review", "ready"):
        seed_voice(owner, owner.user_id, status)
    r = post(owner, samples["good"])
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "voice_limit_reached"
    assert scalar(owner, "SELECT count(*) FROM ledger_entries WHERE kind LIKE 'clone%'") == 0
    assert balance(owner, owner.user_id) == CREDITS


def test_deleted_and_failed_voices_do_not_count_to_the_cap(owner, samples):
    for status in ("ready", "ready", "ready", "ready"):
        seed_voice(owner, owner.user_id, status)
    seed_voice(owner, owner.user_id, "failed")
    seed_voice(owner, owner.user_id, "failed")
    seed_voice(owner, owner.user_id, "ready", deleted=True)
    r = post(owner, samples["good"])
    assert r.status_code == 202, r.text
    assert owner.get("/api/v1/my-voices").json()["used"] == 5


def test_not_enough_credits_is_402_and_leaves_nothing(client, sign_up, grant, settings, samples):
    """D-079, backend rule 3: the row and the 150 charge commit together or not at all."""
    user = sign_up(client)
    grant(client, user, 149)
    r = post(client, samples["good"])
    assert r.status_code == 402, r.text
    assert r.json()["code"] == "insufficient_credits"
    assert "150" in r.json()["detail"]
    assert nothing_written(client) == (0, 0)
    assert balance(client, user) == 149
    assert list(settings.cloned_voices_dir.glob("*")) == []


# ---- success and the background clone --------------------------------------------------------


def test_success_is_202_cloning_charges_150_once_then_ready_with_preview(owner, settings, samples):
    """D-079: 202 `cloning`, one clone_charge of 150; the mock clone makes the voice `ready` with
    the lock-in clip as its preview, and the raw sample is removed."""
    r = post(owner, samples["good"], name="  Office voice ")
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["status"] == "cloning" and body["name"] == "Office voice"
    assert body["languages"] == ["English", "Hindi"] and body["failure_reason"] is None
    voice = wait_status(owner, body["id"])
    assert voice["status"] == "ready"
    charges = sql(
        owner,
        "SELECT credits, ref_type, ref_id FROM ledger_entries WHERE kind = 'clone_charge'",
    )
    assert charges == [(-150, "cloned_voice", body["id"])]
    assert scalar(owner, "SELECT count(*) FROM ledger_entries WHERE kind = 'clone_return'") == 0
    assert balance(owner, owner.user_id) == CREDITS - 150
    provider = owner.app.state.my_voices.provider
    assert provider.clone_count == 1
    provider_id = scalar(
        owner, "SELECT provider_voice_id FROM cloned_voices WHERE id = :i", i=body["id"]
    )
    assert provider_id.startswith("mock-clone-")
    assert provider.custom_voice_calls == [provider_id]  # the lock-in speech call
    preview = owner.get(f"/api/v1/my-voices/{body['id']}/preview")
    assert preview.status_code == 200 and preview.headers["content-type"] == "audio/wav"
    assert preview.content[:4] == b"RIFF"
    assert not (settings.cloned_voices_dir / body["id"] / "sample.wav").exists()
    listed = owner.get("/api/v1/my-voices").json()
    assert listed["max_voices"] == 5 and listed["used"] == 1
    assert [v["id"] for v in listed["voices"]] == [body["id"]]


def test_silent_sample_is_a_clear_failure_with_150_returned(owner, samples):
    """D-079: a clear provider refusal -> `failed`, a reason, and clone_return 150."""
    r = post(owner, samples["silent"])
    assert r.status_code == 202, r.text
    voice = wait_status(owner, r.json()["id"])
    assert voice["status"] == "failed"
    assert "150 credits were returned" in voice["failure_reason"]
    returns = sql(owner, "SELECT credits FROM ledger_entries WHERE kind = 'clone_return'")
    assert returns == [(150,)]
    assert balance(owner, owner.user_id) == CREDITS
    assert owner.get("/api/v1/my-voices").json()["used"] == 0
    r = owner.get(f"/api/v1/my-voices/{voice['id']}/preview")
    assert r.status_code == 404 and r.json()["code"] == "preview_not_found"


@pytest.mark.parametrize("provider_class", [UnknownOutcome, LockInFails, FolderGone])
def test_unknown_outcome_goes_to_needs_review_with_the_charge_kept(
    settings, sign_up, grant, samples, provider_class
):
    """Backend rule 5, D-079: never retried; `needs_review`, 150 kept, no return."""
    with start(settings, provider_class(settings)) as c:
        user = sign_up(c)
        grant(c, user, CREDITS)
        r = post(c, samples["good"])
        assert r.status_code == 202, r.text
        voice = wait_status(c, r.json()["id"])
        assert voice["status"] == "needs_review" and voice["failure_reason"]
        assert balance(c, user) == CREDITS - 150
        assert scalar(c, "SELECT count(*) FROM ledger_entries WHERE kind = 'clone_return'") == 0
        assert c.app.state.my_voices.provider.clone_count == 1
        stored = scalar(
            c, "SELECT provider_voice_id FROM cloned_voices WHERE id = :i", i=voice["id"]
        )
        if provider_class is LockInFails:
            assert stored == "fal-voice-123"
        elif provider_class is FolderGone:
            assert stored.startswith("mock-clone-")  # the paid clone's id is kept for staff
        else:
            assert stored is None


def test_two_requests_at_once_cannot_pass_the_cap(owner, samples, settings):
    """Race case (backend tests rule): four voices exist; two creates at once make exactly one
    more. The charge locks the wallet row and the cap is counted again under that lock."""
    for _ in range(4):
        seed_voice(owner, owner.user_id)
    service = owner.app.state.my_voices
    from app.media.recording import PreparedRecording

    recording = PreparedRecording(data=samples["good"], extension="wav", duration_seconds=12.0)
    outcomes: list[str] = []
    barrier = threading.Barrier(2)

    async def create():
        service.create(owner.user_id, "Race", recording, VERSION)

    def run():
        barrier.wait()
        try:
            asyncio.run(create())
            outcomes.append("made")
        except Exception as exc:
            outcomes.append(getattr(exc, "code", repr(exc)))

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(outcomes) == ["made", "voice_limit_reached"]
    assert scalar(owner, "SELECT count(*) FROM ledger_entries WHERE kind = 'clone_charge'") == 1
    assert balance(owner, owner.user_id) == CREDITS - 150


# ---- restart recovery and the staff command --------------------------------------------------


def test_restart_moves_cloning_to_needs_review_and_never_clones_again(settings, sign_up, grant):
    """Backend rule 5, D-079: a voice cut off mid-clone is not retried; the charge is kept."""
    provider = MockProvider(settings)
    with start(settings, provider) as c:
        user = sign_up(c)
        grant(c, user, CREDITS)
        voice_id = seed_voice(c, user, "cloning")
        with c.app.state.service.store.engine.begin() as conn:
            ledger.clone_charge(conn, user, voice_id, 150)
    with start(settings, provider) as c:
        voice = c.app.state.my_voices.get_owned(user, voice_id)
        assert voice["status"] == "needs_review" and "restart" in voice["failure_reason"]
        assert provider.clone_count == 0
        assert balance(c, user) == CREDITS - 150


def test_staff_list_refund_once_mark_ready_mark_failed(owner, settings, capsys):
    """D-079: staff settle needs_review voices; a refund is written once only."""
    engine = owner.app.state.service.store.engine
    a, b, c = (seed_voice(owner, owner.user_id, "needs_review") for _ in range(3))
    with engine.begin() as conn:
        for voice_id in (a, b, c):
            ledger.clone_charge(conn, owner.user_id, voice_id, 150)
    assert balance(owner, owner.user_id) == CREDITS - 450

    assert staff.main(["list"], settings=settings) == 0
    out = capsys.readouterr().out
    assert (
        all(v in out for v in (a, b, c))
        and "req_id=" in out
        and "preview_tries=0" in out
        and "3 voice(s) need review" in out
    )

    assert staff.main(["refund", a], settings=settings) == 0
    assert staff.main(["refund", a], settings=settings) == 1  # once only
    returns = sql(
        owner, "SELECT credits FROM ledger_entries WHERE kind = 'clone_return' AND ref_id = :i", i=a
    )
    assert returns == [(150,)]
    assert owner.get(f"/api/v1/my-voices/{a}").json()["status"] == "failed"
    assert staff.main(["mark-ready", a, "--voice-id", "x"], settings=settings) == 2  # refunded

    assert staff.main(["mark-ready", b, "--voice-id", "fal-abc"], settings=settings) == 0
    assert owner.get(f"/api/v1/my-voices/{b}").json()["status"] == "ready"
    assert scalar(owner, "SELECT provider_voice_id FROM cloned_voices WHERE id = :i", i=b) == (
        "fal-abc"
    )
    assert staff.main(["refund", b], settings=settings) == 2  # a ready voice is not refunded

    assert staff.main(["mark-failed", c], settings=settings) == 0
    assert owner.get(f"/api/v1/my-voices/{c}").json()["status"] == "failed"
    assert balance(owner, owner.user_id) == CREDITS - 300  # c's charge kept until refunded
    assert staff.main(["mark-failed", c], settings=settings) == 2
    assert staff.main(["refund", c], settings=settings) == 0
    assert balance(owner, owner.user_id) == CREDITS - 150
    assert staff.main(["refund", "nope"], settings=settings) == 2
    with engine.connect() as conn:
        assert ledger.invariant_holds(conn, owner.user_id)


# ---- ownership, delete, preview ------------------------------------------------------------


def test_only_the_owner_sees_or_deletes_a_voice(owner, make_user):
    """R-12: another user's voice id is 404 voice_not_found on every route and is never listed."""
    voice_id = seed_voice(owner, owner.user_id)
    other = make_user(owner, "other@example.com")
    assert other.get("/api/v1/my-voices").json() == {"voices": [], "max_voices": 5, "used": 0}
    for method, path in (
        ("GET", f"/api/v1/my-voices/{voice_id}"),
        ("GET", f"/api/v1/my-voices/{voice_id}/preview"),
        ("DELETE", f"/api/v1/my-voices/{voice_id}"),
    ):
        r = other.request(method, path)
        assert r.status_code == 404 and r.json()["code"] == "voice_not_found", (method, path)
    assert owner.get(f"/api/v1/my-voices/{voice_id}").json()["status"] == "ready"


def test_delete_hides_the_voice_removes_files_and_frees_a_slot(owner, settings, samples):
    """D-079, Q-23: delete sets deleted_at, removes our files, frees a cap slot; no money moves."""
    r = post(owner, samples["good"])
    voice_id = r.json()["id"]
    wait_status(owner, voice_id)
    for _ in range(4):
        seed_voice(owner, owner.user_id)
    assert post(owner, samples["good"]).json()["code"] == "voice_limit_reached"
    before = balance(owner, owner.user_id)
    assert owner.delete(f"/api/v1/my-voices/{voice_id}").status_code == 204
    assert not (settings.cloned_voices_dir / voice_id).exists()
    listed = owner.get("/api/v1/my-voices").json()
    assert voice_id not in [v["id"] for v in listed["voices"]] and listed["used"] == 4
    assert owner.get(f"/api/v1/my-voices/{voice_id}").json()["code"] == "voice_not_found"
    assert owner.delete(f"/api/v1/my-voices/{voice_id}").status_code == 404
    assert balance(owner, owner.user_id) == before
    assert post(owner, samples["good"]).status_code == 202


def test_delete_while_cloning_is_409_voice_busy_and_changes_nothing(owner, settings):
    """T-596: a voice whose paid clone is running cannot be deleted; nothing changes."""
    voice_id = seed_voice(owner, owner.user_id, "cloning")
    folder = settings.cloned_voices_dir / voice_id
    folder.mkdir(parents=True)
    (folder / "sample.wav").write_bytes(b"RIFF")
    before = balance(owner, owner.user_id)
    r = owner.delete(f"/api/v1/my-voices/{voice_id}")
    assert r.status_code == 409
    assert r.json() == {
        "detail": "This voice is still being made. You can delete it when it is ready or has "
        "failed.",
        "code": "voice_busy",
    }
    row = sql(owner, "SELECT status, deleted_at FROM cloned_voices WHERE id = :i", i=voice_id)[0]
    assert tuple(row) == ("cloning", None)
    assert (folder / "sample.wav").exists()
    assert balance(owner, owner.user_id) == before
    listed = owner.get("/api/v1/my-voices").json()
    assert voice_id in [v["id"] for v in listed["voices"]]


def test_shutdown_waits_for_a_clone_that_finishes_in_time(settings, sign_up, grant, samples):
    """T-596: shutdown waits (bounded) for a running clone, so its outcome is recorded."""
    with start(settings, SlowClone(settings, 0.5)) as c:
        user = sign_up(c)
        grant(c, user, CREDITS)
        r = post(c, samples["good"])
        assert r.status_code == 202, r.text
        voice_id = r.json()["id"]
    with start(settings) as c:
        voice = c.app.state.my_voices.get_owned(user, voice_id)
        assert voice["status"] == "ready" and voice["provider_voice_id"]
        assert balance(c, user) == CREDITS - 150


def test_shutdown_cancels_a_clone_past_the_bound(settings, sign_up, grant, samples, monkeypatch):
    """T-596: a clone still running after the bound is cancelled; the next startup moves it to
    needs_review with the charge kept, and it is never cloned again."""
    monkeypatch.setattr("app.main.CLONE_SHUTDOWN_WAIT_SECONDS", 0.1)
    slow = SlowClone(settings, 30)
    with start(settings, slow) as c:
        user = sign_up(c)
        grant(c, user, CREDITS)
        r = post(c, samples["good"])
        assert r.status_code == 202, r.text
        voice_id = r.json()["id"]
        began = time.monotonic()
    assert time.monotonic() - began < 5
    fresh = MockProvider(settings)
    with start(settings, fresh) as c:
        voice = c.app.state.my_voices.get_owned(user, voice_id)
        assert voice["status"] == "needs_review" and "restart" in voice["failure_reason"]
        assert balance(c, user) == CREDITS - 150
        assert fresh.clone_count == 0


def test_preview_not_found_until_ready(owner):
    voice_id = seed_voice(owner, owner.user_id, "cloning")
    r = owner.get(f"/api/v1/my-voices/{voice_id}/preview")
    assert r.status_code == 404 and r.json()["code"] == "preview_not_found"


def test_cloning_disabled_routes_answer_404(settings, sign_up):
    """D-079: with cloning_enabled False the routes answer 404 and /config has no clone."""
    with start(replace(settings, cloning_enabled=False)) as c:
        sign_up(c)
        assert c.get("/api/v1/config").json()["voice_options"]["clone"] is None
        for method, path in (
            ("GET", "/api/v1/my-voices"),
            ("POST", "/api/v1/my-voices"),
            ("GET", "/api/v1/my-voices/abc"),
            ("GET", "/api/v1/my-voices/abc/preview"),
            ("DELETE", "/api/v1/my-voices/abc"),
        ):
            assert c.request(method, path).status_code == 404, (method, path)


def test_real_provider_with_cloning_disabled_blocks_routes(
    monkeypatch, tmp_path, database_url, sign_up
):
    """US-042 AC5: with AVATAR_PROVIDER=fal and AVATAR_CLONING_ENABLED unset, cloning is off and
    all /my-voices routes reject requests with 404."""
    monkeypatch.setenv("AVATAR_PROVIDER", "fal")
    monkeypatch.setenv("FAL_KEY", "test-fal-key-not-used")
    monkeypatch.delenv("AVATAR_CLONING_ENABLED", raising=False)
    real_settings = replace(Settings(), data_dir=tmp_path, database_url=database_url)
    assert real_settings.provider == "fal"
    assert real_settings.cloning_enabled is False
    with start(real_settings) as c:
        sign_up(c)
        assert c.get("/api/v1/config").json()["voice_options"]["clone"] is None
        assert c.get("/api/v1/my-voices").status_code == 404
        assert c.post("/api/v1/my-voices").status_code == 404


def test_consent_acceptance_is_persisted(owner, settings, samples):
    """US-042 AC6: accepted clone consent records consent_version and consent_at on the voice."""
    r = post(owner, samples["good"], name="Consent voice")
    assert r.status_code == 202, r.text
    voice_id = r.json()["id"]
    wait_status(owner, voice_id)
    with owner.app.state.service.store.engine.connect() as conn:
        row = conn.execute(
            text("SELECT consent_version, consent_at FROM cloned_voices WHERE id = :i"),
            {"i": voice_id},
        ).one()
    assert row.consent_version == settings.clone_consent_version
    assert row.consent_at is not None


def test_needs_review_voice_marked_ready_appears_in_list(owner, settings):
    """US-042 AC2 Case B: a provider-trained voice in needs_review keeps the 150-credit charge
    and appears in My Voices as ready once reconciled."""
    engine = owner.app.state.service.store.engine
    voice_id = seed_voice(owner, owner.user_id, "needs_review")
    with engine.begin() as conn:
        ledger.clone_charge(conn, owner.user_id, voice_id, 150)
    assert (
        staff.main(["mark-ready", voice_id, "--voice-id", "fal-reconciled-1"], settings=settings)
        == 0
    )
    listed = owner.get("/api/v1/my-voices").json()
    assert [(v["id"], v["status"]) for v in listed["voices"]] == [(voice_id, "ready")]
    assert balance(owner, owner.user_id) == CREDITS - 150
    assert scalar(owner, "SELECT count(*) FROM ledger_entries WHERE kind = 'clone_return'") == 0


# ---- HTTP Idempotency-Key (US-042 Part A) ----------------------------------------------------


def test_idempotency_key_submitted_twice_charges_once(owner, samples):
    """US-042 AC1: same Idempotency-Key twice creates one clone and one 150-credit debit."""
    headers = {"Idempotency-Key": "req-key-1"}
    r1 = post(owner, samples["good"], name="Once", headers=headers)
    assert r1.status_code == 202, r1.text
    r2 = post(owner, samples["good"], name="Once", headers=headers)
    assert r2.status_code == 202, r2.text
    assert r2.json()["id"] == r1.json()["id"]
    wait_status(owner, r1.json()["id"])
    assert scalar(owner, "SELECT count(*) FROM cloned_voices") == 1
    assert scalar(owner, "SELECT count(*) FROM ledger_entries WHERE kind = 'clone_charge'") == 1
    assert balance(owner, owner.user_id) == CREDITS - 150
    assert owner.app.state.my_voices.provider.clone_count == 1


def test_concurrent_requests_same_idempotency_key_create_one_clone(owner, samples):
    """US-042 AC1: concurrent service.create() calls with the same key produce one clone."""
    from app.media.recording import PreparedRecording

    service = owner.app.state.my_voices
    recording = PreparedRecording(data=samples["good"], extension="wav", duration_seconds=12.0)
    ids: list[str] = []
    barrier = threading.Barrier(2)

    async def create():
        return service.create(
            owner.user_id, "RaceKey", recording, VERSION, idempotency_key="same-race-key"
        )

    def run():
        barrier.wait()
        ids.append(asyncio.run(create())["id"])

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(ids)) == 1
    assert scalar(owner, "SELECT count(*) FROM cloned_voices") == 1
    assert scalar(owner, "SELECT count(*) FROM ledger_entries WHERE kind = 'clone_charge'") == 1
    assert balance(owner, owner.user_id) == CREDITS - 150


def test_different_keys_and_no_key_create_separate_clones(owner, samples):
    """US-042 AC1: distinct Idempotency-Keys and omitted keys create separate clones."""
    r1 = post(owner, samples["good"], name="K1", headers={"Idempotency-Key": "k1"})
    r2 = post(owner, samples["good"], name="K2", headers={"Idempotency-Key": "k2"})
    r3 = post(owner, samples["good"], name="NoKey1")
    r4 = post(owner, samples["good"], name="NoKey2")
    assert all(r.status_code == 202 for r in (r1, r2, r3, r4))
    assert len({r.json()["id"] for r in (r1, r2, r3, r4)}) == 4
    assert balance(owner, owner.user_id) == CREDITS - 600


def test_invalid_idempotency_key_is_422(owner, samples):
    for bad in ("", "   ", "x" * 65):
        r = post(owner, samples["good"], name="BadKey", headers={"Idempotency-Key": bad})
        assert r.status_code == 422 and r.json()["code"] == "validation_error"


def test_failed_attempt_can_be_retried_with_same_idempotency_key(owner, samples):
    """US-042 AC1: after a refunded failure, the same Idempotency-Key can be retried safely."""
    headers = {"Idempotency-Key": "retry-after-fail"}
    r1 = post(owner, samples["silent"], name="FailFirst", headers=headers)
    assert r1.status_code == 202
    v1 = wait_status(owner, r1.json()["id"])
    assert v1["status"] == "failed"
    assert balance(owner, owner.user_id) == CREDITS

    r2 = post(owner, samples["good"], name="RetryGood", headers=headers)
    assert r2.status_code == 202 and r2.json()["id"] != v1["id"]
    v2 = wait_status(owner, r2.json()["id"])
    assert v2["status"] == "ready"
    assert balance(owner, owner.user_id) == CREDITS - 150


# ---- needs_review automatic reconciliation (US-042 Part B) ------------------------------------


def test_delayed_clone_persists_request_id_and_reconciles_to_ready(owner, samples):
    """US-042 AC2 Case B: delayed clone goes to needs_review with provider_request_id kept,
    then reconcile_once() transitions it to ready without re-calling clone_voice or refunding."""
    provider = owner.app.state.my_voices.provider
    provider.next_clone_outcome = "delayed"
    r = post(owner, samples["good"], name="Delayed")
    assert r.status_code == 202
    voice_id = r.json()["id"]
    v = wait_status(owner, voice_id)
    assert v["status"] == "needs_review"
    req_id = scalar(
        owner, "SELECT provider_request_id FROM cloned_voices WHERE id = :i", i=voice_id
    )
    assert req_id and req_id.startswith("mock-clone-req-")
    assert provider.clone_count == 1
    assert balance(owner, owner.user_id) == CREDITS - 150

    # First reconcile poll returns pending; second returns done -> ready with preview.
    assert asyncio.run(owner.app.state.my_voices.reconcile_once()) == 0
    assert owner.get(f"/api/v1/my-voices/{voice_id}").json()["status"] == "needs_review"
    assert asyncio.run(owner.app.state.my_voices.reconcile_once()) == 1
    assert owner.get(f"/api/v1/my-voices/{voice_id}").json()["status"] == "ready"
    assert owner.get(f"/api/v1/my-voices/{voice_id}/preview").status_code == 200
    assert provider.clone_count == 1  # never re-submitted
    assert scalar(owner, "SELECT count(*) FROM ledger_entries WHERE kind = 'clone_return'") == 0
    assert balance(owner, owner.user_id) == CREDITS - 150


def test_lock_in_failure_reconciles_preview_without_recloning(owner, samples):
    """US-042 AC2 Case B: lock_in_fails keeps provider_voice_id in needs_review; reconcile_once()
    recovers the preview and marks ready without calling clone_voice again."""
    provider = owner.app.state.my_voices.provider
    provider.next_clone_outcome = "lock_in_fails"
    r = post(owner, samples["good"], name="LockInFail")
    assert r.status_code == 202
    voice_id = r.json()["id"]
    assert wait_status(owner, voice_id)["status"] == "needs_review"
    assert provider.clone_count == 1

    assert asyncio.run(owner.app.state.my_voices.reconcile_once()) == 1
    assert owner.get(f"/api/v1/my-voices/{voice_id}").json()["status"] == "ready"
    assert owner.get(f"/api/v1/my-voices/{voice_id}/preview").status_code == 200
    assert provider.clone_count == 1
    assert balance(owner, owner.user_id) == CREDITS - 150


def test_confirmed_failure_reconciles_to_failed_and_refunds_once(owner, samples):
    """US-042 AC2: confirmed provider failure during reconciliation refunds 150 exactly once."""
    provider = owner.app.state.my_voices.provider
    provider.next_clone_outcome = "confirmed_failure"
    r = post(owner, samples["good"], name="ConfirmFail")
    assert r.status_code == 202
    voice_id = r.json()["id"]
    assert wait_status(owner, voice_id)["status"] == "needs_review"
    assert balance(owner, owner.user_id) == CREDITS - 150

    assert asyncio.run(owner.app.state.my_voices.reconcile_once()) == 1
    assert owner.get(f"/api/v1/my-voices/{voice_id}").json()["status"] == "failed"
    assert balance(owner, owner.user_id) == CREDITS
    assert scalar(owner, "SELECT count(*) FROM ledger_entries WHERE kind = 'clone_return'") == 1
    # Subsequent reconciliation cycles do nothing and never duplicate refunds.
    assert asyncio.run(owner.app.state.my_voices.reconcile_once()) == 0
    assert scalar(owner, "SELECT count(*) FROM ledger_entries WHERE kind = 'clone_return'") == 1


def test_unknown_provider_status_keeps_needs_review_and_charge(owner, samples):
    """US-042 AC2: unknown provider status during reconciliation keeps needs_review and charge."""
    provider = owner.app.state.my_voices.provider
    provider.next_clone_outcome = "unknown"
    r = post(owner, samples["good"], name="Unknown")
    assert r.status_code == 202
    voice_id = r.json()["id"]
    assert wait_status(owner, voice_id)["status"] == "needs_review"

    assert asyncio.run(owner.app.state.my_voices.reconcile_once()) == 0
    assert asyncio.run(owner.app.state.my_voices.reconcile_once()) == 0
    assert owner.get(f"/api/v1/my-voices/{voice_id}").json()["status"] == "needs_review"
    assert balance(owner, owner.user_id) == CREDITS - 150
    assert scalar(owner, "SELECT count(*) FROM ledger_entries WHERE kind = 'clone_return'") == 0


def test_preview_recovery_stops_after_the_capped_number_of_paid_tries(owner, settings):
    """Money rule 5 (R-94 readiness): a needs_review voice with a provider id whose preview
    speech call keeps failing is tried at most `clone_preview_recovery_max_attempts` times,
    then waits for staff. No refund, no new clone, no further speech calls."""
    voice_id = seed_voice(owner, owner.user_id, status="needs_review")
    provider = owner.app.state.my_voices.provider
    calls: list[str | None] = []

    async def failing_speech(text, language, preset_voice=None, custom_voice_id=None):
        calls.append(custom_voice_id)
        raise RuntimeError("speech call failed")

    provider.synthesize_speech = failing_speech
    limit = settings.clone_preview_recovery_max_attempts
    for _ in range(limit + 3):
        assert asyncio.run(owner.app.state.my_voices.reconcile_once()) == 0
    assert calls == ["mock-clone-seed"] * limit
    attempts = "SELECT preview_recovery_attempts FROM cloned_voices WHERE id = :i"
    assert scalar(owner, attempts, i=voice_id) == limit
    assert owner.get(f"/api/v1/my-voices/{voice_id}").json()["status"] == "needs_review"

    # Even once the provider works again, the reconciler leaves the voice to staff.
    del provider.synthesize_speech
    assert asyncio.run(owner.app.state.my_voices.reconcile_once()) == 0
    assert provider.custom_voice_calls == []
    assert provider.clone_count == 0
    assert scalar(owner, "SELECT count(*) FROM ledger_entries WHERE kind = 'clone_return'") == 0


def test_preview_recovery_counts_a_successful_try(owner, settings):
    """A recovery that works on its first try makes exactly one paid speech call."""
    voice_id = seed_voice(owner, owner.user_id, status="needs_review")
    provider = owner.app.state.my_voices.provider
    assert asyncio.run(owner.app.state.my_voices.reconcile_once()) == 1
    assert owner.get(f"/api/v1/my-voices/{voice_id}").json()["status"] == "ready"
    assert provider.custom_voice_calls == ["mock-clone-seed"]
    attempts = "SELECT preview_recovery_attempts FROM cloned_voices WHERE id = :i"
    assert scalar(owner, attempts, i=voice_id) == 1
    assert asyncio.run(owner.app.state.my_voices.reconcile_once()) == 0
    assert provider.custom_voice_calls == ["mock-clone-seed"]


# ---- the real provider class end to end, with a fake fal client (no network) -----------------


class FakeFalClient:
    """Stands in for the fal_client module: every clone completes with one voice id and every
    speech call returns one link. Records what our code sends; proves nothing about fal itself
    (R-94 stays Not verified until the owner's live test)."""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    async def upload_file_async(self, path):
        return "https://fal.example/sample.wav"

    async def submit_async(self, model, arguments, start_timeout=None):
        self.calls.append((model, arguments))
        return SimpleNamespace(request_id="req-e2e")

    async def status_async(self, model, request_id):
        return Completed(logs=None, metrics={})

    async def result_async(self, model, request_id):
        return {"custom_voice_id": "fal-voice-e2e"}

    async def cancel_async(self, model, request_id):
        return None

    async def subscribe_async(self, model, arguments, client_timeout):
        self.calls.append((model, arguments))
        return {"audio": {"url": "https://fal.example/speech.wav"}, "duration_ms": 2000}


def two_second_wav() -> bytes:
    buffer = BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(16000)
        out.writeframes(
            b"".join(
                struct.pack("<h", int(5000 * math.sin(2 * math.pi * 220 * i / 16000)))
                for i in range(32000)
            )
        )
    return buffer.getvalue()


def portrait_png() -> bytes:
    out = BytesIO()
    Image.new("RGB", (480, 640), "teal").save(out, "PNG")
    return out.getvalue()


def test_fal_provider_path_record_clone_save_id_then_speak_a_script(
    settings, sign_up, grant, samples, monkeypatch
):
    """The owner's flow on the real FalProvider class with a fake fal client: a recorded sample
    is cloned, the provider's voice id is saved on the voice, and a job's script is spoken with
    that id in `voice_setting.voice_id`. One clone request, no retries, 150 + 10 credits."""
    monkeypatch.setattr(providers, "CLONE_POLL_INTERVAL_SECONDS", 0)
    fake = FakeFalClient()
    provider = FalProvider(settings)
    provider._fal = fake

    async def download(url):
        return two_second_wav()

    provider._download = download  # type: ignore[method-assign]
    with start(settings, provider) as client:
        user = sign_up(client)
        grant(client, user, CREDITS)

        r = post(client, samples["good"], name="Studio voice")
        assert r.status_code == 202, r.text
        voice = wait_status(client, r.json()["id"])
        assert voice["status"] == "ready"
        saved = scalar(
            client, "SELECT provider_voice_id FROM cloned_voices WHERE id = :i", i=voice["id"]
        )
        assert saved == "fal-voice-e2e"
        preview = client.get(f"/api/v1/my-voices/{voice['id']}/preview")
        assert preview.status_code == 200
        assert preview.headers.get("cache-control") == "private"

        job = client.post(
            "/api/v1/jobs",
            files={"image": ("me.png", portrait_png(), "image/png")},
            data={
                **CONSENT_FORM,
                "script": "Hello, this video is in my own cloned voice.",
                "language": "English",
                "voice_kind": "my_voice",
                "my_voice_id": voice["id"],
            },
        )
        assert job.status_code == 201, job.text
        deadline = time.monotonic() + 10
        while client.get(f"/api/v1/jobs/{job.json()['id']}").json()["status"] == "audio_generating":
            assert time.monotonic() < deadline
            time.sleep(0.05)
        assert client.get(f"/api/v1/jobs/{job.json()['id']}").json()["status"] == "audio_ready"

        models = [model for model, _ in fake.calls]
        assert models == [
            "fal-ai/minimax/voice-clone",  # the clone, once
            "fal-ai/minimax/speech-02-hd",  # the lock-in preview
            "fal-ai/minimax/speech-02-hd",  # the job's script
        ]
        script_call = fake.calls[2][1]
        assert script_call["voice_setting"] == {"voice_id": "fal-voice-e2e"}
        assert script_call["text"] == "Hello, this video is in my own cloned voice."
        assert balance(client, user) == CREDITS - 150 - 10
