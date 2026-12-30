"""Long YouTube videos made in parts (D-108).

A video longer than a minute is planned once (one story, one scene list, one character sheet),
cut between scenes into parts of about 30 s, and each part is made as its own job, at the same
time as the others, in the customer's chosen mode. The parts are joined with FFmpeg at the end.
This module holds the planning and the pure helpers; worker.py moves the jobs.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from .atelier import WorkerAtelierError, call_claude_sync, plan_scenes_sync
from .claude_cli import ClaudeLimitReached
from .config import WorkerSettings
from .kit import kit_problems, world_problems
from .progress import ProgressFn, no_progress
from .style_guide import atelier_style_system_text

log = logging.getLogger("openmontage_worker")

# Videos up to this length are made in one piece, as before.
SINGLE_MAX_SECONDS = 60
PART_SECONDS = 30.0
# The voice step silently cuts narration at 800 characters (atelier.prepare_voiceover_sync).
NARRATION_LIMIT = 800
_OUTLINE_CHARS = 600
# The Mithi voice speaks about 2.75 words a second (measured on a 5-minute video, D-108), so a
# plan needs this many words a second; at least WORDS_SHARE of them or the video comes out short.
SPEECH_WORDS_PER_SECOND = 2.7
WORDS_SHARE = 0.85

# A pause between joined parts, so one part's voice does not run straight into the next.
JOIN_PAUSE_SECONDS = 0.4

STYLE_SHEET_PROMPT = (
    "You write the style sheet for a planned cartoon that several animators draw in separate "
    "parts, so the whole video looks like one film. Plain text only, no markdown, under 500 "
    "words, in five sections:\n"
    "CHARACTERS: for each story character (not the house cast Pip and Nova), 2 to 4 short "
    "lines: body shape, exact colours as hex codes, clothes, one signature detail, which way "
    "anything they wear faces, and their size as a share of the screen height (for example "
    "'always about one quarter of the screen height'), kept the same in every scene.\n"
    "PLACES: each place the story returns to, with its fixed shapes, exact colours as hex "
    "codes and landmarks (roof, signs, clock, benches), and every vehicle with its colours, so a "
    "place looks the same each time it appears. Places that are parts of one larger place (a "
    "station's gate, platforms, bridge and tower) share one building style and palette.\n"
    "BACKGROUND PEOPLE: one way to draw crowds and passers-by (shape, size, palette), used in "
    "every scene.\n"
    "LIGHT: how day, evening, night and storms change the colours. In dark scenes keep every "
    "character and person visible in their own colours, only dimmer; never turn people into "
    "outlines, silhouettes or ghost shapes.\n"
    "MOMENTS: the video is cut into the parts listed in the message. For each join between "
    "part N and part N+1 write one line 'MOMENT N: ...' describing the one frame where part N "
    "ends and part N+1 begins: the place, the light, who is on screen, where each stands (left, "
    "centre, right), their pose and which way they face. One line per join, nothing else."
)

# Long Standard and Studio videos (user, 2026-12-29): a trip is shown as one moving scene, never
# as a jump from one place to the next. Cinematic is left as it is for now.
JOURNEY_INSTRUCTION = (
    "Journeys: when a character or vehicle travels from one place to another (for example a bus "
    'driving from the hill road to the market), make the trip itself one scene with "transition": '
    '"journey" that starts in the first place and ends arriving at the next, instead of jumping '
    'from one place to the other. Every other scene has "transition": "fade".'
)

KIT_PROMPT = (
    "You draw the reusable drawing kit of a planned cartoon, which several animators place in "
    "their scenes instead of drawing their own, so every part of the video looks the same. "
    "Follow the style sheet exactly (colours, shapes, sizes). Read every scene and draw:\n"
    "- each story character (not the house cast Pip and Nova) in every pose the scenes need "
    "(for example standing, walking or rolling, waving, pointing, holding the story's object, "
    "climbing, happy, worried), facing right (animators flip them to face left), ids "
    "kit-<character>-<pose>;\n"
    "- exactly six background people, kit-crowd-1 to kit-crowd-6, in one shared style;\n"
    "- each story object that matters (for example a lost toy, a gift, a tool), kit-<object>;\n"
    "- each vehicle, side view, wheels on the bottom edge of its viewBox, kit-vehicle-<name>;\n"
    "- sky things the story needs (sun, moon, a cloud, a rainbow), kit-sky-<name>;\n"
    "- the story's WORLDS. A world is one connected place drawn ONCE as a wide strip of "
    "views, so every view of it matches: for example a station's gate, platforms, footbridge "
    "and clock tower are one world, side by side, left to right, in one building style and "
    "palette. Only a place that is not connected (another town, the inside of a house) is its "
    "own world. Each view is 1920 wide, so a world of N views (1 to 4) has viewBox "
    "0 0 N*1920 1080. Draw each world as two symbols with that same viewBox: "
    "kit-world-<name>-back holds everything behind vehicles and people (buildings, walls, "
    "towers, tracks, ground, benches, stalls, signs), with the sky left transparent, also "
    "behind windows, since the animator paints the sky; kit-world-<name>-front holds only "
    "what stands in front of a passing vehicle (pillars, lamp posts, a near fence) and is "
    "transparent everywhere else. In the comment before each -back symbol write its views and "
    "lines, for example 'World station, back. Views: gate at x 0, platform at x 1920, clock "
    "tower at x 3840. Ground y 860 (feet stand here). Track y 780 (vehicle wheels here).' "
    'Places joined by a journey scene (transition "journey") are views of ONE world, in the '
    "order of the trip, joined by the same road or track on the same ground and track lines, so "
    "the camera can follow the trip from one place into the next.\n"
    "Plain daylight colours (animators add night, storm and light on top). "
    'Return ONLY one <svg xmlns="http://www.w3.org/2000/svg"> holding one <defs> with one '
    '<symbol id="kit-…" viewBox="0 0 W H"> per drawing (ids lowercase with hyphens), each '
    "drawing filling its viewBox, and a one-line XML comment just before each symbol saying "
    "what it is. Flat vector shapes only: no text, no script, no images, no links, no "
    "animation, no CSS classes."
)

WORLD_PROMPT = (
    "You build the shared 3D world of a planned cartoon that several animators film in separate "
    "parts with their own cameras, so every part shows the same world and the same characters. "
    "Follow the style sheet exactly (colours, shapes, sizes). Write GLSL ES 3.0 functions only, "
    "for a ray-marched distance-field scene:\n"
    "- vec2 sdWorld(vec3 p): every place of the story as ONE connected world (x = distance, "
    "y = material id), laid out so places that belong together are side by side (a station's "
    "gate, platforms, bridge and tower in one row); ground at y = 0, 1 unit = 1 metre;\n"
    "- one function per story character (not the house cast Pip and Nova), "
    "vec2 sd<Name>(vec3 p, vec4 pose), p in the character's own space (feet at the origin, "
    "facing +x), pose = four documented animation controls (for example walk phase, arm "
    "raise, head turn, squash);\n"
    "- one function per vehicle, vec2 sdVehicle<Name>(vec3 p, float wheelTurn), wheels on y = 0;"
    "\n- vec3 worldMaterial(float id): the base colour of every material id, in daylight.\n"
    "Start with a comment that maps the world: where each place is (x, z ranges), where "
    "vehicles run, and every function with what its pose controls do. Keep it light enough to "
    "render quickly. Return ONLY the GLSL code: no #version, no #include, no uniforms, no main "
    "function, no markdown."
)


class LongVideoError(RuntimeError):
    """The long video cannot be planned into parts; the whole video fails."""


def is_long(job: dict[str, Any]) -> bool:
    """A new video longer than a minute (never an edit or a part)."""
    return (
        int(job.get("target_duration_seconds") or 0) > SINGLE_MAX_SECONDS
        and not job.get("edited_from_id")
        and not job.get("parent_id")
    )


def _seconds(scene: dict[str, Any]) -> float:
    return float(scene.get("duration_seconds") or 5.0)


def check_plan_length(scenes: list[dict[str, Any]], target_seconds: float) -> float:
    """The plan's total length; fails when it is more than 20% away from the asked length."""
    total = round(sum(_seconds(s) for s in scenes), 3)
    if abs(total - target_seconds) > 0.2 * target_seconds:
        raise LongVideoError(
            f"the story plan is {total:g}s long but {target_seconds:g}s was asked for"
        )
    return total


