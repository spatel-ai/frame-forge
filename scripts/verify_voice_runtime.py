"""Drives real jobs through the RUNNING local stack (mock provider, frameforge_test database).

Called by verify-local-voice-flow.ps1 as: verify_voice_runtime.py <site-url> <out.json>
Every request goes to the frontend dev server, so its /api proxy to the backend is exercised.
The mock provider answers a preset voice with a tone whose pitch depends on the provider voice
name, so the pitch of the audio a job returns proves which voice reached the provider."""

import io
import json
import sys
import time
import uuid
import wave

import httpx
from PIL import Image
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from app.core.config import Settings
from app.providers import mock_tone_hz
from app.wallet import ledger

SITE, OUT = sys.argv[1].rstrip("/"), sys.argv[2]
PICKS = ["kore", "sulafat", "puck", "zubenelgenubi"]  # two female, two male
SCRIPT = "Hello there, this is my video."
settings = Settings()
problems: list[str] = []
client = httpx.Client(base_url=SITE, headers={"Origin": SITE}, timeout=30)


def check(ok: bool, message: str) -> None:
    if not ok:
        problems.append(message)


def photo() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (512, 768), "teal").save(out, "PNG")  # portrait, so no reframe step
    return out.getvalue()


def tone_hz(wav_bytes: bytes) -> float:
    """Dominant pitch of a mono 16-bit WAV tone, from its zero crossings."""
    with wave.open(io.BytesIO(wav_bytes)) as w:
        frames, rate = w.readframes(w.getnframes()), w.getframerate()
    samples = [
        int.from_bytes(frames[i : i + 2], "little", signed=True) for i in range(0, len(frames), 2)
    ]
    crossings = sum(1 for a, b in zip(samples, samples[1:], strict=False) if (a < 0) != (b < 0))
    return crossings / 2 / (len(samples) / rate)


# 1. Frontend-to-backend connectivity and mock mode, through the dev server's /api proxy.
config = client.get("/api/v1/config").json()
check(
    config.get("provider") == "mock" and config.get("payments") == "mock",
    "backend is not in mock mode",
)
if problems:
    json.dump({"problems": problems}, open(OUT, "w", encoding="utf-8"))
    print("ABORTED: backend is not in mock mode")
    sys.exit(1)
presets = {p["id"]: p for p in config["voice_options"]["presets"]}

# 2. A throwaway account in the test database: sign up, confirm the email, grant test credits.
email = f"verify-{uuid.uuid4().hex[:10]}@example.com"
signup = client.post(
    "/api/v1/auth/signup",
    json={"name": "Verify", "email": email, "password": uuid.uuid4().hex + "Aa1"},
)
check(signup.status_code == 201, f"signup answered {signup.status_code}")
user_id = signup.json().get("id", "")
# The session cookie is Secure, so an http client will not resend it by itself; send it by hand.
cookie = signup.cookies.get("ff_session") or ""
client.headers["Cookie"] = f"ff_session={cookie}"
engine = create_engine(settings.database_url, poolclass=NullPool)
with engine.begin() as conn:
    conn.execute(text("UPDATE users SET email_verified_at = now() WHERE email = :e"), {"e": email})
    ledger.grant(conn, user_id, 1000, f"verify-{user_id}", None)
engine.dispose()

form = {
    "script": SCRIPT,
    "language": "English",
    "consent": "true",
    "consent_version": config["consent_version"],
}


def make_job(extra: dict) -> httpx.Response:
    return client.post(
        "/api/v1/jobs", files={"image": ("me.png", photo(), "image/png")}, data={**form, **extra}
    )


def wait_audio(job_id: str) -> dict:
    deadline, state = time.monotonic() + 60, {}
    while time.monotonic() < deadline:
        state = client.get(f"/api/v1/jobs/{job_id}").json()
        if state.get("status") in ("audio_ready", "failed"):
            return state
        time.sleep(0.5)
    return state


