# ruff: noqa: E501
"""Smooth scene changes in Standard pages (D-108, user 2026-12-29: no sudden jumps)."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from openmontage_worker.scene_changes import add_scene_fades, strip_scene_fades  # noqa: E402

_PAGE = """<html><body><div id="root" data-composition-id="root" data-start="0" data-duration="12">
<section id="scene-1" class="clip" data-start="0" data-duration="4" data-track-index="1">A</section>
<section id="scene-2" class="clip" data-start="4" data-duration="5" data-track-index="1" style="background:#fff">B</section>
<section id="scene-3" class="clip" data-start="9" data-duration="3" data-track-index="1">C</section>
<audio id="nar-0" data-start="0" data-duration="12" data-track-index="2" src="a.wav"></audio>
</div><script>window.__timelines={};const tl=gsap.timeline({paused:true});window.__timelines["root"]=tl;</script>
</body></html>"""


def _sections(page: str) -> dict[str, dict[str, str]]:
    out = {}
    for tag in re.findall(r"<section\b[^>]*>", page):
        attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', tag))
        out[attrs["id"]] = attrs
    return out


def test_each_scene_stays_a_little_longer_and_the_next_fades_in_over_it():
    page, note = add_scene_fades(_PAGE)
    assert note == ""
    s = _sections(page)
    # starts never move, so the narration timing is unchanged
    assert [s[f"scene-{i}"]["data-start"] for i in (1, 2, 3)] == ["0", "4", "9"]
    # each scene but the last holds on while the next fades in (at most a third of the next)
    assert s["scene-1"]["data-duration"] == "4.6"
    assert s["scene-2"]["data-duration"] == "5.6"
    assert s["scene-3"]["data-duration"] == "3"
    # overlapping clips may not share a track: they alternate with a free one (audio is on 2)
    assert [s[f"scene-{i}"]["data-track-index"] for i in (1, 2, 3)] == ["1", "3", "1"]
    assert "z-index:2" in s["scene-2"]["style"] and "background:#fff" in s["scene-2"]["style"]
    assert 'tl.fromTo("#scene-2",{opacity:0}' in page and 'tl.fromTo("#scene-3"' in page
    assert '"#scene-1"' not in page.split('id="ff-scene-fades"')[1]  # the first scene just starts
    assert page.index('id="ff-scene-fades"') > page.index('window.__timelines["root"]=tl')


def test_the_fades_come_off_again_for_an_edit():
    page, _ = add_scene_fades(_PAGE)
    assert strip_scene_fades(page) == _PAGE
    assert strip_scene_fades(_PAGE) == _PAGE


def test_a_page_with_fades_is_never_faded_twice():
    page, _ = add_scene_fades(_PAGE)
    again, note = add_scene_fades(page)
    assert again == page and "already" in note


def test_an_unusual_page_is_left_as_claude_wrote_it():
    gap = _PAGE.replace('data-start="9"', 'data-start="9.5"')
    assert add_scene_fades(gap) == (gap, "scene-2 and scene-3 do not follow each other")
    split = _PAGE.replace('data-start="9" data-duration="3" data-track-index="1"',
                          'data-start="9" data-duration="3" data-track-index="4"')  # fmt: skip
    assert add_scene_fades(split)[1] == "the scenes are not on one track"
    one = '<section id="scene-1" class="clip" data-start="0" data-duration="4">A</section>'
    assert add_scene_fades(one) == (one, "")
