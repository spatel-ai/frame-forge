"""The story planner for long videos (D-111): one script becomes ordered segments.

The script is spoken word for word. It is cut into numbered sentences; the planner only decides
which sentences make a scene, which scenes make a segment, and what is seen. Every segment gets
the same characters, backgrounds and art direction, and knows what comes before and after it, so
that pages written apart still tell one story. The result is a manifest: with the frame numbers
added by `set_timing`, it says exactly which frames of the finished video each segment is.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from typing import Any

from .atelier import WorkerAtelierError, call_claude_sync
from .style_guide import planner_style_system_text, reference_brief

MANIFEST_VERSION = 1
FPS = 30
# The voice speaks at most this many characters in one call (atelier.prepare_voiceover_sync).
SEGMENT_MAX_CHARS = 800
# About 30 seconds of speech: one page Claude can write well, and little to lose in a retry.
SEGMENT_TARGET_CHARS = 420
SCENE_TARGET_CHARS = 110
MAX_SEGMENTS = 60
_LONGEST_SENTENCE = 300
# Every length is a multiple of this, so that a page's times are short, exact decimals.
_STEP_FRAMES = 3

_SENTENCE_END = re.compile(r"(?<=[.!?।॥…])[\"'”’)\]]*\s+")
_JSON_FENCE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)


class StoryPlanError(WorkerAtelierError):
    """The planner's answer cannot be used; `problems` say why."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("the story plan cannot be used: " + "; ".join(problems[:5]))
        self.problems = problems


def split_sentences(script: str) -> list[tuple[str, bool]]:
    """The script's sentences in order, each with whether it starts a paragraph. Joined with
    spaces they are the script's words, unchanged. A sentence too long to say in one scene is cut
    at a comma or a space."""
    out: list[tuple[str, bool]] = []
    for line in script.splitlines():
        first = True
        start = 0
        ends = [m.end() for m in _SENTENCE_END.finditer(line)] + [len(line)]
        for end in ends:
            rest = " ".join(line[start:end].split())
            start = end
            while rest:
                piece = rest
                if len(rest) > _LONGEST_SENTENCE:
                    cut = rest.rfind(", ", 0, _LONGEST_SENTENCE) + 1
                    cut = cut or rest.rfind(" ", 0, _LONGEST_SENTENCE)
                    piece = rest[: cut if cut > 0 else _LONGEST_SENTENCE]
                rest = rest[len(piece) :].strip()
                out.append((piece.strip(), first))
                first = False
    return out


def _groups(sentences: list[tuple[str, bool]], target: int, limit: int) -> list[tuple[int, int]]:
    """Runs of sentences (first, last; from 1) of about `target` characters, never over `limit`.
    From 60 % of the target on, a new paragraph starts a new run."""
    runs: list[tuple[int, int]] = []
    first, size = 1, 0
    for number, (text, new_paragraph) in enumerate(sentences, start=1):
        grown = size + len(text) + (1 if size else 0)
        full = grown > limit or size >= target or (new_paragraph and size >= 0.6 * target)
        if size and full:
            runs.append((first, number - 1))
            first, size = number, len(text)
        else:
            size = grown
    runs.append((first, len(sentences)))
    return runs


def offline_plan(script: str) -> dict[str, Any]:
    """The same script always gives this same plan. For mock mode and tests, where no Claude is
    called; the segments follow the paragraphs."""
    sentences = split_sentences(script)
    segments = []
    for first, last in _groups(sentences, SEGMENT_TARGET_CHARS, SEGMENT_MAX_CHARS):
        scenes = _groups(sentences[first - 1 : last], SCENE_TARGET_CHARS, SEGMENT_MAX_CHARS)
        words = " ".join(sentences[first - 1][0].split()[:6]).rstrip(".,!?।")
        segments.append(
            {
                "title": words,
                "summary": sentences[first - 1][0],
                "opens_on": sentences[first - 1][0],
                "ends_on": sentences[last - 1][0],
                "scenes": [
                    {
                        "first_sentence": first + a - 1,
                        "last_sentence": first + b - 1,
                        "on_screen_text": " ".join(sentences[first + a - 2][0].split()[:8]),
                        "visual_query": sentences[first + a - 2][0][:80],
                        "background": "Story setting",
                        "characters": ["Pip"],
                        "action": "Pip acts out what is said",
                        "transition": "cut",
                    }
                    for a, b in scenes
                ],
            }
        )
    return {
        "title": segments[0]["title"],
        "art_direction": "The house style: a full-colour 2D cartoon with solid, outlined shapes.",
        "characters": [{"name": "Pip", "design": "The house guide, exactly as in the rig."}],
        "backgrounds": [{"name": "Story setting", "design": "Dark blue hills in three layers."}],
        "segments": segments,
    }


