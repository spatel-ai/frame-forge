"""Smooth scene changes in Standard pages (D-108, user 2026-12-29: no sudden jumps).

Claude writes each scene as a HyperFrames clip on one track, so a scene vanishes the frame the
next appears: every change is a hard cut, whatever transition the plan named. After the page is
written, `add_scene_fades` lets each scene stay FADE seconds longer and fades the next one in over
it (the two alternate between two tracks, since clips may not overlap on one track; HyperFrames'
own transition guide does the same). Narration timing does not change: each scene still starts
when it did. It only adds time and a fade to whole scenes: nothing is drawn, moved or removed.
`strip_scene_fades` gives back Claude's own page (for an edit, which Claude rewrites).
"""

from __future__ import annotations

import re

FADE_SECONDS = 0.6
_MARK = "data-ff-fade"
_SCRIPT_ID = "ff-scene-fades"
_SECTION_RE = re.compile(r"<section\b[^>]*>", re.IGNORECASE)
_ATTR_RE = r'\b{name}\s*=\s*"([^"]*)"'
_SCRIPT_RE = re.compile(
    rf'<script id="{_SCRIPT_ID}">.*?</script>\n?', re.DOTALL | re.IGNORECASE
)  # fmt: skip
_TRACK_RE = re.compile(r'data-track-index\s*=\s*"(\d+)"', re.IGNORECASE)


def _attr(tag: str, name: str) -> str | None:
    m = re.search(_ATTR_RE.format(name=re.escape(name)), tag, re.IGNORECASE)
    return m.group(1) if m else None


def _set_attr(tag: str, name: str, value: str) -> str:
    pattern = re.compile(_ATTR_RE.format(name=re.escape(name)), re.IGNORECASE)
    if pattern.search(tag):
        return pattern.sub(lambda _m: f'{name}="{value}"', tag, count=1)
    return tag[:-1].rstrip("/") + f' {name}="{value}">'


def _num(value: str) -> str:
    return f"{round(float(value), 3):g}"


def add_scene_fades(page: str, *, fade: float = FADE_SECONDS) -> tuple[str, str]:
    """The page with a fade into every scene after the first, and a note when it was left as it
    was (scenes not one after another on one track, or the fades already added)."""
    if _MARK in page:
        return page, "the scene fades are already in the page"
    scenes: list[tuple[int, int, str, float, float]] = []  # (start, end, id, from, length)
    for m in _SECTION_RE.finditer(page):
        tag = m.group(0)
        ident = _attr(tag, "id") or ""
        if not re.fullmatch(r"scene-\d+", ident) or "clip" not in (_attr(tag, "class") or ""):
            continue
        try:
            start = float(_attr(tag, "data-start") or "")
            length = float(_attr(tag, "data-duration") or "")
        except ValueError:
            return page, f"{ident} has no number for its start or length"
        scenes.append((m.start(), m.end(), ident, start, length))
    if len(scenes) < 2:
        return page, ""
    tracks = {_attr(page[s:e], "data-track-index") for s, e, *_ in scenes}
    if len(tracks) != 1:
        return page, "the scenes are not on one track"
    for (_s, _e, ident, start, length), nxt in zip(scenes, scenes[1:], strict=False):
        if abs(start + length - nxt[3]) > 0.05:
            return page, f"{ident} and {nxt[2]} do not follow each other"
    track = tracks.pop() or "1"
    used = {int(t) for t in _TRACK_RE.findall(page)}
    spare = str(max(used | {int(track)}) + 1)
    out: list[str] = []
    tweens: list[str] = []
    last = 0
    for k, (s, e, ident, start, length) in enumerate(scenes):
        tag = page[s:e]
        overlap = min(fade, scenes[k + 1][4] / 3) if k + 1 < len(scenes) else 0.0
        new = _set_attr(tag, "data-duration", _num(str(length + overlap)))
        new = _set_attr(new, "data-track-index", track if k % 2 == 0 else spare)
        style = (_attr(tag, "style") or "").strip().rstrip(";")
        new = _set_attr(new, "style", f"{style + ';' if style else ''}z-index:{k + 1}")
        new = new[:-1] + f' {_MARK}="{_num(str(length))}|{_attr(tag, "data-track-index") or ""}|'
        new += f'{style.replace(chr(34), "&quot;")}">'
        out.append(page[last:s] + new)
        last = e
        if k > 0:
            into = min(fade, length / 3)
            tweens.append(
                f'tl.fromTo("#{ident}",{{opacity:0}},{{opacity:1,duration:{_num(str(into))},'
                f'ease:"power1.inOut",immediateRender:false}},{_num(str(start))});'
            )
    out.append(page[last:])
    staged = "".join(out)
    script = (
        f'<script id="{_SCRIPT_ID}">(function(){{var tl=window.__timelines&&'
        f'window.__timelines["root"];if(!tl)return;{"".join(tweens)}}})();</script>\n'
    )
    end = staged.lower().rfind("</body>")
    staged = staged + script if end < 0 else staged[:end] + script + staged[end:]
    return staged, ""


def strip_scene_fades(page: str) -> str:
    """Claude's own page again: the fades, tracks, lengths and styles as Claude wrote them."""
    if _MARK not in page:
        return page

    def restore(m: re.Match[str]) -> str:
        tag = m.group(0)
        saved = _attr(tag, _MARK)
        if saved is None:
            return tag
        length, track, style = (saved.split("|", 2) + ["", ""])[:3]
        tag = re.sub(rf'\s*{_MARK}="[^"]*"', "", tag)
        tag = _set_attr(tag, "data-duration", length)
        tag = _set_attr(tag, "data-track-index", track or "1")
        style = style.replace("&quot;", '"')
        if style:
            return _set_attr(tag, "style", style)
        return re.sub(r'\s*style="[^"]*"', "", tag)

    return _SCRIPT_RE.sub("", _SECTION_RE.sub(restore, page))
