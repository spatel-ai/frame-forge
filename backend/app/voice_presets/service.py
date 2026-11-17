"""Where a preset voice's sample clip lives (M5.6, T-579; D-074)."""

from pathlib import Path

from ..core.config import Settings


def sample_path(settings: Settings, preset_id: str, language: str) -> Path | None:
    """`<voice_samples_dir>/<preset id>/<language>.wav`, or None when the preset or language is
    not in the settings. The path is built only from catalogue values, never from request text."""
    preset = settings.preset_by_id(preset_id)
    if preset is None or language not in settings.languages:
        return None
    return settings.voice_samples_dir / preset.id / f"{language}.wav"