_SYSTEM = (
    "You plan long animated YouTube videos. You get a finished script as numbered sentences. It "
    "is spoken word for word, so never rewrite, move or leave out a sentence. Different animators "
    "make the segments apart from each other and see only your plan: whatever has to look the "
    "same in the whole video must be written down exactly. Return strict JSON only:\n"
    '{"title": str, "art_direction": str (full-colour cartoon palette, outline, light, mood, '
    "camera), "
    '"characters": [{"name": str, "design": str (a solid cartoon body: build, '
    "skin or fur, hair, clothes, hex colours, size, face; enough to "
    'draw it the same every time)}], "backgrounds": [{"name": str, "design": str (layers, '
    'colours, objects and where they stand)}], "segments": [{"title": str, "summary": str, '
    '"opens_on": str (the picture of its first moment: who stands where, doing what), "ends_on": '
    'str (the same for its last moment), "scenes": [{"first_sentence": int, "last_sentence": int, '
    '"on_screen_text": str (at most 8 words), "visual_query": str, "background": str (a name from '
    'backgrounds), "characters": [str] (names from characters), "action": str, "transition": '
    '"cut"|"fade"|"whip"}]}]}\n'
    "Rules: a segment is one complete part of the story and ends where the story turns, never in "
    "the middle of a thought. Its sentences have at most "
    f"{SEGMENT_MAX_CHARS} characters together, best about {SEGMENT_TARGET_CHARS}. A scene is about "
    "5 to 10 seconds. The scenes together use every sentence once, in order. When a segment goes "
    "on from the one before, its opens_on is that one's ends_on."
)


def _named(items: Any, what: str, problems: list[str]) -> list[dict[str, str]]:
    out = []
    for item in items if isinstance(items, list) else []:
        name = str(item.get("name") or "").strip() if isinstance(item, dict) else ""
        design = str(item.get("design") or "").strip() if isinstance(item, dict) else ""
        if name and design:
            out.append({"name": name, "design": design})
    if not out:
        problems.append(f"{what} needs at least one entry with a name and a design")
    return out