def _plan_words(scenes: list[dict[str, Any]]) -> int:
    return sum(len(str(s.get("narration") or "").split()) for s in scenes)


def _words_wanted(target_seconds: float) -> int:
    return round(target_seconds * SPEECH_WORDS_PER_SECOND)


def check_plan_words(scenes: list[dict[str, Any]], target_seconds: float) -> int:
    """The plan's spoken words; fails when they are too few to fill the asked length, since the
    video is as long as its voice."""
    words, wanted = _plan_words(scenes), _words_wanted(target_seconds)
    if words < WORDS_SHARE * wanted:
        raise LongVideoError(
            f"the story plan has {words} words but about {wanted} are needed for "
            f"{target_seconds:g}s"
        )
    return words


def split_into_parts(
    scenes: list[dict[str, Any]], part_seconds: float = PART_SECONDS
) -> list[list[dict[str, Any]]]:
    """Cut the scenes, in order and only between scenes, into parts of about `part_seconds`.
    A last part shorter than half of that joins the part before it."""
    parts: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    for scene in scenes:
        current.append(scene)
        if sum(_seconds(s) for s in current) >= part_seconds:
            parts.append(current)
            current = []
    if current:
        if parts and sum(_seconds(s) for s in current) < part_seconds / 2:
            parts[-1].extend(current)
        else:
            parts.append(current)
    return parts


