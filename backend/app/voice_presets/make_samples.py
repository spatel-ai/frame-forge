"""Make the preset voice sample clips (M5.6, T-579; R-90, D-074).

    uv run python -m app.voice_presets.make_samples [--dry-run] [--replace] [--confirm-paid-run]

For every preset and language whose clip file is missing it calls the provider once and stores
`<voice_samples_dir>/<preset id>/<language>.wav`. Existing clips are skipped, so a second run
makes nothing; `--replace` makes every clip again. A failed clip is reported with its reason and
left as it was; nothing is retried. With the mock provider this costs nothing. With any other
provider it refuses to run unless `--confirm-paid-run` is given (D-076), and it also refuses while
clips already exist unless `--replace` is given: those clips may be mock tones, and a real run must
not keep them by mistake. Exit code 0 when every clip exists, 1 when a clip failed, 2 when the run
is refused."""

import argparse
import asyncio
import os
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from ..core.config import Settings
from ..providers import Provider, Speech, build_provider
from .service import sample_path


@dataclass
class SampleRun:
    made: list[tuple[str, str]] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    failed: list[tuple[str, str, str]] = field(default_factory=list)  # preset, language, reason
    refused: str | None = None  # why nothing ran (paid provider without the flag)
    dry_run: bool = False


def _as_wav(speech: Speech) -> bytes:
    """The clip as WAV bytes; other formats are converted with ffmpeg, else it fails."""
    if speech.extension.lower() == "wav":
        return speech.data
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / f"in.{speech.extension}"
        target = Path(tmp) / "out.wav"
        source.write_bytes(speech.data)
        try:
            done = subprocess.run(  # noqa: S603
                ["ffmpeg", "-y", "-loglevel", "error", "-i", str(source), str(target)],  # noqa: S607
                capture_output=True,
                timeout=60,
            )
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError("could not convert the audio to WAV (ffmpeg)") from exc
        if done.returncode != 0 or not target.is_file():
            raise RuntimeError("could not convert the audio to WAV (ffmpeg)")
        return target.read_bytes()


def _store(path: Path, data: bytes) -> None:
    """Write to a temporary name and rename, so a half-written clip is never served."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, suffix=".part")
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


async def make_samples(
    settings: Settings,
    provider: Provider,
    *,
    dry_run: bool = False,
    replace: bool = False,
    confirm_paid_run: bool = False,
) -> SampleRun:
    run = SampleRun(dry_run=dry_run)
    todo: list[tuple[str, str, Path, str]] = []
    for preset in settings.voice_presets:
        for language in settings.languages:
            path = sample_path(settings, preset.id, language)
            if path is None:
                continue
            if path.is_file() and not replace:
                run.skipped.append((preset.id, language))
            else:
                todo.append((preset.id, language, path, preset.provider_voice))
    if dry_run:
        run.made = [(pid, lang) for pid, lang, _, _ in todo]
        return run
    if provider.name != "mock" and todo and not confirm_paid_run:
        run.refused = (
            f"This would make {len(todo)} paid call(s) with the {provider.name} provider. "
            "Nothing was made. Run again with --confirm-paid-run to allow it."
        )
        return run
    if provider.name != "mock" and run.skipped:
        run.refused = (
            f"{len(run.skipped)} clip(s) already exist and may be mock tones. Nothing was made. "
            "Run again with --replace to make every clip with the "
            f"{provider.name} provider."
        )
        return run
    for preset_id, language, path, voice in todo:
        try:
            speech = await provider.synthesize_speech(
                settings.voice_sample_texts[language], language, preset_voice=voice
            )
            _store(path, _as_wav(speech))
        except Exception as exc:  # a ProviderError or anything else: report the clip, never retry
            run.failed.append((preset_id, language, f"{type(exc).__name__}: {exc}"))
        else:
            run.made.append((preset_id, language))
    return run


def main(
    argv: Sequence[str] | None = None,
    *,
    settings: Settings | None = None,
    provider: Provider | None = None,
) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.voice_presets.make_samples")
    parser.add_argument("--dry-run", action="store_true", help="list what would be made")
    parser.add_argument("--replace", action="store_true", help="make existing clips again")
    parser.add_argument("--confirm-paid-run", action="store_true", help="allow paid calls")
    args = parser.parse_args(argv)
    settings = settings or Settings()
    provider = provider or build_provider(settings)
    run = asyncio.run(
        make_samples(
            settings,
            provider,
            dry_run=args.dry_run,
            replace=args.replace,
            confirm_paid_run=args.confirm_paid_run,
        )
    )
    if run.refused:
        print(f"Refused: {run.refused}", file=sys.stderr)
        return 2
    verb = "would make" if run.dry_run else "made"
    for label, clips in ((verb, run.made), ("skipped", run.skipped)):
        for preset_id, language in clips:
            print(f"{label}: {preset_id} {language}")
    for preset_id, language, reason in run.failed:
        print(f"FAILED: {preset_id} {language} ({reason})")
    print(f"Summary: {len(run.made)} {verb}, {len(run.skipped)} skipped, {len(run.failed)} failed.")
    return 1 if run.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
