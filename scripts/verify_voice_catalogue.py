"""Database-free voice checks, called by verify-local-voice-flow.ps1. Mock only: the fal client is
replaced by a recorder that stops every call before any network use. Writes a JSON summary."""

import asyncio
import json
import sys
from pathlib import Path

from app.core.config import Settings
from app.jobs.routes import _check_voice_choice, _voice_options
from app.providers import FalProvider, ProviderError
from app.voice_presets.service import sample_path

GEMINI = "fal-ai/gemini-3.1-flash-tts"
PICKS = ["kore", "sulafat", "puck", "zubenelgenubi"]  # two female, two male
problems: list[str] = []
settings = Settings()
presets = settings.voice_presets


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    async def subscribe_async(self, model, arguments, client_timeout):
        self.calls.append((model, arguments))
        raise RuntimeError("stopped before any network call")


def check(ok: bool, message: str) -> None:
    if not ok:
        problems.append(message)


# 1. Catalogue as GET /api/v1/config builds it, and which sample files really exist.
options = _voice_options(settings)
voices = []
for p, out in zip(presets, options.presets, strict=True):
    files = [
        lang
        for lang in settings.languages
        if (sample_path(settings, p.id, lang) or Path("-")).is_file()
    ]
    check(
        out.id == p.id and out.gender == p.gender and out.style == p.style,
        f"{p.id}: config differs",
    )
    check(
        sorted(out.sample_languages) == sorted(files),
        f"{p.id}: sample_languages does not match files",
    )
    voices.append(
        {
            "id": p.id,
            "name": p.name,
            "gender": p.gender,
            "style": p.style,
            "provider_voice": p.provider_voice,
            "sample_files": files,
        }
    )
check(len({p.id for p in presets}) == len(presets), "duplicate preset ids")

NO_VOICE_EXTRAS = dict(
    voice_recording=None, voice_consent=None, voice_consent_version=None, voice_from_job_id=None
)


# 2. Every chosen preset id and supported language passes job validation and reaches Gemini with its
#    exact provider voice (all 30 presets x 3 languages = 90 combinations), plus invalid cases.
async def mapping() -> list[dict]:
    provider, fake = FalProvider(settings), Recorder()
    provider._fal = fake
    rows: list[dict] = []
    for preset in presets:
        for language in settings.languages:
            await _check_voice_choice(
                settings,
                language,
                voice_kind="preset",
                voice_preset_id=preset.id,
                **NO_VOICE_EXTRAS,
            )
            before = len(fake.calls)
            try:
                await provider.synthesize_speech("hi", language, preset_voice=preset.provider_voice)
            except ProviderError:
                pass
            model, args = fake.calls[before]
            expected_lang_code = settings.preset_language_codes[language]
            check(
                model == GEMINI
                and args.get("voice") == preset.provider_voice
                and args.get("language_code") == expected_lang_code,
                f"{preset.id}/{language}: wrong call {model} {args}",
            )
            if preset.id in PICKS and language == "English":
                rows.append(
                    {
                        "preset_id": preset.id,
                        "language": language,
                        "gender": preset.gender,
                        "model": model,
                        "voice_sent": args.get("voice"),
                        "language_code": args.get("language_code"),
                    }
                )
    for bad in ("nobody", "Kore", ""):
        try:
            await _check_voice_choice(
                settings, "English", voice_kind="preset", voice_preset_id=bad, **NO_VOICE_EXTRAS
            )
            problems.append(f"invalid id {bad!r} was accepted")
        except Exception as exc:  # the API error carries the status and machine code
            rows.append(
                {
                    "preset_id": bad,
                    "refused": True,
                    "error": type(exc).__name__,
                    "status": getattr(exc, "status", getattr(exc, "status_code", None)),
                    "code": getattr(exc, "code", None),
                }
            )
    try:
        await provider.synthesize_speech("hi", "Tamil", preset_voice="Kore")
        problems.append("unsupported language 'Tamil' reached provider")
    except ProviderError as exc:
        rows.append({"preset_id": "kore", "language": "Tamil", "refused": True, "error": str(exc)})
    check(len(fake.calls) == len(presets) * len(settings.languages), "an invalid id/language reached the provider")
    return rows