def build_manifest(script: str, language: str, plan: Any, *, planner: str) -> dict[str, Any]:
    """Check a plan and turn it into the manifest, without times yet. Raises StoryPlanError
    listing everything that is wrong, which is also what a repair request tells Claude."""
    sentences = split_sentences(script)
    if not isinstance(plan, dict) or not isinstance(plan.get("segments"), list):
        raise StoryPlanError(["the answer is not a JSON object with a list of segments"])
    problems: list[str] = []
    characters = _named(plan.get("characters"), "characters", problems)
    backgrounds = _named(plan.get("backgrounds"), "backgrounds", problems)
    known = {c["name"] for c in characters}
    places = {b["name"] for b in backgrounds}
    if not str(plan.get("art_direction") or "").strip():
        problems.append("art_direction is empty")
    if not 1 <= len(plan["segments"]) <= MAX_SEGMENTS:
        problems.append(f"there must be 1 to {MAX_SEGMENTS} segments")

    segments: list[dict[str, Any]] = []
    expected = 1
    for index, raw in enumerate(plan["segments"], start=1):
        scenes_in = raw.get("scenes") if isinstance(raw, dict) else None
        if not isinstance(scenes_in, list) or not scenes_in:
            problems.append(f"segment {index} has no scenes")
            continue
        scenes: list[dict[str, Any]] = []
        segment_first = expected
        for number, scene in enumerate(scenes_in, start=1):
            where = f"segment {index} scene {number}"
            first = scene.get("first_sentence") if isinstance(scene, dict) else None
            last = scene.get("last_sentence") if isinstance(scene, dict) else None
            if type(first) is not int or type(last) is not int:
                raise StoryPlanError([*problems, f"{where} has no sentence numbers"])
            if first != expected or not first <= last <= len(sentences):
                raise StoryPlanError(
                    [*problems, f"{where} is sentences {first}-{last}; it must start at {expected}"]
                )
            expected = last + 1
            cast = [str(c) for c in scene.get("characters") or []]
            if not cast or not set(cast) <= known:
                problems.append(f"{where} needs characters from the characters list")
            if str(scene.get("background")) not in places:
                problems.append(f"{where} needs a background from the backgrounds list")
            scenes.append(
                {
                    "scene_number": number,
                    "sentences": [first, last],
                    "narration": " ".join(t for t, _ in sentences[first - 1 : last]),
                    "on_screen_text": str(scene.get("on_screen_text") or "").strip(),
                    "visual_query": str(scene.get("visual_query") or "").strip(),
                    "background": str(scene.get("background")),
                    "characters": cast,
                    "action": str(scene.get("action") or "").strip(),
                    "asset_type": "image",
                    "transition": str(scene.get("transition") or "cut"),
                }
            )
        narration = " ".join(s["narration"] for s in scenes)
        if len(narration) > SEGMENT_MAX_CHARS:
            problems.append(
                f"segment {index} has {len(narration)} characters; the most is {SEGMENT_MAX_CHARS}"
            )
        segments.append(
            {
                "index": index,
                "title": str(raw.get("title") or f"Part {index}").strip()[:120],
                "summary": str(raw.get("summary") or "").strip(),
                "opens_on": str(raw.get("opens_on") or "").strip(),
                "ends_on": str(raw.get("ends_on") or "").strip(),
                "sentences": [segment_first, expected - 1],
                "narration": narration,
                "scenes": scenes,
            }
        )
    if expected != len(sentences) + 1:
        problems.append(f"sentences {expected} to {len(sentences)} are not in any scene")
    if problems:
        raise StoryPlanError(problems)
    return {
        "version": MANIFEST_VERSION,
        "planner": planner,
        "title": str(plan.get("title") or segments[0]["title"]).strip()[:200],
        "language": language,
        "script_sha256": hashlib.sha256(script.encode("utf-8")).hexdigest(),
        "fps": FPS,
        "art_direction": str(plan["art_direction"]).strip(),
        "characters": characters,
        "backgrounds": backgrounds,
        "segments": segments,
    }


def plan_story(
    *,
    script: str,
    language: str,
    pipeline: str,
    claude_cli: str,
    model: str,
    timeout_seconds: float,
) -> tuple[dict[str, Any], float]:
    """(the manifest without times, Claude's cost). An answer with mistakes goes back once."""
    if not claude_cli:
        raise WorkerAtelierError("Claude is off, so this long video cannot be planned")
    numbered = "\n".join(
        f"{'(new paragraph) ' if new else ''}{n}. {t}"
        for n, (t, new) in enumerate(split_sentences(script), start=1)
    )
    messages = [
        {
            "role": "user",
            "content": (
                f"Language: {language}\nScript:\n{numbered}\n\n"
                f"{reference_brief(script, pipeline)}\nReturn strict JSON only."
            ),
        }
    ]
    spent = 0.0
    for last_try in (False, True):
        raw, cost = call_claude_sync(
            claude_cli=claude_cli,
            model=model,
            system_text=_SYSTEM + "\n\n" + planner_style_system_text(),
            user_message="",
            messages=messages,
            max_tokens=16_000,
            timeout_seconds=timeout_seconds,
        )
        spent += cost
        fenced = _JSON_FENCE.match(raw)
        try:
            try:
                answer = json.loads(fenced.group(1) if fenced else raw)
            except ValueError as exc:
                raise StoryPlanError(["the answer is not valid JSON"]) from exc
            return build_manifest(script, language, answer, planner="claude"), spent
        except StoryPlanError as exc:
            if last_try:
                raise
            messages += [
                {"role": "assistant", "content": raw},
                {
                    "role": "user",
                    "content": "The plan was rejected. Fix every problem and return the complete "
                    "JSON again:\n" + "\n".join(f"- {p}" for p in exc.problems[:30]),
                },
            ]
    raise AssertionError("unreachable")


