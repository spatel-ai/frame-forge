"""A supplied PNG character in Atelier videos (R&D): copying, page references, pose choice, and
no change at all when no PNGs are supplied. No Claude call, no network, no database."""

from __future__ import annotations

import asyncio
import re
import sys
import wave
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from app.scripts.generator import LlmCallResult
from app.youtube import atelier as backend_atelier
from app.youtube import character_images as ci
from app.youtube.planner import build_youtube_plan

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from openmontage_worker import atelier as worker_atelier  # noqa: E402

JOB = {
    "id": "yt-png-1",
    "prompt": "A girl says hello, walks to the park and rests",
    "language": "English",
    "pipeline": "animated-explainer",
}
SCENES: list[dict[str, Any]] = [
    {"duration_seconds": 2.0, "narration": "Hello!", "action": "The girl waves at us"},
    {"duration_seconds": 2.0, "narration": "Off we go.", "action": "She walks to the park"},
    {"duration_seconds": 2.0, "narration": "Time to rest.", "action": "She sits on the grass"},
    {"duration_seconds": 2.0, "narration": "What a day.", "action": "She looks at the sky"},
]
EXPECTED_POSES = ["waving", "walking", "sitting", "original"]


@pytest.fixture
def character_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "girl"
    folder.mkdir()
    for i, pose in enumerate(("original", "waving", "sitting", "walking")):
        Image.new("RGBA", (40 + i, 80), (200, 40 * i, 0, 255)).save(folder / f"girl-{pose}.png")
    return folder


@pytest.fixture
def voice(tmp_path: Path) -> Path:
    path = tmp_path / "voiceover.wav"
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(8000)
        wf.writeframes(b"\x00\x00" * 8000 * 8)
    return path


def _page(bodies: list[str]) -> str:
    sections = "".join(
        f'<section id="scene-{i}" class="clip">{body}</section>'
        for i, body in enumerate(bodies, start=1)
    )
    return (
        '<!DOCTYPE html><html><body><div data-composition-id="root">'
        f'{sections}<audio id="nar-0" src="assets/voiceover.wav"></audio>'
        '<script>window.__timelines={}; tl.to("#scene-1 .ff-girl", {y: -8});</script>'
        "</div></body></html>"
    )


def _girl(pose: str) -> str:
    return f'<div class="ff-char ff-girl"><img src="assets/girl-{pose}.png" alt=""></div>'


GOOD_PAGE = _page([_girl(pose) for pose in EXPECTED_POSES])


def _build(
    side: str, monkeypatch: pytest.MonkeyPatch, pages: list[str], voice: Path, work: Path, **extra
) -> tuple[Any, list[dict[str, Any]]]:
    """Run the backend or the worker implementation with scripted Claude answers."""
    calls: list[dict[str, Any]] = []
    common = dict(
        job=JOB, plan={"scenes": SCENES}, scenes=SCENES, audio_path=voice, audio_duration=8.0,
        work_dir=work, model="claude-opus-5-5", **extra,
    )  # fmt: skip
    if side == "backend":

        class Llm:
            async def complete(self, **kwargs: Any) -> LlmCallResult:
                calls.append(kwargs)
                return LlmCallResult(
                    raw_text=pages[len(calls) - 1], model="claude-opus-5-5",
                    input_tokens=1, output_tokens=1, cost_usd=0.0,
                )  # fmt: skip

        return asyncio.run(
            backend_atelier.generate_atelier_workspace(llm_client=Llm(), **common)
        ), calls

    def fake_claude(**kwargs: Any) -> tuple[str, float]:
        calls.append(kwargs)
        return pages[len(calls) - 1], 0.0

    monkeypatch.setattr(worker_atelier, "call_claude_sync", fake_claude)
    return worker_atelier.build_atelier_workspace_sync(claude_cli="claude", **common), calls


both_sides = pytest.mark.parametrize("side", ["backend", "worker"])