# 3. The real job service code (JobService._generate_audio) with a stub in place of the database
#    store. Exercises all 30 presets x 3 languages (90 combinations), default voice, removed preset,
#    and unsupported language without silently falling back to another voice.
async def service_level() -> list[dict]:
    import tempfile
    from dataclasses import replace

    from app.jobs import db
    from app.jobs.service import JobService
    from app.providers import MockProvider

    class StubStore:
        def __init__(self) -> None:
            self.transitions: list[dict] = []

        def transition(self, job_id, source, target, ledger=None, **fields):
            self.transitions.append({"from": source, "to": target, "ledger": ledger is not None, **fields})
            return {"id": job_id, "status": target, **fields}

    class Recording(MockProvider):
        def __init__(self, s) -> None:
            super().__init__(s)
            self.seen: list[str | None] = []

        async def synthesize_speech(self, text, language, preset_voice=None, custom_voice_id=None):
            self.seen.append(preset_voice)
            return await super().synthesize_speech(text, language, preset_voice, custom_voice_id)

    rows: list[dict] = []
    cases: list[tuple[str | None, str]] = [
        *((p.id, lang) for p in presets for lang in settings.languages),
        (None, "English"),
        ("nobody", "English"),
        ("kore", "Tamil"),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        local = replace(settings, data_dir=Path(tmp))
        for idx, (preset_id, language) in enumerate(cases):
            store, provider = StubStore(), Recording(local)
            service = JobService(local, store, provider, email_sender=None, storage=None)  # type: ignore[arg-type]
            job_id = f"job-{idx}"
            service.job_dir(job_id).mkdir(parents=True)
            await service._generate_audio(job_id, "Hello there.", language, voice_preset_id=preset_id)
            last = store.transitions[-1]
            known = settings.preset_by_id(preset_id) if preset_id else None
            valid_lang = language in settings.preset_language_codes
            if preset_id == "nobody":
                expected = []
                wanted = db.FAILED
            elif preset_id is None:
                expected = [None]
                wanted = db.AUDIO_READY
            else:
                assert known is not None
                expected = [known.provider_voice]
                wanted = db.AUDIO_READY if valid_lang else db.FAILED
            check(provider.seen == expected, f"service {preset_id}/{language}: provider saw {provider.seen}")
            check(last["to"] == wanted, f"service {preset_id}/{language}: job went to {last['to']}")
            if (preset_id in PICKS and language == "English") or preset_id in (None, "nobody") or not valid_lang:
                rows.append(
                    {
                        "preset_id": preset_id or "(default)",
                        "language": language,
                        "provider_saw": provider.seen,
                        "job_moved_to": last["to"],
                        "price_credits": last.get("price_credits"),
                        "voice_charge_returned": last["ledger"],
                    }
                )
    return rows


service_rows = asyncio.run(service_level())

result = {
    "service_level": service_rows,
    "total": len(presets),
    "female": sum(p.gender == "female" for p in presets),
    "male": sum(p.gender == "male" for p in presets),
    "voices_with_any_sample_file": sum(bool(v["sample_files"]) for v in voices),
    "voices": voices,
    "mapping": asyncio.run(mapping()),
    "problems": problems,
}
Path(sys.argv[1]).write_text(json.dumps(result, indent=1), encoding="utf-8")


def real_config_response() -> dict:
    """What GET /api/v1/config answers, taken from the real route with the mock provider and no
    database (the route only needs the settings and the provider's name)."""
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.providers import MockProvider

    mock = MockProvider(settings)
    app = create_app(settings, provider=mock, start_poller=False)
    app.state.settings = settings
    app.state.service = SimpleNamespace(provider=mock)
    response = TestClient(app).get("/api/v1/config")
    check(response.status_code == 200, f"GET /api/v1/config answered {response.status_code}")
    return response.json()


config_json = real_config_response()
check(len(config_json.get("voice_options", {}).get("presets", [])) == len(presets), "config count differs")
Path(sys.argv[1]).with_name("config.json").write_text(json.dumps(config_json), encoding="utf-8")
print(
    f"voices={result['total']} female={result['female']} male={result['male']} "
    f"with_sample_file={result['voices_with_any_sample_file']} "
    f"mapping_rows={len(result['mapping'])} problems={len(problems)}"
)
sys.exit(1 if problems else 0)
