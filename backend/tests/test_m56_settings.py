"""T-572 (R-89, R-92): M5.6 voice settings, the preset catalogue and its validation. No network."""

from dataclasses import FrozenInstanceError, replace

import pytest
from alembic import command
from sqlalchemy import inspect

from app.core.config import Settings, VoicePreset

FEMALE = {
    "Achernar": "Soft", "Aoede": "Breezy", "Autonoe": "Bright", "Callirrhoe": "Easy-going",
    "Despina": "Smooth", "Erinome": "Clear", "Gacrux": "Mature", "Kore": "Firm",
    "Laomedeia": "Upbeat", "Leda": "Youthful", "Pulcherrima": "Forward", "Sulafat": "Warm",
    "Vindemiatrix": "Gentle", "Zephyr": "Bright",
}  # fmt: skip
MALE = {
    "Achird": "Friendly", "Algenib": "Gravelly", "Algieba": "Smooth", "Alnilam": "Firm",
    "Charon": "Informative", "Enceladus": "Breathy", "Fenrir": "Excitable", "Iapetus": "Clear",
    "Orus": "Firm", "Puck": "Upbeat", "Rasalgethi": "Informative", "Sadachbia": "Lively",
    "Sadaltager": "Knowledgeable", "Schedar": "Even", "Umbriel": "Easy-going",
    "Zubenelgenubi": "Casual",
}  # fmt: skip


def test_catalogue_has_all_thirty_voices_with_unique_ids():
    """R-89: the 30 Gemini TTS voices, 14 female and 16 male, with unique ids."""
    presets = Settings().voice_presets
    assert len(presets) == 30 and len({p.id for p in presets}) == 30
    assert {p.name: p.style for p in presets if p.gender == "female"} == FEMALE
    assert {p.name: p.style for p in presets if p.gender == "male"} == MALE
    # The provider's voice name is case-sensitive and is the display name; the id is lowercase.
    assert all(p.provider_voice == p.name and p.id == p.name.lower() for p in presets)


def test_the_original_ten_presets_keep_their_ids_and_order():
    """Jobs store `voice_preset_id`, so the ids of the first ten presets must never change."""
    assert [p.id for p in Settings().voice_presets[:10]] == [
        "kore", "zephyr", "aoede", "leda", "despina",
        "puck", "charon", "fenrir", "orus", "achird",
    ]  # fmt: skip


def test_voice_preset_is_frozen():
    with pytest.raises(FrozenInstanceError):
        Settings().voice_presets[0].name = "x"  # type: ignore[misc]


def test_preset_by_id():
    s = Settings()
    assert s.preset_by_id("puck") == VoicePreset("puck", "Puck", "male", "Puck", "Upbeat")
    assert s.preset_by_id("zubenelgenubi").provider_voice == "Zubenelgenubi"  # type: ignore[union-attr]
    assert s.preset_by_id("Kore") is None  # ids are lowercase
    assert s.preset_by_id("nobody") is None
    assert s.preset_by_id("") is None


def test_defaults_match_the_interface_sheet(tmp_path):
    s = replace(Settings(), data_dir=tmp_path)
    assert s.preset_language_codes == {
        "English": "English (India)",
        "Hindi": "Hindi (India)",
        "Punjabi": "Punjabi (India)",
    }
    assert set(s.voice_sample_texts) == set(s.languages)
    assert s.voice_sample_texts["Hindi"].startswith("नमस्ते!")
    assert s.voice_sample_texts["Punjabi"].startswith("ਸਤ ਸ੍ਰੀ ਅਕਾਲ!")
    assert s.voice_samples_dir == tmp_path / "voice-samples"
    assert s.spoken_languages == ("Punjabi",)
    assert s.voice_consent_version == "2026-11-17"
    assert s.voice_consent_text.startswith("This is my own voice")
    assert s.max_recording_mb == 10
    assert s.min_recording_seconds == 2.0


def test_duplicate_preset_ids_are_refused():
    a = VoicePreset("kore", "Kore", "female", "Kore", "Firm")
    with pytest.raises(ValueError, match="unique"):
        Settings(voice_presets=(a, a))


def test_bad_gender_is_refused():
    with pytest.raises(ValueError, match="gender"):
        Settings(voice_presets=(VoicePreset("x", "X", "other", "X", "Firm"),))


def test_every_catalogue_preset_has_a_style_and_a_styled_preset_is_accepted():
    """R-89: the shipped catalogue passes the style rule, and so does any preset with one."""
    assert all(p.style.strip() for p in Settings().voice_presets)
    one = VoicePreset("x", "X", "female", "X", "Easy-going")
    assert Settings(voice_presets=(one,)).voice_presets == (one,)


@pytest.mark.parametrize("style", ["", " ", "\t\n"])
def test_a_missing_or_blank_style_is_refused(style):
    """A preset must carry the provider's description; empty and whitespace-only are refused."""
    with pytest.raises(ValueError, match="'x' has no style"):
        Settings(voice_presets=(VoicePreset("x", "X", "female", "X", style),))


def test_a_preset_made_without_a_style_is_refused():
    """The dataclass default is "", so leaving the style out is refused by Settings too."""
    with pytest.raises(ValueError, match="no style"):
        Settings(voice_presets=(VoicePreset("x", "X", "male", "X"),))


def test_every_language_needs_a_code_and_a_sample_sentence():
    codes = {"English": "English (India)", "Hindi": "Hindi (India)"}
    with pytest.raises(ValueError, match="preset_language_codes"):
        Settings(preset_language_codes=codes)
    with pytest.raises(ValueError, match="voice_sample_texts"):
        Settings(voice_sample_texts={"English": "Hi", "Hindi": "Namaste"})


def test_spoken_languages_must_be_among_languages():
    with pytest.raises(ValueError, match="spoken_languages"):
        Settings(spoken_languages=("Klingon",))


def test_migration_adds_and_removes_the_voice_columns(empty_schema, admin_engine):
    """R-92: 0015 adds four nullable columns; downgrading one step removes them."""
    cfg = empty_schema.alembic_config()
    schema = empty_schema.name
    names = {"voice_kind", "voice_preset_id", "voice_consent_version", "voice_consent_at"}
    command.upgrade(cfg, "head")
    cols = {c["name"]: c for c in inspect(admin_engine).get_columns("jobs", schema=schema)}
    assert names <= set(cols)
    assert all(cols[n]["nullable"] and cols[n]["default"] is None for n in names)
    command.downgrade(cfg, "0014")
    cols = {c["name"] for c in inspect(admin_engine).get_columns("jobs", schema=schema)}
    assert not names & cols
    command.upgrade(cfg, "head")