@both_sides
def test_pngs_are_copied_and_every_page_reference_resolves(
    side, monkeypatch, character_dir, voice, tmp_path
) -> None:
    originals = {p.name: p.read_bytes() for p in character_dir.iterdir()}
    result, calls = _build(
        side, monkeypatch, [GOOD_PAGE], voice, tmp_path / "work", character_images_dir=character_dir
    )
    assert len(calls) == 1
    html = (result.workspace_dir / "index.html").read_text(encoding="utf-8")
    # HyperFrames resolves src relative to index.html, so each one must be a file next to it.
    sources = re.findall(r'src="([^"]+)"', html)
    assert len(sources) == 5  # one character image per scene, and the narration
    for src in sources:
        assert not Path(src).is_absolute() and ".." not in src
        assert (result.workspace_dir / src).is_file(), src
    for name, data in originals.items():
        assert (result.workspace_dir / "assets" / name).read_bytes() == data
        assert (character_dir / name).read_bytes() == data  # the originals are untouched
    images = [a for a in result.assets if a["type"] == "image"]
    assert [a["id"] for a in images] == [
        "character_girl-original", "character_girl-sitting",
        "character_girl-walking", "character_girl-waving",
    ]  # fmt: skip
    assert all(Path(a["path"]).is_file() for a in images)
    assert result.assets[0] == {"id": "narration_audio", "type": "audio", "path": str(voice)}


@both_sides
def test_claude_is_told_the_character_and_the_pose_of_each_scene(
    side, monkeypatch, character_dir, voice, tmp_path
) -> None:
    _, calls = _build(
        side, monkeypatch, [GOOD_PAGE], voice, tmp_path / "work", character_images_dir=character_dir
    )
    message = calls[0]["messages"][0]["content"]
    for scene, pose in enumerate(EXPECTED_POSES, start=1):
        assert f"- Scene {scene}: assets/girl-{pose}.png" in message
    assert str(character_dir) not in message  # server paths stay out of the prompt


@both_sides
def test_page_without_the_supplied_pose_goes_back_to_claude(
    side, monkeypatch, character_dir, voice, tmp_path
) -> None:
    wrong = _page([_girl("waving"), '<svg><g class="ff-char ff-pip"></g></svg>',
                   _girl("dancing"), _girl("original")])  # fmt: skip
    result, calls = _build(
        side, monkeypatch, [wrong, GOOD_PAGE], voice, tmp_path / "work",
        character_images_dir=character_dir,
    )  # fmt: skip
    assert len(calls) == 2
    repair = calls[1]["messages"][-1]["content"]
    assert "Scene 2: the supplied character image assets/girl-walking.png is missing" in repair
    assert "assets/girl-dancing.png is not a supplied file" in repair
    assert result.index_html == GOOD_PAGE


@both_sides
def test_without_pngs_nothing_changes(side, monkeypatch, voice, tmp_path) -> None:
    page = _page(['<svg><g class="ff-char ff-pip"></g></svg>'] * 4)
    plain, plain_calls = _build(side, monkeypatch, [page], voice, tmp_path / "a")
    none, none_calls = _build(
        side, monkeypatch, [page], voice, tmp_path / "b", character_images_dir=None
    )
    assert plain_calls[0]["messages"] == none_calls[0]["messages"]
    assert "SUPPLIED CHARACTER" not in plain_calls[0]["messages"][0]["content"]
    for result in (plain, none):
        assert result.assets == [{"id": "narration_audio", "type": "audio", "path": str(voice)}]
        assert [p.name for p in (result.workspace_dir / "assets").iterdir()] == ["voiceover.wav"]


def test_both_sides_send_claude_the_same_request(
    monkeypatch, character_dir, voice, tmp_path
) -> None:
    sent = [
        _build(side, monkeypatch, [GOOD_PAGE], voice, tmp_path / side,
               character_images_dir=character_dir)[1][0]["messages"]
        for side in ("backend", "worker")
    ]  # fmt: skip
    assert sent[0] == sent[1]


@pytest.mark.parametrize(
    ("action", "pose"),
    [
        ("waves hello", "waving"),
        ("A happy greeting: she is waving", "waving"),
        ("sits down", "sitting"),
        ("strolls through town", "walking"),
        ("walks in, then waves", "walking"),  # the first action wins
        ("catches a radio wavelength", "original"),  # not a wave
        ("", "original"),
    ],
)
def test_pose_choice_follows_the_action(character_dir, action, pose) -> None:
    images = ci.load_character_images(character_dir)
    assert ci.image_for_scene({"action": action, "narration": "n/a"}, images).pose == pose


def test_unusable_folder_is_a_clear_error_not_a_silent_fallback(tmp_path, character_dir) -> None:
    assert ci.load_character_images(None) == []
    with pytest.raises(ci.CharacterImageError, match="does not exist"):
        ci.load_character_images(tmp_path / "missing")
    (tmp_path / "empty").mkdir()
    with pytest.raises(ci.CharacterImageError, match="no PNG"):
        ci.load_character_images(tmp_path / "empty")
    # A JPEG renamed to .png has no transparency and would show its background box.
    Image.new("RGB", (4, 4)).save(character_dir / "girl-jumping.png", format="JPEG")
    with pytest.raises(ci.CharacterImageError, match="girl-jumping.png is not a PNG"):
        ci.load_character_images(character_dir)