def part_narration(scenes: list[dict[str, Any]], *, limit: int = NARRATION_LIMIT) -> str:
    """The words one part speaks: its scenes' narration, joined. Fails instead of letting the
    voice step cut the end off."""
    text = " ".join(
        str(s.get("narration") or "").strip() for s in scenes if str(s.get("narration") or "")
    ).strip()
    if len(text) > limit:
        raise LongVideoError(
            f"one part's narration is {len(text)} characters; the voice takes at most {limit}"
        )
    return text


def fit_scenes_to_voice(scenes: list[dict[str, Any]], audio_seconds: float) -> list[dict[str, Any]]:
    """Scale a part's scenes so they last exactly as long as its voice, shorter or longer, so
    the joined video has no silent gaps between parts."""
    copied = [dict(s) for s in scenes]
    if not copied or audio_seconds <= 0:
        return copied
    total = sum(_seconds(s) for s in copied) or 1.0
    scale = audio_seconds / total
    for scene in copied:
        scene["duration_seconds"] = round(_seconds(scene) * scale, 2)
    rest = round(audio_seconds - sum(s["duration_seconds"] for s in copied[:-1]), 2)
    copied[-1]["duration_seconds"] = rest
    return copied


def continuity_note(
    *,
    outline: str,
    character_sheet: str,
    part_no: int,
    part_count: int,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
    start_moment: str = "",
    end_moment: str = "",
) -> str:
    """What one part needs to know about the whole video, so the parts look like one film."""
    lines = [
        f"This is part {part_no} of {part_count} of one longer video; the parts are joined end "
        "to end, so keep the same look, palette, characters and style as every other part.",
        f"The whole story: {outline.strip()}",
    ]
    if character_sheet.strip():
        lines.append(
            "Draw the story's characters and places exactly as this style sheet says, in every "
            f"scene:\n{character_sheet.strip()}"
        )
    if before:
        lines.append(f"Just before this part: {str(before.get('narration') or '').strip()}")
    else:
        lines.append("This part opens the video.")
    if after:
        lines.append(f"Just after this part: {str(after.get('narration') or '').strip()}")
    else:
        lines.append("This part ends the video.")
    # Sir's keyframes: one part ends on exactly the frame the next one starts on.
    lines.append(
        "Do not fade or cut to black, white or any plain colour at the start or end of this "
        "part: the parts are joined directly. Characters stand on the ground or on something "
        "under them (a ladder, a seat, a roof); nobody floats unless the story says they fly."
    )
    if start_moment.strip():
        lines.append(f"Open your first scene exactly on this frame: {start_moment.strip()}")
    if end_moment.strip():
        lines.append(f"Close your last scene exactly on this frame: {end_moment.strip()}")
    return "\n".join(lines)


