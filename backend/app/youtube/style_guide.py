# ruff: noqa: E501  (the embedded SVG rig keeps its markup on one line per element)
"""Character design and animation guidance from the Cartoon Shorts Reference Library (D-091).

Source: the owner's Google Sheet "Cartoon Shorts Reference Library"
(https://docs.google.com/spreadsheets/d/1fDi6fUNm7rGux1vA2BdTFHAAJ9GXUUFN4e6O0bddF44),
snapshot 2026-12-17 in `reference/reference_library.csv` (same columns as the sheet). To refresh,
use File > Download > CSV in Google Sheets and replace that file; keep the header row.

How it is used:
- The sheet has no reusable asset files (every "Related Asset Availability" is Not Available /
  Not Verified) and most references are study-only (licence "Permission Required"; "Do not copy
  Koro"). So references give technique (pacing, staging, gag structure, motion), never characters.
- To avoid designing characters from scratch for every video, Frameforge has one fixed, original
  HOUSE CAST with a ready inline-SVG rig. Every video reuses it, which also keeps videos visually
  consistent.

Standard library only, so `openmontage_worker/style_guide.py` can be an identical copy (the worker
imports nothing from backend/app). A test keeps the two copies and the two CSVs identical.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

LIBRARY_CSV = Path(__file__).resolve().parent / "reference" / "reference_library.csv"
SHEET_URL = "https://docs.google.com/spreadsheets/d/1fDi6fUNm7rGux1vA2BdTFHAAJ9GXUUFN4e6O0bddF44"

_UNKNOWN = re.compile(r"[^.;]*\bTo Be (Reviewed|Verified)\b[^.;]*[.;]?", re.IGNORECASE)
_WORD = re.compile(r"[a-z0-9]+")
_PAREN = re.compile(r"\s*\([^)]*\)")
_CLAUSE = re.compile(r";|\.\s")

# Extra words each pipeline looks for in a reference's genre, category and tags.
_PIPELINE_HINTS: dict[str, tuple[str, ...]] = {
    "animated-explainer": ("explainer", "educational", "storytelling", "stick", "stickman", "2d"),
    "documentary-montage": ("storytelling", "history", "explainer", "narration", "engineering"),
    "cinematic": ("fantasy", "drama", "emotional", "wordless", "adventure", "atmosphere"),
}

# --- The house cast: original Frameforge characters, reused in every video ------------------

HOUSE_PALETTE = {
    "background": "#0F172A",
    "panel": "#1E293B",
    "line": "#F8FAFC",
    "accent": "#F97316",
    "primary": "#6366F1",
    "success": "#10B981",
    "warning": "#F59E0B",
}

HOUSE_CAST_TEXT = """HOUSE CAST (original Frameforge characters; reuse them, do not redesign them):
- PIP, the guide (main narrator/host): tall stick figure; round head r=38 filled #F8FAFC with a
  #0F172A outline; body and limbs 8px #F8FAFC strokes with round caps; signature #F97316 scarf;
  dot eyes, expressive brows, arc mouth. Calm, confident, explains with open-hand gestures.