def test_one_folder_holds_one_character_with_safe_names(character_dir) -> None:
    source = character_dir / "girl-waving.png"
    other = character_dir / "boy-waving.png"
    other.write_bytes(source.read_bytes())
    with pytest.raises(ci.CharacterImageError, match="one character"):
        ci.load_character_images(character_dir)
    other.unlink()
    (character_dir / "girl waving'2.png").write_bytes(source.read_bytes())
    with pytest.raises(ci.CharacterImageError, match="<character>-<pose>.png"):
        ci.load_character_images(character_dir)


def test_planners_only_mention_the_character_when_supplied(monkeypatch, character_dir) -> None:
    answer = '{"title": "t", "narration": "n", "scenes": [{"duration_seconds": 5}]}'
    sent: list[str] = []

    class Llm:
        async def complete(self, **kwargs: Any) -> LlmCallResult:
            sent.append(kwargs["messages"][0]["content"])
            return LlmCallResult(
                raw_text=answer, model="claude-opus-5-5", input_tokens=1, output_tokens=1
            )

    def fake_claude(**kwargs: Any) -> tuple[str, float]:
        sent.append(kwargs["user_message"])
        return answer, 0.0

    monkeypatch.setattr(worker_atelier, "call_claude_sync", fake_claude)
    args: dict[str, Any] = dict(
        prompt="A walk", language="English", pipeline="animated-explainer", tier="standard",
        target_duration_seconds=10,
    )  # fmt: skip
    for folder in (None, character_dir):
        asyncio.run(build_youtube_plan(llm_client=Llm(), character_images_dir=folder, **args))
        worker_atelier.plan_scenes_sync(
            claude_cli="claude", model="m", character_images_dir=folder, **args
        )
    assert "SUPPLIED CHARACTER" not in sent[0] + sent[1]
    assert sent[2] == sent[3]
    assert "original, sitting, walking, waving" in sent[2]


def test_settings_read_the_folder_and_default_to_off(monkeypatch, tmp_path) -> None:
    from openmontage_worker.config import WorkerSettings

    from app.core.config import Settings

    monkeypatch.delenv("YT_CHARACTER_IMAGES_DIR", raising=False)
    assert Settings().youtube_character_images_dir is None
    assert WorkerSettings().character_images_dir is None
    monkeypatch.setenv("YT_CHARACTER_IMAGES_DIR", str(tmp_path))
    assert Settings().youtube_character_images_dir == tmp_path.resolve()
    assert WorkerSettings().character_images_dir == tmp_path.resolve()


def test_worker_runner_passes_the_folder_to_planner_and_page(
    monkeypatch, character_dir, voice, tmp_path
) -> None:
    from openmontage_worker import runner
    from openmontage_worker.config import WorkerSettings

    seen: list[Any] = []

    def plan(**kwargs: Any) -> tuple[dict[str, Any], float]:
        seen.append(kwargs["character_images_dir"])
        return {"scenes": SCENES, "narration": "n"}, 0.0

    def page(**kwargs: Any) -> Any:
        seen.append(kwargs["character_images_dir"])
        (kwargs["work_dir"] / "hyperframes").mkdir(parents=True)  # the runner keeps it (D-106)
        return SimpleNamespace(cuts=[], assets=[], index_html="", llm_cost_usd=0.0)

    monkeypatch.setattr(runner, "plan_scenes_sync", plan)
    monkeypatch.setattr(runner, "build_atelier_workspace_sync", page)
    monkeypatch.setattr(runner, "prepare_voiceover_sync", lambda **_: (voice, 0.0))
    monkeypatch.setattr(runner, "_invoke_openmontage_compose", lambda **_: 0.0)
    runner.render_youtube_job(
        {**JOB, "target_duration_seconds": 8},
        tmp_path / "job",
        WorkerSettings(worker_mode="openmontage", character_images_dir=character_dir),
    )
    assert seen == [character_dir, character_dir]


def test_worker_copy_is_identical() -> None:
    worker = ROOT_DIR / "openmontage_worker" / "character_images.py"
    assert Path(ci.__file__).read_bytes() == worker.read_bytes()
