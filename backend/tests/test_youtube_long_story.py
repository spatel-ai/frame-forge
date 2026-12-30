"""D-111: the story planner of long videos. Same script, same manifest; no word is lost; every
segment knows the whole story. Claude's answers are fixtures, so nothing here is paid."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import openmontage_worker.long_story as story  # noqa: E402

SCRIPT = "\n".join(
    " ".join(f"In part {p} the fox walks on, step {s}, past the old {thing}." for s in range(1, 7))
    for p, thing in enumerate(("mill", "bridge", "tower", "harbour"), start=1)
)


def _manifest() -> dict:
    return story.build_manifest(SCRIPT, "English", story.offline_plan(SCRIPT), planner="offline")


def test_segments_keep_every_word_in_order_and_follow_the_paragraphs():
    m = _manifest()
    assert " ".join(s["narration"] for s in m["segments"]) == " ".join(SCRIPT.split())
    assert len(m["segments"]) == 4
    assert [s["sentences"] for s in m["segments"]] == [[1, 6], [7, 12], [13, 18], [19, 24]]
    assert all(len(s["narration"]) <= story.SEGMENT_MAX_CHARS for s in m["segments"])


@pytest.mark.parametrize(
    "script",
    [
        "word " * 900,  # no punctuation at all
        "x" * 1500,  # not even a space
        "यह कहानी एक लोमड़ी की है। वह चलती है। " * 40,
        '"Wait!" said Pip. "Why?" ' * 60,
    ],
)
def test_difficult_scripts_lose_nothing(script):
    plan = story.offline_plan(script)
    m = story.build_manifest(script, "English", plan, planner="offline")
    spoken = "".join(s["narration"] for s in m["segments"])
    assert "".join(spoken.split()) == "".join(script.split())


def test_the_same_script_gives_the_same_manifest_and_every_change_another_checksum():
    counts = [900, 903, 930, 1200]
    first, second = (story.set_timing(_manifest(), counts) for _ in range(2))
    assert first == second
    assert story.set_timing(first, counts) == first
    assert story.set_timing(_manifest(), [900, 903, 930, 1203])["sha256"] != first["sha256"]


def test_boundaries_are_explicit_and_scenes_fill_their_segment_exactly():
    m = story.set_timing(_manifest(), [900, 903, 930, 1200])
    assert [s["start_frame"] for s in m["segments"]] == [0, 900, 1803, 2733]
    assert m["total_frames"] == 3933
    for segment in m["segments"]:
        edges = [0.0]
        for scene in segment["scenes"]:
            assert scene["start_seconds"] == edges[-1] < scene["end_seconds"]
            edges.append(scene["end_seconds"])
        assert edges[-1] == segment["frame_count"] / 30


def test_a_voice_always_fits_in_its_segment():
    for ms in range(1, 40_000, 37):
        frames = story.frames_for(ms / 1000)
        assert frames % 3 == 0 and frames >= 30
        assert frames / 30 >= ms / 1000
        assert frames == 30 or frames / 30 - ms / 1000 < 0.1001


def test_every_segment_gets_the_same_world_and_its_neighbours():
    plan = story.offline_plan(SCRIPT)
    plan["characters"] = [{"name": "Rusty", "design": "orange fox, green scarf, 8px outline"}]
    plan["backgrounds"] = [{"name": "River", "design": "blue river, three hills"}]
    for number, segment in enumerate(plan["segments"], start=1):
        segment["opens_on"], segment["ends_on"] = f"open-{number}", f"end-{number}"
        for scene in segment["scenes"]:
            scene["characters"], scene["background"] = ["Rusty"], "River"
    m = story.build_manifest(SCRIPT, "English", plan, planner="claude")
    briefs = [story.segment_brief(m, i) for i in range(1, 5)]
    for brief in briefs:
        assert "orange fox, green scarf, 8px outline" in brief
        assert "blue river, three hills" in brief
        assert m["art_direction"] in brief
    assert "The part before ends on: end-1" in briefs[1]
    assert "The next part opens on: open-3" in briefs[1]
    assert "beginning of the video" in briefs[0] and "end of the video" in briefs[3]


def _break(change) -> dict:
    plan = story.offline_plan(SCRIPT)
    change(plan)
    return plan


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (lambda p: p["segments"].pop(1), "it must start at 7"),
        (lambda p: p["segments"].pop(), "are not in any scene"),
        (lambda p: p["segments"].reverse(), "it must start at 1"),
        (lambda p: p["segments"][0]["scenes"][0].update(characters=["Bob"]), "characters list"),
        (lambda p: p["segments"][0]["scenes"][0].update(background="Moon"), "backgrounds list"),
        (lambda p: p["segments"][0]["scenes"][0].update(first_sentence="1"), "sentence numbers"),
        (lambda p: p.update(characters=[]), "characters needs"),
        (lambda p: p.update(art_direction=" "), "art_direction"),
        (lambda p: p["segments"][0].update(scenes=[]), "has no scenes"),
    ],
)
def test_a_plan_with_a_mistake_is_refused(change, said):
    with pytest.raises(story.StoryPlanError, match=said):
        story.build_manifest(SCRIPT, "English", _break(change), planner="claude")


def _claude(monkeypatch, answers: list[str]) -> list[list[dict]]:
    asked: list[list[dict]] = []

    def fake(**kwargs):
        asked.append(list(kwargs["messages"]))
        return answers.pop(0), 0.25

    monkeypatch.setattr(story, "call_claude_sync", fake)
    return asked


def _plan(**changes):
    args = {
        "script": SCRIPT,
        "language": "English",
        "pipeline": "animated-explainer",
        "claude_cli": "claude",
        "model": "m",
        "timeout_seconds": 1.0,
    }
    return story.plan_story(**{**args, **changes})


def test_claudes_mistakes_go_back_to_it_once(monkeypatch):
    good = json.dumps(story.offline_plan(SCRIPT))
    bad = json.dumps(_break(lambda p: p["segments"].pop(1)))
    asked = _claude(monkeypatch, [bad, f"```json\n{good}\n```"])
    manifest, cost = _plan()
    assert manifest["planner"] == "claude" and len(manifest["segments"]) == 4
    assert cost == 0.5
    assert "it must start at 7" in asked[1][-1]["content"]

    asked = _claude(monkeypatch, [bad, "not json", good])
    with pytest.raises(story.StoryPlanError, match="not valid JSON"):
        _plan()
    assert len(asked) == 2


def test_without_claude_a_real_worker_plans_nothing():
    with pytest.raises(story.WorkerAtelierError, match="Claude is off"):
        _plan(claude_cli="")


def test_a_page_of_the_wrong_length_is_refused():
    check = story.page_length_check(31.4)
    page = (
        '<div id="r" data-composition-id="root" data-start="0" data-duration="{}" data-width="1">'
    )
    assert check(page.format("31.4")) == []
    assert check(page.format("31.40")) == []
    assert check(page.format("30")) and check(page.format("31.4.0")) and check("<div>")
