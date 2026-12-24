"""Predefined characters for Character Studio: a small gallery the customer chooses from.

Each character is a folder in `characters/<id>/`: `thumbnail.webp` for the page, `sheet.webp`, one
reference sheet with every view, pose and expression on a see-through background, and
`character.json`: the ID, name, look, and where each picture is on the sheet (first the main one).

Claude writes the video page from text and cannot look at a sheet. So when a character is chosen,
its sheet is cut into the labelled pictures and saved in the job's own folder, exactly where
uploaded pictures go; the rest of the pipeline is the same. A `character.json` beside them tells
`character_images.py` whom the customer chose.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from PIL import Image

from .character_images import CHARACTER_DIR_NAME, CLOSE_UP, IDENTITY_FILE, MAIN_POSE
from .character_refs import CHARACTER, pose_name

GALLERY_DIR = Path(__file__).with_name("characters")


@dataclass(frozen=True)
class SheetPicture:
    label: str
    box: tuple[int, int, int, int]  # x, y, width, height on the sheet
    shows: str  # for Claude, e.g. "walking to screen right"


@dataclass(frozen=True)
class GalleryCharacter:
    id: str
    name: str
    description: str  # for the customer
    appearance: str  # for Claude, who cannot see the pictures
    pictures: tuple[SheetPicture, ...]

    @property
    def thumbnail(self) -> Path:
        return GALLERY_DIR / self.id / "thumbnail.webp"

    @property
    def sheet(self) -> Path:
        return GALLERY_DIR / self.id / "sheet.webp"


@cache
def gallery() -> dict[str, GalleryCharacter]:
    """Every predefined character by ID. The files are part of the app, so they are read once."""
    found: dict[str, GalleryCharacter] = {}
    for path in sorted(GALLERY_DIR.glob("*/character.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        pictures = tuple(
            SheetPicture(p["label"], tuple(p["box"]), p["shows"]) for p in data.pop("pictures")
        )
        character = GalleryCharacter(**data, pictures=pictures)
        if character.id != path.parent.name:
            raise ValueError(f"{path} must have the same id as its folder")
        found[character.id] = character
    return found


def store_gallery_character(job_dir: Path, character: GalleryCharacter) -> dict[str, Any]:
    """Cut the reference sheet into the job's character folder; returns the record kept in the
    job's `plan_json`, in the same form as for uploaded pictures."""
    folder = job_dir / CHARACTER_DIR_NAME
    folder.mkdir(parents=True, exist_ok=True)
    taken: set[str] = set()
    record: list[dict[str, Any]] = []
    shows: dict[str, str] = {}
    with Image.open(character.sheet) as source:
        sheet = source.convert("RGBA")
    for i, picture in enumerate(character.pictures):
        x, y, width, height = picture.box
        cell = sheet.crop((x, y, x + width, y + height))
        # The empty margin goes, so the bottom edge is the feet: Claude places the character by it.
        cell = cell.crop(cell.getchannel("A").point(lambda a: 255 if a > 8 else 0).getbbox())
        label = picture.label.replace("close-up", CLOSE_UP)
        pose = MAIN_POSE if i == 0 else pose_name(label, taken)
        taken.add(pose)
        shows[pose] = picture.shows
        cell.save(folder / f"{CHARACTER}-{pose}.png", compress_level=3)
        record.append(
            {
                "label": picture.label,
                "pose": pose,
                "main": i == 0,
                "width": cell.width,
                "height": cell.height,
                "transparent": True,
            }
        )
    identity = {
        "id": character.id,
        "name": character.name,
        "appearance": character.appearance,
        "shows": shows,
    }
    (folder / IDENTITY_FILE).write_text(json.dumps(identity), encoding="utf-8")
    return {"id": character.id, "name": character.name, "references": record}
