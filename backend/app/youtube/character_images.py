"""A supplied cartoon character, as PNG poses, for Standard (Atelier) videos (R&D prototype).

`YT_CHARACTER_IMAGES_DIR` names a folder with one character's poses, `<character>-<pose>.png`
(girl-original.png, girl-waving.png ...). The files are copied into the page's `assets/` folder and
Claude is told which pose each scene uses, so the character is the same picture in every scene.
Nothing is trained or registered: a pose that has no PNG cannot be shown. Claude is called with text
only, so it never sees the pictures: it knows them by pose name and size.

A Character Studio job brings its own folder (`<job folder>/character`, written by the backend's
character_refs.py), which is used instead of `YT_CHARACTER_IMAGES_DIR`.

The copy matters: for an authored page OpenMontage runs `render_existing`, which renders the
workspace as it is on disk and does not stage images from the asset manifest (checked in
tools/video/hyperframes_compose.py at the commit pinned in openmontage_worker/Dockerfile).

Standard library only, so `openmontage_worker/character_images.py` can be an identical copy (the
worker imports nothing from backend/app). A test keeps the two copies identical.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import struct
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

log = logging.getLogger("avatar.character_images")

_FILE_NAME = re.compile(r"([a-z0-9]+(?:_[a-z0-9]+)*)-([a-z0-9]+(?:[-_][a-z0-9]+)*)\.png")
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_SECTION = re.compile(r'<section\b[^>]*\bid="scene-(\d+)"[^>]*>(.*?)</section>', re.S | re.I)
_IMAGE_REF = re.compile(
    r"""(?:\b(?:src|href)\s*=\s*["']|url\(\s*["']?)([^"')]+\.(?:png|jpe?g|webp|gif))""", re.I
)
_WORD = re.compile(r"[a-z]+")

# The pose for a scene that names no pose we have, best first.
MAIN_POSE = "original"  # the main picture: the character's identity
_NEUTRAL_POSES = (MAIN_POSE, "standing", "idle", "neutral")
# Directions are often said about something else ("raises her right hand"), so they count last.
_VIEW_POSES = frozenset({"front", "left", "right", "back", "side", "three-quarter"})
CHARACTER_DIR_NAME = "character"
# Beside the pictures of a predefined character (character_gallery.py): who the customer chose.
IDENTITY_FILE = "character.json"
CLOSE_UP = "closeup"  # last part of the pose name of a head-and-shoulders picture
# Words that ask for a pose without naming it.
_SYNONYMS: dict[str, tuple[str, ...]] = {
    "waving": ("hello", "hi", "greet", "bye", "goodbye"),
    "sitting": ("seated", "rest"),
    "walking": ("stroll", "stride"),
}


class CharacterImageError(ValueError):
    """The character folder is set but cannot be used."""


@dataclass(frozen=True)
class CharacterImage:
    character: str
    pose: str
    path: Path
    width: int
    height: int

    @property
    def rel_src(self) -> str:
        """What the page's `src` must be: relative to index.html, as HyperFrames resolves it."""
        return f"assets/{self.path.name}"


def load_character_images(folder: Path | None) -> list[CharacterImage]:
    """The poses in `folder`, by file name; [] when no folder is set (the feature is off).

    A folder that is set but unusable is an error: a video quietly made with another character
    would be worse than a failed job.
    """
    if folder is None:
        return []
    if not folder.is_dir():
        raise CharacterImageError(f"the character image folder does not exist: {folder}")
    images: list[CharacterImage] = []
    for path in sorted(p for p in folder.iterdir() if p.suffix.lower() == ".png"):
        m = _FILE_NAME.fullmatch(path.name)
        if m is None:
            raise CharacterImageError(
                f"{path.name} must be named <character>-<pose>.png in lower case"
            )
        with path.open("rb") as f:
            header = f.read(26)
        if len(header) < 26 or not header.startswith(_PNG_SIGNATURE):
            raise CharacterImageError(f"{path.name} is not a PNG file")
        width, height = struct.unpack(">II", header[16:24])
        if header[25] in (0, 2):  # greyscale or RGB, no alpha channel
            log.warning("%s has no transparency: its background box will be visible", path.name)
        images.append(CharacterImage(m.group(1), m.group(2), path, width, height))
    if not images:
        raise CharacterImageError(f"there are no PNG files in the character image folder: {folder}")
    if len({i.character for i in images}) > 1:
        raise CharacterImageError("the character image folder must hold one character's poses")
    return images


def chosen_character(images: Sequence[CharacterImage]) -> dict[str, Any] | None:
    """The predefined character the customer chose; None for uploaded pictures."""
    path = images[0].path.with_name(IDENTITY_FILE) if images else None
    if path is None or not path.is_file():
        return None
    identity: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return identity