def frames_for(seconds: float) -> int:
    """The frames of a segment whose voice lasts `seconds`: rounded up to a tenth of a second
    and never under one."""
    steps = -(-round(seconds * FPS * 1000) // (1000 * _STEP_FRAMES))
    return max(FPS, int(steps) * _STEP_FRAMES)


def set_timing(manifest: dict[str, Any], frame_counts: list[int]) -> dict[str, Any]:
    """The finished manifest: every segment's first frame and length, every scene's times, and a
    checksum over all of it. The same input gives the same manifest."""
    segments, start = [], 0
    for segment, count in zip(manifest["segments"], frame_counts, strict=True):
        segments.append(
            {
                **segment,
                "start_frame": start,
                "frame_count": count,
                "scenes": _time_scenes(segment["scenes"], count),
            }
        )
        start += count
    body = {k: v for k, v in manifest.items() if k != "sha256"}
    body |= {"segments": segments, "total_frames": start}
    canonical = json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return {**body, "sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest()}


def _time_scenes(scenes: list[dict[str, Any]], frame_count: int) -> list[dict[str, Any]]:
    """Share the segment's frames among its scenes by their letters. The last frame of one scene
    is followed by the first of the next, and together they are exactly the segment."""
    letters = [max(1, len(s["narration"])) for s in scenes]
    steps, total = frame_count // _STEP_FRAMES, sum(letters)
    out, start, spoken = [], 0, 0
    for number, (scene, count) in enumerate(zip(scenes, letters, strict=True), start=1):
        spoken += count
        left = len(scenes) - number  # each later scene keeps at least one step
        end = max(start + 1, min(steps - left, round(steps * spoken / total)))
        seconds = [round(edge * _STEP_FRAMES / FPS, 3) for edge in (start, end)]
        out.append(
            {
                **scene,
                "start_seconds": seconds[0],
                "end_seconds": seconds[1],
                "duration_seconds": round(seconds[1] - seconds[0], 3),
            }
        )
        start = end
    return out


def segment_brief(manifest: dict[str, Any], index: int) -> str:
    """What the animator of one segment is told about the whole story. The shared part is the
    same text for every segment."""
    segments = manifest["segments"]
    here = segments[index - 1]

    def listed(items: list[dict[str, str]]) -> str:
        return "\n".join(f"  - {i['name']}: {i['design']}" for i in items)

    before = (
        f"The part before ends on: {segments[index - 2]['ends_on']}"
        if index > 1
        else "This is the beginning of the video."
    )
    after = (
        f"The next part opens on: {segments[index]['opens_on']}"
        if index < len(segments)
        else "This is the end of the video; land the ending."
    )
    return (
        f'Part {index} of {len(segments)} of one continuous video, "{manifest["title"]}". The '
        "parts are made apart and played without a break, so draw what is shared exactly as "
        "described, and no title card, intro, outro or fade to black at the edges.\n"
        f"SHARED ART DIRECTION: {manifest['art_direction']}\n"
        f"SHARED CHARACTERS:\n{listed(manifest['characters'])}\n"
        f"SHARED BACKGROUNDS:\n{listed(manifest['backgrounds'])}\n"
        f"THIS PART: {here['title']}. {here['summary']}\n"
        f"It opens on: {here['opens_on']}\nIt ends on: {here['ends_on']}\n{before}\n{after}"
    )


_ROOT_TAG = re.compile(r"<[^>]*data-composition-id=\"root\"[^>]*>")


def page_length_check(seconds: float) -> Callable[[str], list[str]]:
    """A page of another length would move every later segment, so it goes back to Claude."""

    def check(page: str) -> list[str]:
        tag = _ROOT_TAG.search(page)
        found = re.search(r'data-duration="([\d.]+)"', tag.group(0)) if tag else None
        try:
            if found and abs(float(found.group(1)) - seconds) < 0.001:
                return []
        except ValueError:
            pass
        return [f'The root div needs data-duration="{seconds:g}" exactly.']

    return check