def concat_command(
    part_paths: list[Path], list_file: Path, output: Path, fps: int = 30
) -> list[str]:
    """Return the command that joins the parts, re-encoded to one format (1920x1080, one frame
    rate, H.264 and AAC 48 kHz) so parts made by different modes fit. Every part but the last
    ends with a JOIN_PAUSE_SECONDS pause (last frame held, silence). `list_file` records which
    parts were joined, for debugging."""
    list_file.write_text(
        "".join(f"file '{str(p.resolve())}'\n" for p in part_paths), encoding="utf-8"
    )
    inputs: list[str] = []
    chains: list[str] = []
    joined = ""
    last = len(part_paths) - 1
    for i, path in enumerate(part_paths):
        inputs += ["-i", str(path)]
        hold = f",tpad=stop_mode=clone:stop_duration={JOIN_PAUSE_SECONDS}" if i < last else ""
        pad = f",apad=pad_dur={JOIN_PAUSE_SECONDS}" if i < last else ""
        chains.append(
            f"[{i}:v]scale=1920:1080:force_original_aspect_ratio=decrease,"
            f"pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps}{hold}[v{i}]"
        )
        chains.append(f"[{i}:a]aresample=48000,aformat=channel_layouts=stereo{pad}[a{i}]")
        joined += f"[v{i}][a{i}]"
    chains.append(f"{joined}concat=n={len(part_paths)}:v=1:a=1[v][a]")
    return [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        *inputs,
        "-filter_complex",
        ";".join(chains),
        "-map",
        "[v]",
        "-map",
        "[a]",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-movflags",
        "+faststart",
        str(output),
    ]


def style_sheet_sync(
    *,
    plan: dict[str, Any],
    part_count: int,
    part_scenes: list[list[int]],
    claude_cli: str,
    model: str,
    timeout_seconds: float,
) -> str:
    """One short Claude call that fixes how the characters, places, crowds and light look, for
    every part (the style sheet)."""
    if not claude_cli:
        raise LongVideoError("Claude is off, so this long video cannot be planned")
    raw, _cost = call_claude_sync(
        claude_cli=claude_cli,
        model=model,
        system_text=STYLE_SHEET_PROMPT,
        user_message=json.dumps(
            {
                "scenes": plan.get("scenes") or [],
                "parts": [
                    {"part": n, "scenes": nums} for n, nums in enumerate(part_scenes, start=1)
                ],
                "joins": part_count - 1,
            },
            ensure_ascii=False,
        ),
        max_tokens=1200,
        timeout_seconds=timeout_seconds,
    )
    sheet = raw.strip()
    if not sheet:
        raise LongVideoError("Claude returned an empty style sheet")
    return "" if sheet.upper() == "NONE" else sheet


_MOMENT_RE = re.compile(r"^\s*MOMENT\s+(\d+)\s*:\s*(.+?)\s*$", re.MULTILINE | re.IGNORECASE)
_SVG_FENCE_RE = re.compile(r"^```(?:svg|xml|html)?\s*\n(.*?)\n```\s*$", re.DOTALL)
_GLSL_FENCE_RE = re.compile(r"^```(?:glsl|c)?\s*\n(.*?)\n```\s*$", re.DOTALL)