def _chosen_brief(chosen: dict[str, Any]) -> str:
    name = chosen["name"]
    return (
        f'THE CUSTOMER CHOSE THE CHARACTER "{name}". {name} must be the main character of this '
        f"video and appear in every scene. {name} is {chosen['appearance']}. If the story calls "
        f"its hero something else, {name} plays that part. Never change this look, never replace "
        f"{name} with another character, and never describe {name} differently.\n"
    )


def job_character_dir(job: dict[str, Any], work_dir: Path, default: Path | None) -> Path | None:
    """The folder a job takes its character from: its own for a Character Studio job, else
    `default` (the R&D setting)."""
    plan = job.get("plan_json")
    if isinstance(plan, dict) and plan.get("character"):
        return work_dir / CHARACTER_DIR_NAME
    return default


def copy_character_images(images: Sequence[CharacterImage], assets_dir: Path) -> None:
    """Copy the poses into the workspace's `assets/`; the originals are only read."""
    for image in images:
        shutil.copyfile(image.path, assets_dir / image.path.name)


def character_manifest_assets(images: Sequence[CharacterImage]) -> list[dict[str, Any]]:
    """Asset manifest entries, in the same form as the narration's."""
    return [
        {"id": f"character_{i.path.stem}", "type": "image", "path": str(i.path)} for i in images
    ]


def _stem(word: str) -> str:
    """waves, waving, waved -> wav; sits, sitting -> sit. Only for comparing two words."""
    base = re.sub(r"(?:ing|ed|es|s|e)$", "", word) if len(word) > 3 else word
    return base[:-1] if len(base) > 2 and base[-1] == base[-2] else base


def image_for_scene(scene: dict[str, Any], images: Sequence[CharacterImage]) -> CharacterImage:
    """The scene's own "pose", else the pose named first in its action (then its visual query;
    actions before directions), else a neutral one."""
    by_pose = {i.pose: i for i in images}
    named = str(scene.get("pose") or "").strip().lower()
    if named in by_pose:
        return by_pose[named]
    by_stem: dict[str, CharacterImage] = {}
    for image in images:
        for word in (*_WORD.findall(image.pose), *_SYNONYMS.get(image.pose, ())):
            by_stem.setdefault(_stem(word), image)
    for views in (False, True):
        for key in ("action", "visual_query"):
            for word in _WORD.findall(str(scene.get(key) or "").lower()):
                found = by_stem.get(_stem(word))
                if found is None:
                    continue
                if (found.pose in _VIEW_POSES or found.pose.endswith(f"-{CLOSE_UP}")) is views:
                    return found
    return next((by_pose[p] for p in _NEUTRAL_POSES if p in by_pose), images[0])


def planner_character_brief(images: Sequence[CharacterImage]) -> str:
    """Added to the planner's request; "" when there are no PNGs."""
    if not images:
        return ""
    chosen = chosen_character(images)
    name = chosen["name"] if chosen else images[0].character
    close_ups = (
        f"A pose that ends in -{CLOSE_UP} is a large head-and-shoulders shot for showing a "
        "feeling: use it for one or two scenes at most, never for an action.\n"
    )
    return (
        (_chosen_brief(chosen) if chosen else "")
        + f'SUPPLIED CHARACTER: "{name}" is the only character in this video; do not use Pip or '
        f"Nova. The character exists only as pictures in these poses: "
        f"{', '.join(i.pose for i in images)}. Plan at least 3 scenes, with one main action per "
        'scene that one of these poses can show. Add "pose" to every scene: exactly one name from '
        'that list. Say the same in the scene\'s "action", and use different poses across the '
        "scenes where the story allows.\n" + (close_ups if chosen else "")
    )


