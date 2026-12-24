"""Predefined characters (R&D): the gallery, its reference sheets, and a video made with one.

No network, no Claude, no paid service: videos are made in mock mode."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.core.config import Settings
from app.main import create_app
from app.wallet import ledger
from app.youtube.character_gallery import gallery, store_gallery_character
from app.youtube.character_images import (
    atelier_character_brief,
    character_image_problems,
    image_for_scene,
    load_character_images,
    planner_character_brief,
)

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from openmontage_worker import runner  # noqa: E402
from openmontage_worker.config import WorkerSettings  # noqa: E402

STORY = "A friend walks through a park, finds a flower and waves at the camera."
IDS = ["mia", "oliver"]
BODY = ["Front view", "Left view", "Right view", "Back view", "Three-quarter view",
        "Walking", "Waving", "Sitting", "Pointing", "Cheering"]  # fmt: skip
FACES = [f"{f} close-up" for f in ("Happy", "Surprised", "Sad", "Curious", "Laughing")]


def _stored(tmp_path: Path, character_id: str) -> tuple[list[Any], dict[str, Any]]:
    record = store_gallery_character(tmp_path, gallery()[character_id])
    return load_character_images(tmp_path / "character"), record


# ---- The gallery's own files ------------------------------------------------------------------


def test_the_gallery_has_unique_characters_with_separate_assets() -> None:
    assert list(gallery()) == IDS
    for character in gallery().values():
        assert character.name and character.description and character.appearance
        assert character.thumbnail != character.sheet
        with Image.open(character.thumbnail) as thumbnail:
            assert thumbnail.format == "WEBP" and thumbnail.width == thumbnail.height
        with Image.open(character.sheet) as sheet:
            assert sheet.format == "WEBP" and sheet.mode == "RGBA"
            for picture in character.pictures:
                x, y, width, height = picture.box
                assert 0 <= x and 0 <= y
                assert x + width <= sheet.width and y + height <= sheet.height


@pytest.mark.parametrize("character_id", IDS)
def test_every_sheet_has_the_views_poses_and_expressions(character_id: str) -> None:
    assert [p.label for p in gallery()[character_id].pictures] == BODY + FACES


# ---- From the sheet to the job ------------------------------------------------------------------


@pytest.mark.parametrize("character_id", IDS)
def test_the_sheet_is_cut_into_the_jobs_pictures(tmp_path: Path, character_id: str) -> None:
    images, record = _stored(tmp_path, character_id)
    assert (record["id"], len(images)) == (character_id, 15)
    assert [r["pose"] for r in record["references"] if r["main"]] == ["original"]
    assert {i.pose for i in images} >= {
        "original", "left", "right", "back", "three-quarter", "walking", "happy-closeup",
    }  # fmt: skip
    for image in images:
        with Image.open(image.path) as picture:
            alpha = picture.getchannel("A")
            # See-through around the character, and no empty margin left under the feet.
            assert alpha.getextrema() == (0, 255)
            assert alpha.crop((0, picture.height - 1, picture.width, picture.height)).getbbox()
    heights = {i.pose: i.height for i in images}
    standing = [heights[p] for p in ("original", "left", "right", "back", "three-quarter")]
    assert max(standing) - min(standing) < 0.03 * max(standing)  # one scale for the whole body
    assert heights["sitting"] < min(standing)


def test_both_prompts_say_who_was_chosen_and_what_must_not_change(tmp_path: Path) -> None:
    images, _ = _stored(tmp_path, "oliver")
    scenes = [{"pose": "walking"}, {"action": "He looks surprised"}]
    for brief in (planner_character_brief(images), atelier_character_brief(images, scenes)):
        assert 'THE CUSTOMER CHOSE THE CHARACTER "Oliver"' in brief
        assert "must be the main character of this video and appear in every scene" in brief
        assert gallery()["oliver"].appearance in brief
        assert "-closeup" in brief
    page = atelier_character_brief(images, scenes)
    assert "(walking, " in page and "px): mid-step, walking to screen right" in page
    assert "same scale" in page and "Scene 1: assets/character-walking.png" in page


def test_a_close_up_or_view_is_used_only_when_no_action_fits(tmp_path: Path) -> None:
    images, _ = _stored(tmp_path, "mia")
    poses = [
        image_for_scene({"action": action}, images).pose
        for action in ("Happy, she is waving", "She looks up, surprised", "She hums three songs")
    ]
    assert poses == ["waving", "surprised-closeup", "three-quarter"]


def test_uploaded_pictures_and_other_videos_get_no_new_instructions(tmp_path: Path) -> None:
    images, _ = _stored(tmp_path, "mia")
    (tmp_path / "character" / "character.json").unlink()  # as for uploaded pictures
    scenes = [{"pose": "walking"}]
    for brief in (planner_character_brief(images), atelier_character_brief(images, scenes)):
        assert "CUSTOMER CHOSE" not in brief and "same scale" not in brief
        assert "head-and-shoulders" not in brief
    # Standard videos have no pictures at all.
    assert planner_character_brief([]) == atelier_character_brief([], scenes) == ""


def test_a_page_without_the_chosen_character_is_rejected(tmp_path: Path) -> None:
    images, _ = _stored(tmp_path, "mia")
    page = '<section id="scene-1"><svg></svg></section>'
    assert "assets/character-walking.png is missing" in " ".join(
        character_image_problems(page, images, [{"pose": "walking"}])
    )


# ---- The API, end to end in mock mode -----------------------------------------------------------


@pytest.fixture
def app_client(database_url: str, tmp_path: Path, sign_up, grant):
    settings = Settings(database_url=database_url, data_dir=tmp_path, youtube_worker_mode="mock")
    with TestClient(
        create_app(settings, start_poller=False), base_url="https://testserver"
    ) as client:
        user_id = sign_up(client)
        grant(client, user_id, 200)
        client.user_id = user_id  # type: ignore[attr-defined]
        yield client


URL = "/api/v1/youtube/characters"


def _reserved(client: TestClient) -> int:
    engine = client.app.state.youtube.store.engine  # type: ignore[attr-defined]
    return ledger.get_wallet(engine, client.user_id).reserved_credits  # type: ignore[attr-defined]


def test_the_gallery_lists_characters_with_their_pictures(app_client) -> None:
    items = app_client.get(URL).json()["items"]
    assert [c["id"] for c in items] == IDS
    for item in items:
        assert item["pictures"] == BODY + FACES
        for link in (item["thumbnail_url"], item["sheet_url"]):
            answer = app_client.get(link)
            assert (answer.status_code, answer.headers["content-type"]) == (200, "image/webp")


@pytest.mark.parametrize("character_id", IDS)
def test_a_video_is_made_with_the_chosen_character(
    app_client, tmp_path: Path, character_id: str
) -> None:
    body = {"prompt": STORY, "target_duration_seconds": 15}
    url, key = f"{URL}/{character_id}/jobs", {"Idempotency-Key": "k1"}
    made = app_client.post(url, json=body, headers=key)
    assert made.status_code == 202, made.text
    job = made.json()
    assert job["character_name"] == gallery()[character_id].name
    assert _reserved(app_client) == 25
    assert app_client.post(url, json=body, headers=key).json()["id"] == job["id"]
    assert len(list((tmp_path / "youtube").iterdir())) == 1
    saved = tmp_path / "youtube" / job["id"] / "character" / "character.json"
    assert json.loads(saved.read_text(encoding="utf-8"))["id"] == character_id

    asyncio.run(app_client.app.state.youtube.process_one_queued())
    listed = app_client.get("/api/v1/youtube/character-jobs").json()["items"]
    assert [(j["id"], j["status"], j["character_name"]) for j in listed] == [
        (job["id"], "completed", gallery()[character_id].name)
    ]
    assert app_client.get("/api/v1/youtube/jobs").json()["items"] == []


@pytest.mark.parametrize(
    ("character_id", "body", "status"),
    [
        ("nobody", {"prompt": STORY}, 404),
        ("..%2Fmia", {"prompt": STORY}, 404),
        ("mia", {"prompt": "short"}, 422),
        ("mia", {"prompt": STORY, "target_duration_seconds": 20}, 422),
        ("mia", {"prompt": STORY, "mode": "cinematic"}, 422),
    ],
)
def test_a_bad_request_charges_nothing(
    app_client, tmp_path: Path, character_id: str, body: dict[str, Any], status: int
) -> None:
    assert app_client.post(f"{URL}/{character_id}/jobs", json=body).status_code == status
    assert _reserved(app_client) == 0
    assert not any((tmp_path / "youtube").glob("*"))


def test_unknown_characters_have_no_pictures(app_client) -> None:
    for link in ("nobody/sheet", "nobody/thumbnail", "%2e%2e/sheet"):
        assert app_client.get(f"{URL}/{link}").status_code == 404


# ---- The separate worker ------------------------------------------------------------------------


def test_the_worker_reads_the_chosen_character(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = tmp_path / "youtube" / "job-1"
    record = store_gallery_character(work, gallery()["mia"])
    asked: list[str] = []

    class Stop(Exception):
        pass

    def claude(**kwargs: Any) -> Any:
        asked.append(kwargs["user_message"])
        raise Stop

    monkeypatch.setattr("openmontage_worker.atelier.call_claude_sync", claude)
    monkeypatch.setenv("AVATAR_CLAUDE_MODE", "cli")
    monkeypatch.setenv("CLAUDE_CLI_PATH", sys.executable)
    job = {
        "id": "job-1", "prompt": STORY, "language": "English", "pipeline": "animated-explainer",
        "tier": "standard", "mode": "standard", "target_duration_seconds": 15,
    }  # fmt: skip
    settings = WorkerSettings(data_dir=tmp_path, worker_mode="openmontage")
    for plan_json in ({"character": record}, None):
        with pytest.raises(Stop):
            runner.render_youtube_job({**job, "plan_json": plan_json}, work, settings)
    assert 'THE CUSTOMER CHOSE THE CHARACTER "Mia"' in asked[0]
    assert "CHARACTER" not in asked[1].replace("STORY CHARACTERS", "")  # an ordinary video
