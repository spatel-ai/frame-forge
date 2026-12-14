"""Versioned cinematic prompt template with Anthropic prompt caching (US-049)."""

from __future__ import annotations

import json
from typing import Any

PROMPT_VERSION = "2026-12-11.v1"

CINEMATIC_SYSTEM_PROMPT = """You are Frameforge's senior vertical-video director and scriptwriter.
Prompt template version: 2026-12-11.v1

Return ONE valid JSON object ONLY (no markdown fences, no prose before or after).

MANDATORY PRODUCTION & TIMING STANDARDS:
- Total duration: strictly between 10 and 20 seconds (shot_list durations must sum to total).
- Spoken cadence: ~2.5 spoken words/s (25-50 words for 10-20 s). NEVER exceed 3.0 words/s.
- Format & delivery targets (to obey in visual specs, text placement, and pacing):
  - Frame size: 9:16 vertical, 1080 x 1920
  - Frame rate: 30 fps (or 24 fps cinematic preset)
  - Video codec target: H.264 High, yuv420p, CRF 18, faststart
  - Audio target: AAC, 48 kHz stereo, 192-320 kbps, -14 LUFS integrated, -1 dBTP peak
  - Music under voice: ducked 18-24 dB below dialogue
  - Caption safe zone: keep text out of roughly top 12%, bottom 25%, and right 10% of 9:16 frame.

FOUR REQUIRED BEATS (in exact order covering 0 to total_duration_seconds):
1. "hook" (0-2 s): grab attention immediately.
2. "setup" (2-6 s): frame the problem or context.
3. "turn" (6-14 s): deliver the core insight, demo, or twist.
4. "payoff" (last 2-4 s): deliver the payoff and clear call to action.

REQUIRED STRICT JSON SCHEMA:
{
  "language": "English | Hindi | Punjabi",
  "total_duration_seconds": <number 10..20>,
  "character_bible": {
    "name": "<string>",
    "personality": "<string>",
    "visual_spec": "<string describing 9:16 1080x1920 framing, wardrobe, lighting>",
    "voice_direction": "<string describing tone, pace ~2.5 wps, -14 LUFS delivery>"
  },
  "beats": [
    {"beat": "hook", "start_seconds": 0, "end_seconds": <number>, "summary": "<string>"},
    {"beat": "setup", "start_seconds": <number>, "end_seconds": <number>, "summary": "<string>"},
    {"beat": "turn", "start_seconds": <number>, "end_seconds": <number>, "summary": "<string>"},
    {
      "beat": "payoff",
      "start_seconds": <number>,
      "end_seconds": <total_duration_seconds>,
      "summary": "<string>"
    }
  ],
  "script_lines": [
    {"speaker": "<string>", "text": "<spoken line>", "beat": "hook|setup|turn|payoff"}
  ],
  "shot_list": [
    {
      "scene_number": <integer >= 1>,
      "beat": "hook|setup|turn|payoff",
      "duration_seconds": <number > 0>,
      "shot_size": "<e.g. close-up, medium, wide>",
      "camera_move": "<e.g. static, slow push-in, pan>",
      "on_screen_text": "<short safe-zone caption>",
      "dialogue_line": "<exact spoken line for this scene>",
      "sfx": "<sound effect / ducked music cue>",
      "transition": "<cut, match-cut, whip-pan>",
      "caption_safe_zone": "Keep text clear of top 12%, bottom 25%, right 10%"
    }
  ],
  "publishing_copy": {
    "title": "<string>",
    "description": "<string>",
    "hashtags": ["#tag1", "#tag2"],
    "cover_text": "<short hook inside safe zone>"
  }
}

SAFETY: Never produce illegal, self-harm, violent, fraudulent, or hateful content.
Write all spoken script_lines and publishing copy strictly in the requested language."""


def build_anthropic_system_blocks() -> list[dict[str, Any]]:
    """Return cached system prompt blocks for Anthropic Messages API."""
    return [
        {
            "type": "text",
            "text": CINEMATIC_SYSTEM_PROMPT,
            "cache_control": {"type": "ephemeral"},
        }
    ]


def build_generation_messages(
    idea: str,
    language: str,
    *,
    draft_json: str | None = None,
) -> list[dict[str, str]]:
    """Build user message(s) for generating or Opus-finalizing a script JSON document."""
    base = (
        f"Requested language: {language}\n"
        f"Customer idea: {idea.strip()}\n"
        "Target 12-16 seconds total duration and ~2.5 spoken words per second (<= 3.0 wps). "
        "Output ONLY the single strict JSON document."
    )
    if draft_json:
        base += (
            "\n\nHere is a rough draft to refine, tighten timing/words-per-second, and polish into "
            f"the final strict JSON:\n{draft_json}"
        )
    return [{"role": "user", "content": base}]


def build_repair_messages(
    idea: str,
    language: str,
    bad_output: str,
    errors: list[str],
) -> list[dict[str, str]]:
    """Build a focused revision turn to fix schema, duration, or WPS violations."""
    error_summary = json.dumps(errors, ensure_ascii=False)
    return [
        {
            "role": "user",
            "content": (
                f"Requested language: {language}\n"
                f"Customer idea: {idea.strip()}\n"
                f"Your previous output failed strict validation with:\n{error_summary}\n"
                "Fix every error and return ONLY one valid JSON object matching the schema "
                "(total_duration_seconds within 10-20 s, spoken cadence <= 3.0 words/s, "
                "four beats hook/setup/turn/payoff).\n"
                f"Previous output:\n{bad_output}"
            ),
        }
    ]