def boundary_moments(sheet: str, part_count: int) -> list[str]:
    """The moment at each join (MOMENT 1 is where part 1 ends and part 2 begins); empty where
    the sheet has none."""
    found = {int(n): text for n, text in _MOMENT_RE.findall(sheet)}
    return [found.get(n, "") for n in range(1, part_count)]


def kit_sync(
    *, plan: dict[str, Any], sheet: str, claude_cli: str, model: str, timeout_seconds: float
) -> str:
    """One Claude call that draws the kit (see KIT_PROMPT and kit.py)."""
    raw, _cost = call_claude_sync(
        claude_cli=claude_cli,
        model=model,
        system_text=KIT_PROMPT + "\n\n" + atelier_style_system_text(),
        user_message=json.dumps(
            {"style_sheet": sheet, "scenes": plan.get("scenes") or []}, ensure_ascii=False
        ),
        max_tokens=16000,
        timeout_seconds=timeout_seconds,
    )
    kit = raw.strip()
    m = _SVG_FENCE_RE.match(kit)
    return m.group(1).strip() if m else kit


def world_sync(
    *, plan: dict[str, Any], sheet: str, claude_cli: str, model: str, timeout_seconds: float
) -> str:
    """One Claude call that builds Cinematic's shared 3D world (see WORLD_PROMPT)."""
    raw, _cost = call_claude_sync(
        claude_cli=claude_cli,
        model=model,
        system_text=WORLD_PROMPT,
        user_message=json.dumps(
            {"style_sheet": sheet, "scenes": plan.get("scenes") or []}, ensure_ascii=False
        ),
        max_tokens=16000,
        timeout_seconds=timeout_seconds,
    )
    world = raw.strip()
    m = _GLSL_FENCE_RE.match(world)
    return m.group(1).strip() if m else world


def _build_world(plan: dict[str, Any], sheet: str, settings: WorkerSettings) -> str:
    """The 3D world, or "" when it could not be built: the video then goes on with the style
    sheet alone, so a world never fails a video or adds a retry."""
    try:
        world = world_sync(
            plan=plan,
            sheet=sheet,
            claude_cli=settings.claude_cli,
            model=settings.claude_model,
            timeout_seconds=settings.claude_atelier_timeout_seconds,
        )
    except ClaudeLimitReached:
        raise  # out of Claude's limit: pause the video, never go on without the world (D-110)
    except Exception as exc:  # noqa: BLE001 - any failure means no world, never a failed video
        log.warning("long video | the 3D world could not be built: %s", exc)
        return ""
    problems = world_problems(world)
    if problems:
        log.warning("long video | the 3D world is not used: %s", "; ".join(problems))
        return ""
    return world


def _draw_kit(plan: dict[str, Any], sheet: str, settings: WorkerSettings) -> str:
    """The kit, or "" when it could not be drawn: the video then goes on with the style sheet
    alone, so a kit never fails a video or adds a retry."""
    try:
        kit = kit_sync(
            plan=plan,
            sheet=sheet,
            claude_cli=settings.claude_cli,
            model=settings.claude_model,
            timeout_seconds=settings.claude_atelier_timeout_seconds,
        )
    except ClaudeLimitReached:
        raise  # out of Claude's limit: pause the video, never go on without the kit (D-110)
    except Exception as exc:  # noqa: BLE001 - any failure means no kit, never a failed video
        log.warning("long video | the drawing kit could not be drawn: %s", exc)
        return ""
    problems = kit_problems(kit)
    if problems:
        log.warning("long video | the drawing kit is not used: %s", "; ".join(problems))
        return ""
    return kit


def _mock_plan(target: int) -> dict[str, Any]:
    count = max(2, round(target / 10))
    seconds = round(target / count, 2)
    return {
        "title": "Mock long video",
        "narration": "A mock story told in parts.",
        "scenes": [
            {"duration_seconds": seconds, "narration": f"Mock scene {n}."}
            for n in range(1, count + 1)
        ],
    }


