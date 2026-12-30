"""The Making-of page of a long video (D-109): pure helpers over what the worker saved.

The drawings are Claude's kit (D-108), already checked for scripts, event handlers and links when
it was drawn. Each is served alone as an SVG picture, shown only in <img>, where nothing runs.
"""

from __future__ import annotations

import html
import re
from typing import Any

_SYMBOL_RE = re.compile(r"<symbol\b[^>]*>.*?</symbol>", re.DOTALL | re.IGNORECASE)
_ID_RE = re.compile(r'\bid="(kit-[a-z0-9-]+)"')
_VIEWBOX_RE = re.compile(r'\bviewBox="([\d.\s-]+)"')
_MOMENT_RE = re.compile(r"^\s*MOMENT\s+(\d+)\s*:\s*(.+?)\s*$", re.MULTILINE | re.IGNORECASE)
PICTURES = ("first", "middle", "last")
# Behind a world strip, so its transparent sky shows as sky.
_SKY = "#dceefb"


def _comment_before(text: str) -> str:
    stripped = text.rstrip()
    if not stripped.endswith("-->"):
        return ""
    start = stripped.rfind("<!--")
    return " ".join(stripped[start + 4 : -3].split()) if start >= 0 else ""


def kit_drawings(kit: str) -> list[dict[str, str]]:
    """Each drawing of an SVG kit: id, description, viewBox and symbol. Empty for anything that
    is not an SVG kit (Cinematic's 3D world)."""
    found: list[dict[str, str]] = []
    for m in _SYMBOL_RE.finditer(kit or ""):
        tag = m.group(0)[: m.group(0).index(">") + 1]
        ident = _ID_RE.search(tag)
        box = _VIEWBOX_RE.search(tag)
        if not ident or not box or len(box.group(1).split()) != 4:
            continue
        found.append(
            {
                "id": ident.group(1),
                "description": _comment_before(kit[: m.start()]),
                "view_box": " ".join(box.group(1).split()),
                "symbol": m.group(0),
            }
        )
    return found


_VIEWS_RE = re.compile(r"Views?:\s*(.+?)(?:\.\s|\.$|$)", re.IGNORECASE)
_AT_X_RE = re.compile(r"\s+at\s+x\s*-?\d+(?:\.\d+)?", re.IGNORECASE)
_BRACKETS_RE = re.compile(r"\s*\([^)]*\)")


def caption(ident: str, description: str) -> str:
    """The words under a drawing, for a customer: a world names its views; other drawings keep
    Claude's description without the measurements in brackets."""
    name = ident.removeprefix("kit-").removeprefix("world-").removesuffix("-back")
    plain = name.replace("-", " ").strip().capitalize()
    if ident.startswith("kit-world-"):
        views = _VIEWS_RE.search(description)
        if not views:
            return plain
        names = [_AT_X_RE.sub("", v).strip() for v in re.split(r",\s*(?:and\s+)?", views.group(1))]
        return " · ".join(n[:1].upper() + n[1:] for n in names if n) or plain
    text = " ".join(_BRACKETS_RE.sub("", description).split()).strip()
    return text or plain


def drawing_group(ident: str) -> str | None:
    """Where a drawing is shown on the page; None for a world's front piece, which is shown
    inside its back piece."""
    if ident.startswith("kit-world-"):
        return None if ident.endswith("-front") else "world"
    if ident.startswith("kit-vehicle-"):
        return "vehicles"
    if ident.startswith("kit-crowd-"):
        return "crowd"
    return "characters"


def drawing_svg(kit: str, ident: str) -> str | None:
    """One drawing as a standalone SVG picture; a world's back piece comes with its front piece
    over it, on a light sky."""
    by_id = {d["id"]: d for d in kit_drawings(kit)}
    drawing = by_id.get(ident)
    if drawing is None or drawing_group(ident) is None:
        return None
    box = drawing["view_box"]
    symbols = [drawing["symbol"]]
    uses = [f'<use href="#{html.escape(ident)}"/>']
    background = ""
    if ident.startswith("kit-world-"):
        _x, _y, w, h = box.split()
        background = f'<rect width="{w}" height="{h}" fill="{_SKY}"/>'
        front = by_id.get(ident.removesuffix("-back") + "-front")
        if front is not None:
            symbols.append(front["symbol"])
            uses.append(f'<use href="#{html.escape(front["id"])}"/>')
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{box}">'
        f"<defs>{''.join(symbols)}</defs>{background}{''.join(uses)}</svg>"
    )


def join_moments(sheet: str, part_count: int) -> list[str]:
    """The planned moment at each join (MOMENT 1 is between parts 1 and 2); empty where none."""
    found = {int(n): text for n, text in _MOMENT_RE.findall(sheet or "")}
    return [found.get(n, "") for n in range(1, max(0, part_count))]


def part_state(status: str) -> str:
    """A part's state as the customer reads it."""
    return {
        "queued": "waiting",
        "paused": "waiting",  # waits for Continue (D-110)
        "rendering": "making",
        "completed": "done",
    }.get(status, "stopped")


def part_window(plan: dict[str, Any] | None, index: int) -> tuple[float, float] | None:
    """Where part `index` (1-based) sits in the joined video, once it is joined."""
    times = (plan or {}).get("part_times") or []
    if not 1 <= index <= len(times):
        return None
    t = times[index - 1]
    return float(t["start"]), float(t["end"])