# 3. Selected voice -> job -> mock provider -> audio returned to the caller.
jobs = []
for preset_id in [*PICKS, None]:  # None = the default voice, which must stay at 220 Hz
    extra = {"voice_kind": "preset", "voice_preset_id": preset_id} if preset_id else {}
    r = make_job(extra)
    row = {"preset_id": preset_id or "(default)", "create_status": r.status_code}
    if r.status_code == 201:
        state = wait_audio(r.json()["id"])
        audio = client.get(f"/api/v1/jobs/{r.json()['id']}/audio")
        provider_voice = settings.preset_by_id(preset_id).provider_voice if preset_id else None  # type: ignore[union-attr]
        expected = mock_tone_hz(provider_voice)
        measured = tone_hz(audio.content) if audio.status_code == 200 else -1.0
        row.update(
            job_status=state.get("status"),
            stored_preset=state.get("voice_preset_id"),
            provider_voice=provider_voice,
            expected_hz=expected,
            measured_hz=round(measured, 1),
            audio_status=audio.status_code,
            audio_type=audio.headers.get("content-type"),
        )
        check(
            state.get("status") == "audio_ready",
            f"{row['preset_id']}: job ended {state.get('status')}",
        )
        check(
            state.get("voice_preset_id") == preset_id,
            f"{row['preset_id']}: job stored another preset",
        )
        check(
            abs(measured - expected) <= 3,
            f"{row['preset_id']}: pitch {measured:.1f} Hz, expected {expected}",
        )
    else:
        check(False, f"{row['preset_id']}: POST /jobs answered {r.status_code}")
    jobs.append(row)

# 4. Invalid ids and unsupported languages are refused before any charge.
invalid = []
for label, extra in (
    ("nobody", {"voice_kind": "preset", "voice_preset_id": "nobody"}),
    ("Kore", {"voice_kind": "preset", "voice_preset_id": "Kore"}),
    ("Tamil", {"language": "Tamil", "voice_kind": "preset", "voice_preset_id": "kore"}),
):
    r = make_job(extra)
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    invalid.append({"case": label, "status": r.status_code, "code": body.get("code")})
    expected_code = "validation_error" if label == "Tamil" else "voice_not_available"
    check(
        r.status_code == 422 and body.get("code") == expected_code,
        f"invalid case {label!r} got {r.status_code} ({body.get('code')})",
    )

# 5. The sample route matches advertised clips, returns matching pitch, refuses invalid
#    preset/language with 404, and never deducts wallet credits.
credits_before_samples = client.get("/api/v1/wallet").json().get("available_credits")
sample_checks = []
for preset_id, preset in presets.items():
    provider_voice = settings.preset_by_id(preset_id).provider_voice  # type: ignore[union-attr]
    expected = mock_tone_hz(provider_voice)
    for lang in config["languages"]:
        resp = client.get(f"/api/v1/voice-presets/{preset_id}/sample", params={"language": lang})
        advertised = lang in preset["sample_languages"]
        check(
            (resp.status_code == 200) == advertised,
            f"sample {preset_id}/{lang}: status {resp.status_code}, advertised={advertised}",
        )
        if resp.status_code == 200:
            measured = tone_hz(resp.content)
            check(
                abs(measured - expected) <= 3,
                f"sample {preset_id}/{lang}: pitch {measured:.1f} Hz, expected {expected}",
            )
        sample_checks.append({"preset_id": preset_id, "language": lang, "status": resp.status_code})

for bad_url in (
    "/api/v1/voice-presets/nobody/sample?language=English",
    "/api/v1/voice-presets/kore/sample?language=Tamil",
):
    bad_s = client.get(bad_url)
    check(bad_s.status_code == 404, f"{bad_url}: expected 404, got {bad_s.status_code}")

wallet = client.get("/api/v1/wallet").json()
check(
    wallet.get("available_credits") == credits_before_samples,
    "sample playback changed wallet credits",
)
sample = {
    "total_checked": len(sample_checks),
    "available_200": sum(c["status"] == 200 for c in sample_checks),
    "missing_404": sum(c["status"] == 404 for c in sample_checks),
    "credits_before": credits_before_samples,
    "credits_after": wallet.get("available_credits"),
}
result = {
    "site": SITE,
    "provider": config["provider"],
    "presets_over_http": len(presets),
    "female": sum(p["gender"] == "female" for p in presets.values()),
    "male": sum(p["gender"] == "male" for p in presets.values()),
    "style_in_response": all("style" in p for p in presets.values()),
    "jobs": jobs,
    "invalid": invalid,
    "sample_route": sample,
    "credits_left": wallet.get("available_credits"),
    "problems": problems,
}
json.dump(result, open(OUT, "w", encoding="utf-8"), indent=1)
print(
    f"presets_over_http={len(presets)} jobs_ok={sum(j.get('job_status') == 'audio_ready' for j in jobs)}/{len(jobs)} "
    f"invalid_refused={sum(i['status'] == 422 for i in invalid)}/{len(invalid)} problems={len(problems)}"
)
sys.exit(1 if problems else 0)