def _plan(
    job: dict[str, Any], settings: WorkerSettings, target: int, instruction: str
) -> dict[str, Any]:
    try:
        plan, _cost = plan_scenes_sync(
            prompt=str(job.get("prompt") or ""),
            language=str(job.get("language") or "English"),
            pipeline=str(job.get("pipeline") or "animated-explainer"),
            tier=str(job.get("tier") or "standard"),
            target_duration_seconds=target,
            claude_cli=settings.claude_cli,
            model=settings.claude_model,
            timeout_seconds=settings.claude_cli_timeout_seconds,
            extra_instruction=instruction,
        )
    except WorkerAtelierError as exc:
        raise LongVideoError(str(exc)) from exc
    return plan


def plan_long_video(
    job: dict[str, Any], settings: WorkerSettings, progress: ProgressFn = no_progress
) -> dict[str, Any]:
    """Plan the whole video and cut it into parts. Returns {"plan": ..., "parts": [{"index",
    "scenes", "narration", "note", "seconds"}]}. Mock mode needs no Claude."""
    target = int(job.get("target_duration_seconds") or 0)
    progress("Writing the story")
    if settings.worker_mode == "mock":
        plan, sheet = _mock_plan(target), ""
    else:
        if not settings.claude_cli:
            raise LongVideoError("Claude is off, so this long video cannot be planned")
        wanted = _words_wanted(target)
        instruction = (
            f"Narration length: the voice speaks about {SPEECH_WORDS_PER_SECOND:g} words a "
            f"second, so write about {wanted} words of narration in total across the scenes."
        )
        if str(job.get("mode") or "standard") != "cinematic":
            instruction += " " + JOURNEY_INSTRUCTION
        plan = _plan(job, settings, target, instruction)
        scenes = list(plan.get("scenes") or [])
        words = _plan_words(scenes)
        if words < WORDS_SHARE * wanted:
            # One more try, telling Claude how short it was; a second short plan fails below.
            plan = _plan(
                job,
                settings,
                target,
                f"{instruction} Your last plan had only {words} words, so the video would be "
                f"too short. Write fuller narration for every scene.",
            )
    scenes = list(plan.get("scenes") or [])
    check_plan_length(scenes, target)
    if settings.worker_mode != "mock":
        check_plan_words(scenes, target)
    groups = split_into_parts(scenes)
    kit = ""
    if settings.worker_mode != "mock":
        progress("Designing the characters and places")
        numbers: list[list[int]] = []
        n = 0
        for group in groups:
            numbers.append(list(range(n + 1, n + len(group) + 1)))
            n += len(group)
        sheet = style_sheet_sync(
            plan=plan,
            part_count=len(groups),
            part_scenes=numbers,
            claude_cli=settings.claude_cli,
            model=settings.claude_model,
            timeout_seconds=settings.claude_cli_timeout_seconds,
        )
        if str(job.get("mode") or "standard") == "cinematic":
            # Cinematic draws in 3D: one shared world and cast, filmed by every part's camera.
            progress("Building the 3D world")
            kit = _build_world(plan, sheet, settings)
        else:
            progress("Drawing the characters and places")
            kit = _draw_kit(plan, sheet, settings)
    moments = boundary_moments(sheet, len(groups))
    outline = str(plan.get("narration") or "").strip()[:_OUTLINE_CHARS]
    parts = []
    for i, group in enumerate(groups):
        parts.append(
            {
                "index": i + 1,
                "scenes": group,
                "narration": part_narration(group),
                "seconds": round(sum(_seconds(s) for s in group), 2),
                "note": continuity_note(
                    outline=outline,
                    character_sheet=sheet,
                    part_no=i + 1,
                    part_count=len(groups),
                    before=groups[i - 1][-1] if i > 0 else None,
                    after=groups[i + 1][0] if i + 1 < len(groups) else None,
                    start_moment=moments[i - 1] if i > 0 else "",
                    end_moment=moments[i] if i < len(moments) else "",
                ),
                "kit": kit,
            }
        )
    return {
        "plan": {**plan, "character_sheet": sheet, "kit_svg": kit, "editable": False},
        "parts": parts,
    }