def atelier_character_brief(images: Sequence[CharacterImage], scenes: list[dict[str, Any]]) -> str:
    """Added to the page request; "" when there are no PNGs."""
    if not images:
        return ""
    cls = f"ff-{images[0].character}"
    main = next((i for i in images if i.pose == MAIN_POSE), None)
    chosen = chosen_character(images)
    shows = chosen["shows"] if chosen else {}
    listed = [
        f"- {i.rel_src} ({i.pose}, {i.width}x{i.height} px)"
        + (f": {shows[i.pose]}" if i.pose in shows else "")
        for i in images
        if i != main
    ]
    files = "\n".join(
        ([f"MAIN CHARACTER (the identity):\n- {main.rel_src} ({main.width}x{main.height} px)"]
         if main else [])
        + (["ADDITIONAL REFERENCES (the same character in other views and poses):"]
           if main and listed else [])
        + listed
    )  # fmt: skip
    per_scene = "\n".join(
        f"- Scene {n}: {image_for_scene(scene, images).rel_src}"
        for n, scene in enumerate(scenes, start=1)
    )
    sheet_rules = (
        "- All of these pictures come from one reference sheet. The full-body ones are at the same "
        "scale: multiply every full-body picture's pixel height by the same factor in every scene, "
        "so the character never grows or shrinks (sitting is shorter for that reason).\n"
        "- Move and stage the character the way each picture faces: a character walking to screen "
        "right moves to screen right, and what it points at is on that side. Do not mirror a "
        "picture. The bottom edge of a full-body picture is where the character touches the "
        "ground.\n"
        f"- A picture that ends in -{CLOSE_UP}.png shows only the head and shoulders and is cut "
        "off straight at the bottom. Use it only as a large close-up (about 800 px high) with its "
        "bottom edge on or below the bottom of the frame, without a ground shadow, in front of a "
        "soft background. Keep its bottom edge out of sight when it moves or tilts. Never stand "
        "it on the ground or show it beside a full-body picture.\n"
    )
    return (
        "\n\n"
        + (_chosen_brief(chosen) if chosen else "")
        + "SUPPLIED CHARACTER (this replaces the house cast and the story-character rules for "
        "this video):\n"
        "The only character is a finished picture, supplied as local PNG files. Do not draw, "
        "redraw or recolour a character in SVG, and do not use Pip or Nova.\n"
        f"{files}\n"
        "You cannot see these pictures: go by their names and sizes, and do not describe details "
        "you were not told. In a name, left and right are the side of the screen the character "
        "faces.\n"
        "Every file is the same one character. Keep the face, hair, clothes, colours and "
        "proportions exactly as they are in the files: no colour filters, no stretching, no "
        "other character.\n"
        "Use at least this picture in each scene:\n"
        f"{per_scene}\n"
        "How to use it:\n"
        f'- In each scene\'s <section>: <div class="ff-char {cls}"><img src="assets/..." alt="">'
        "</div>. Write src exactly as listed. These local files are allowed; use no other image "
        "file.\n"
        "- Keep each picture's aspect ratio (set the height, width auto) and show the character "
        "about the same size in every scene, whole and standing or sitting on the ground, with a "
        "soft shadow under it. Captions and props must not cover it.\n"
        + (sheet_rules if chosen else "")
        + f'- Animate the wrapper with GSAP, scoped by scene ("#scene-1 .{cls}"): enter, move '
        "across the scene, breathe (scaleY 1 to 1.015), bob, lean, small hop, squash and settle, "
        'with transformOrigin "50% 100%". The picture has no joints, so the rules for blinking '
        "and for turning limbs do not apply. To change pose inside a scene, put both pictures in "
        "the wrapper and switch their opacity.\n"
        "- Movement: for a walk, move the wrapper steadily across the ground with a small bob and "
        "tilt at each step (about 0.25 s), and scroll the background layers the other way. To "
        "turn, switch between the front, left, right and back pictures you have, with a quick "
        "scaleX squeeze (1 to 0.85 to 1) at the switch. To sit or stand up, dip the wrapper a "
        "little, then switch pictures while it settles. For a head or hand movement use the "
        "picture that shows it: no single body part can move on its own.\n"
        "- A run is the same as a walk with quicker steps (about 0.16 s) and a bigger bob. For a "
        "jump, dip first, then move the wrapper along an arc (up with ease out, down with ease in) "
        "and settle with a small bounce. React to what happens: a short pause, a lean towards it, "
        "a hop, or the picture with that expression if there is one.\n"
        '- Camera: put each scene\'s set and character in one <div class="ff-camera"> and tween '
        "that div (scale 1 to 1.12 at most, x and y) for slow zooms and tracking. The set must "
        "still cover the whole frame. Keep the captions outside it.\n"
        "- Draw the background, props and captions in SVG/HTML as usual, in a style that suits a "
        "soft 3D-look cartoon."
    )


def character_image_problems(
    doc: str, images: Sequence[CharacterImage], scenes: list[dict[str, Any]]
) -> list[str]:
    """What stops `doc` from showing the supplied character; empty if none (or no PNGs)."""
    if not images:
        return []
    doc = _COMMENT.sub("", doc)
    supplied = {i.rel_src for i in images}
    problems = [
        f"{ref} is not a supplied file, so it cannot be shown. Use only: "
        + ", ".join(sorted(supplied))
        for ref in dict.fromkeys(_IMAGE_REF.findall(doc))
        if ref not in supplied
    ]
    bodies = {int(n): body for n, body in _SECTION.findall(doc)}
    for n, scene in enumerate(scenes, start=1):
        wanted = image_for_scene(scene, images).rel_src
        if n in bodies and wanted not in _IMAGE_REF.findall(bodies[n]):
            problems.append(f"Scene {n}: the supplied character image {wanted} is missing.")
    return problems