- NOVA, the sidekick (asks the viewer's question, reacts, gets things wrong first): shorter and
  rounder; same line style; #6366F1 beanie; bigger eyes; bouncier timing than Pip.
- Together they are a contrasting duo (calm/curious). Use Pip alone for simple explainers, both for
  dialogue, comparisons, mistakes and reveals. Props, environments and any extra non-human subject
  the topic needs (a cell, a planet, a machine) are drawn in the same flat line style and palette.
- Palette: background #0F172A, panels #1E293B, lines #F8FAFC, accent #F97316, primary #6366F1,
  success #10B981, warning #F59E0B. System-ui sans-serif captions with high contrast."""

STORY_CAST_TEXT = """STORY CHARACTERS: when the prompt names its own characters (for example a fox and a
star), those characters are the cast, not Pip and Nova. Build each one as its own rig,
<g class="ff-char ff-<name>">, with jointed part groups (ff-body, ff-head and the limbs, ears, tail
or rays it needs) that carry data-origin pivots, drawn in the same flat line style, 8px stroke
weight and palette as the house cast. Keep each character's design identical in every scene. Pip
and Nova appear only if a narrator or guide suits the story. With no named characters, use the
house cast."""

SCENE_REQUIREMENTS = """REQUIRED IN EVERY SCENE (a page that misses any of these is rejected and sent back):
- At least one character rig (an element with class "ff-char") inside that scene's <section>, moved
  by GSAP tweens (walk, gesture, blink, react). Never a still character.
- A drawn SVG background for the setting (sky, forest, mountain, room ...) with depth: 2-3 layers
  moving at different speeds.
- The story is told through staging and action. Captions are short (about 8 words at most); no
  paragraphs, no bullet lists, no text-only or title-card scenes."""

# The rig Claude copies: one <g> per character with jointed limb groups GSAP can rotate.
HOUSE_CAST_RIG_SVG = """<!-- PIP rig: place with transform="translate(x,y)"; scale via an outer <g>. -->
<g class="ff-char ff-pip">
  <g class="ff-body">
    <line class="ff-torso" x1="0" y1="-120" x2="0" y2="0" stroke="#F8FAFC" stroke-width="8" stroke-linecap="round"/>
    <path class="ff-scarf" d="M-22,-126 Q0,-112 22,-126 L18,-104 Q30,-80 14,-70 L6,-104 Q0,-100 -6,-104 Z" fill="#F97316"/>
    <g class="ff-arm-l" data-origin="100% 0%"><line x1="0" y1="-110" x2="-46" y2="-60" stroke="#F8FAFC" stroke-width="8" stroke-linecap="round"/></g>
    <g class="ff-arm-r" data-origin="0% 0%"><line x1="0" y1="-110" x2="46" y2="-60" stroke="#F8FAFC" stroke-width="8" stroke-linecap="round"/></g>
    <g class="ff-leg-l" data-origin="100% 0%"><line x1="0" y1="0" x2="-30" y2="80" stroke="#F8FAFC" stroke-width="8" stroke-linecap="round"/></g>
    <g class="ff-leg-r" data-origin="0% 0%"><line x1="0" y1="0" x2="30" y2="80" stroke="#F8FAFC" stroke-width="8" stroke-linecap="round"/></g>
  </g>
  <g class="ff-head" data-origin="50% 100%">
    <circle cx="0" cy="-166" r="38" fill="#F8FAFC" stroke="#0F172A" stroke-width="5"/>
    <g class="ff-eyes"><circle cx="-13" cy="-170" r="5" fill="#0F172A"/><circle cx="13" cy="-170" r="5" fill="#0F172A"/></g>
    <path class="ff-brows" d="M-22,-184 L-6,-181 M6,-181 L22,-184" stroke="#0F172A" stroke-width="4" stroke-linecap="round"/>
    <path class="ff-mouth" d="M-12,-150 Q0,-140 12,-150" stroke="#0F172A" stroke-width="4" fill="none" stroke-linecap="round"/>
  </g>
</g>
<!-- NOVA rig: same structure, class ff-nova; body 30% shorter (torso y1=-84), head r=34,
     eyes r=7, add a beanie: <path class="ff-beanie" d="M-34,-150 Q0,-196 34,-150 Z" fill="#6366F1"/>
     drawn after the head circle (adjust its y to sit on the head). -->"""

ANIMATION_RULES = """ANIMATION RULES (keep every video consistent):
- Idle: every visible character breathes (ff-body y +-4px, 1.6s sine yoyo) and blinks (ff-eyes
  scaleY 1->0.1->1 over 0.15s) every 2.5-4s.
- Acting: anticipation before big moves (small opposite move first), overshoot then settle
  (ease "back.out(1.7)"), squash/stretch on landings. Walk = legs +-25deg alternating every
  0.25s with a 6px body bob.
- Joints: GSAP ignores CSS transform-origin on SVG, so EVERY rotation of a rig part must pass
  that part's data-origin as transformOrigin, e.g.
  gsap.to(".ff-pip .ff-arm-r", {rotation: -60, transformOrigin: "0% 0%"}) (shoulder);
  ff-arm-l "100% 0%", ff-leg-l "100% 0%", ff-leg-r "0% 0%", ff-head "50% 100%" (neck).
  Without it the limb detaches from the body.
- Story beats per scene: set up the goal, escalate in threes (try, fail bigger, succeed), land the
  payoff on the caption. One clear action per scene; hold the key pose >= 0.6s so captions read.
- Captions: short kinetic typography inside the safe area, timed to the narration of that scene.
- Scene changes: a short fade into every scene is added after you write the page, so do not
  animate the change between scenes yourself and never fade a scene to black, white or any plain
  colour. A scene whose "transition" is "journey" IS a trip from one place to the next: keep the
  travelling character or vehicle near the middle and moving (wheels bounce, legs walk) while the
  background scrolls past from the first place to the next, slowing to a stop on arrival; never
  cut inside it."""

_RULES_TEXT = """REFERENCE USE RULES:
- References are for technique only: pacing, staging, gag structure, motion and mood.
- Never reproduce a referenced character, its name, logo, design or a creator's signature look
  (many are study-only or need permission). Use the house cast instead.
- Fields that were unknown in the library are omitted; do not invent details about references."""


@dataclass(frozen=True)
class Reference:
    ref_id: str
    title: str
    category: str
    subcategory: str
    genre: str
    visual_style: str
    tags: str
    licence: str
    notes: str
    video_format: str

    def search_words(self) -> set[str]:
        text = " ".join(
            (self.category, self.subcategory, self.genre, self.tags.replace("_", " "), self.title)
        ).lower()
        return set(_WORD.findall(text))


def _clean(text: str) -> str:
    """Drop clauses the library marks as unknown ("To Be Reviewed")."""
    return " ".join(_UNKNOWN.sub("", text or "").split()).strip(" ;,.")


def _technique_style(visual_style: str) -> str:
    """Visual style without creator/studio names: "(X style)" parentheticals are removed so the
    brief describes a technique, never a specific creator's look."""
    return " ".join(_PAREN.sub("", visual_style).split()).strip(" ;,.")


def _technique_notes(notes: str) -> str:
    """Keep only what transfers: "study ..." techniques and the runtime (pacing)."""
    kept: list[str] = []
    for clause in _CLAUSE.split(notes):
        c = clause.strip()
        low = c.lower()
        if low.startswith("study ") or low.startswith(("approx.", "duration:")) or "runtime" in low:
            kept.append(c.rstrip("."))
    return "; ".join(kept)


@lru_cache(maxsize=1)
def load_reference_library(path: str = str(LIBRARY_CSV)) -> tuple[Reference, ...]:
    """Read the CSV snapshot. Missing file -> no references (the house cast still applies)."""
    csv_path = Path(path)
    if not csv_path.is_file():
        return ()
    refs: list[Reference] = []
    with csv_path.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            ref_id = (row.get("Reference ID") or "").strip()
            if not ref_id:
                continue
            refs.append(
                Reference(
                    ref_id=ref_id,
                    title=(row.get("Video Title") or "").strip(),
                    category=(row.get("Animation Category") or "").strip(),
                    subcategory=(row.get("Animation Subcategory") or "").strip(),
                    genre=(row.get("Genre / Theme") or "").strip(),
                    visual_style=_technique_style(_clean(row.get("Visual Style") or "")),
                    tags=(row.get("Tags / Keywords") or "").strip(),
                    licence=(row.get("Source / License Information") or "").strip(),
                    notes=_technique_notes(_clean(row.get("Additional Notes") or "")),
                    video_format=(row.get("Video Format") or "").strip(),
                )
            )
    return tuple(refs)


def select_references(
    prompt: str, pipeline: str, *, limit: int = 3, library: tuple[Reference, ...] | None = None
) -> list[Reference]:
    """The `limit` references closest to the topic and pipeline (deterministic, ties by id)."""
    refs = load_reference_library() if library is None else library
    topic = set(_WORD.findall(prompt.lower()))
    hints = set(_PIPELINE_HINTS.get(pipeline, ()))

    def score(ref: Reference) -> tuple[float, str]:
        words = ref.search_words()
        value = 3.0 * len(topic & words) + 2.0 * len(hints & words)
        if ref.video_format.lower() == "youtube shorts":
            value += 0.5  # Frameforge makes short-form video; prefer short-form pacing
        return (-value, ref.ref_id)

    return sorted(refs, key=score)[:limit]


def reference_brief(prompt: str, pipeline: str, *, limit: int = 3) -> str:
    """Per-job block for the user message: the chosen references as technique notes."""
    chosen = select_references(prompt, pipeline, limit=limit)
    if not chosen:
        return "STYLE REFERENCES: none available; follow the house cast and animation rules."
    lines = ["STYLE REFERENCES (technique only, chosen for this topic):"]
    for ref in chosen:
        parts = [f"{ref.category} / {ref.subcategory}", ref.genre]
        if ref.visual_style:
            parts.append(ref.visual_style)
        if ref.notes:
            parts.append(ref.notes)
        lines.append(f"- {ref.ref_id}: " + "; ".join(p for p in parts if p))
    return "\n".join(lines)


def atelier_style_system_text() -> str:
    """Static block appended to the Atelier (HTML animation) system prompt."""
    return "\n\n".join(
        (
            HOUSE_CAST_TEXT,
            STORY_CAST_TEXT,
            "RIG TO COPY:\n" + HOUSE_CAST_RIG_SVG,
            ANIMATION_RULES,
            SCENE_REQUIREMENTS,
            _RULES_TEXT,
        )
    )


def planner_style_system_text() -> str:
    """Static block appended to the scene-planner system prompt."""
    return (
        HOUSE_CAST_TEXT
        + "\n"
        + STORY_CAST_TEXT
        + '\nEvery scene must add "characters" (the names of the characters on screen: the '
        'story\'s own characters, or "Pip"/"Nova") and "action" (one short line of what they do '
        "and where). Plan a story told through action, not a lecture; keep on_screen_text to about "
        "8 words. Keep every other key exactly as specified.\n\n" + _RULES_TEXT
    )


# ---- Checking an authored page (D-092) ------------------------------------------------------

_SECTION_RE = re.compile(r"<section\b([^>]*)>(.*?)</section>", re.S | re.I)
_SCENE_ID_RE = re.compile(r'id="scene-(\d+)"')
_SCRIPT_RE = re.compile(r"<script\b[^>]*>(.*?)</script>", re.S | re.I)


def character_page_problems(doc: str, audio_rel_src: str, scene_count: int) -> list[str]:
    """What stops `doc` from being a character animation the pipeline accepts; empty if none."""
    problems: list[str] = []
    lower = doc.lower()
    for ok, msg in (
        ("<html" in lower, "The answer is not a complete HTML document."),
        (
            'data-composition-id="root"' in doc,
            'The root div with data-composition-id="root" is missing.',
        ),
        (
            "window.__timelines" in doc,
            "The paused GSAP timeline registered on window.__timelines is missing.",
        ),
        (
            audio_rel_src in doc,
            f"The narration <audio> element with src={audio_rel_src} is missing.",
        ),
    ):
        if not ok:
            problems.append(msg)
    scenes: dict[int, str] = {}
    for attrs, body in _SECTION_RE.findall(doc):
        m = _SCENE_ID_RE.search(attrs)
        if m:
            scenes[int(m.group(1))] = body
    for i in range(1, scene_count + 1):
        if i not in scenes:
            problems.append(f'Scene {i}: no <section id="scene-{i}"> element.')
        elif "ff-char" not in scenes[i]:
            problems.append(f'Scene {i}: no character rig (an element with class "ff-char").')
    scripts = " ".join(_SCRIPT_RE.findall(doc))
    if ".ff-" not in scripts:
        problems.append("No GSAP tween moves a character part (no .ff- selector in the timeline).")
    return problems


def check_report_problems(report: Any) -> list[str]:
    """Error findings from a `hyperframes check --json` report as short lines for Claude."""
    out: list[str] = []
    if not isinstance(report, dict):
        return out
    for section, value in report.items():
        findings = value.get("findings") if isinstance(value, dict) else None
        for f in findings or []:
            if not isinstance(f, dict) or f.get("severity") != "error":
                continue
            where = f.get("selector") or ""
            when = f" at {f['time']}s" if f.get("time") is not None else ""
            hint = f" Fix: {f['fixHint']}" if f.get("fixHint") else ""
            out.append(f"[{section}/{f.get('code')}] {where}{when}: {f.get('message')}{hint}"[:500])
    return out[:20]


def repair_request(problems: list[str]) -> str:
    """User message asking Claude to correct its own page."""
    listed = "\n".join(f"- {p}" for p in problems)
    return (
        "Your HTML page was rejected. Fix every problem below and return the complete corrected "
        "HTML document only. Keep the same characters, story, scenes, timings and audio element.\n"
        f"{listed}"
    )
