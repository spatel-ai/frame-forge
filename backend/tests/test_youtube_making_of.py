"""The Making-of page of a long video (D-109): its parts, their pictures, the join moments and the
drawings made once for every part. Mock mode: no Claude, no voice."""

from __future__ import annotations

import json

import pytest
from sqlalchemy import text
from test_youtube_long_video import (  # also puts openmontage_worker on the path
    _WORLD_KIT,
    StandaloneWorker,
    _drain,
    _long_setup,
    _rows,
)

from app.core.errors import ApiError


def _error(fn, *args) -> ApiError:
    with pytest.raises(ApiError) as info:
        fn(*args)
    return info.value


def _set_plan(engine, job_id: str, **extra) -> None:
    with engine.begin() as conn:
        plan = conn.execute(
            text("SELECT plan_json FROM youtube_jobs WHERE id = :id"), {"id": job_id}
        ).scalar_one()
        conn.execute(
            text("UPDATE youtube_jobs SET plan_json = CAST(:p AS json) WHERE id = :id"),
            {"p": json.dumps({**(plan or {}), **extra}), "id": job_id},
        )


def test_the_join_saves_where_each_part_sits_in_the_video(database_url, tmp_path):
    """D-109: the join measures each part, so the page can play and picture it."""
    engine, service, job, _other, w_settings = _long_setup(database_url, tmp_path)
    _drain(StandaloneWorker(w_settings))
    times = service.store.get(job["id"])["plan_json"]["part_times"]
    assert len(times) == 4 and times[0]["start"] == 0
    for t in times:
        assert 7.5 < t["end"] - t["start"] < 8.5
    # each part starts after the one before and its 0.4 s pause
    assert abs(times[1]["start"] - (times[0]["end"] + 0.4)) < 0.05


def test_a_finished_long_video_lists_its_parts_moments_and_pictures(database_url, tmp_path):
    engine, service, job, _other, w_settings = _long_setup(database_url, tmp_path)
    _drain(StandaloneWorker(w_settings))
    _set_plan(engine, job["id"], character_sheet="CHARACTERS: x\nMOMENT 1: Bholu waves.\n")

    out = service.making_of("u1", job["id"])
    assert out.status == "completed" and out.part_count == 4 and out.video_url
    assert [p.index for p in out.parts] == [1, 2, 3, 4]
    assert {p.status for p in out.parts} == {"done"}
    first = out.parts[0]
    assert first.start_seconds == 0 and first.end_seconds and first.narration
    assert first.pictures is not None
    assert first.pictures.last == f"/api/v1/youtube/jobs/{job['id']}/parts/1/pictures/last"
    assert [(j.after_part, j.moment) for j in out.joins] == [
        (1, "Bholu waves."),
        (2, ""),
        (3, ""),
    ]
    assert service.to_out(service.store.get(job["id"])).part_count == 4

    path = service.part_picture("u1", job["id"], 2, "first")
    assert path.is_file() and path.read_bytes()[:2] == b"\xff\xd8"  # a JPEG
    assert service.part_picture("u1", job["id"], 2, "first") == path  # made once
    assert _error(service.part_picture, "u1", job["id"], 2, "side").code == "picture_not_found"
    assert _error(service.part_picture, "u1", job["id"], 9, "first").code == "part_not_found"


def test_only_the_owner_of_a_long_video_sees_how_it_was_made(database_url, tmp_path):
    engine, service, job, other, w_settings = _long_setup(database_url, tmp_path)
    _drain(StandaloneWorker(w_settings))
    assert _error(service.making_of, "u2", job["id"]).code == "job_not_found"
    assert _error(service.part_picture, "u2", job["id"], 1, "first").code == "job_not_found"
    # a short video was made in one piece: it has no Making-of page
    assert _error(service.making_of, "u2", other["id"]).code == "making_of_not_found"
    assert service.to_out(service.store.get(other["id"])).part_count is None


def test_a_long_video_has_its_page_from_the_start_while_it_is_planned(database_url, tmp_path):
    """D-109 (user, 2026-12-29: show it early): the page opens while the video waits and while
    it is planned, with the planning step and no parts yet; a short video never has one."""
    engine, service, job, other, _w = _long_setup(database_url, tmp_path)
    queued = service.store.get(job["id"])
    assert service.to_out(queued).has_making_of is True
    assert service.to_out(service.store.get(other["id"])).has_making_of is False
    out = service.making_of("u1", job["id"])
    assert out.part_count is None and out.parts == [] and out.drawings == []
    assert out.planning_step == "Waiting to start"
    with engine.begin() as conn:
        conn.execute(
            text(
                "UPDATE youtube_jobs SET status = 'rendering', progress = CAST(:p AS json) "
                "WHERE id = :id"
            ),
            {
                "id": job["id"],
                "p": json.dumps(
                    [
                        {"at": "2026-12-29T10:00:00+00:00", "text": "Writing the story"},
                        {
                            "at": "2026-12-29T10:05:00+00:00",
                            "text": "Drawing the characters and places",
                        },
                    ]
                ),
            },
        )
    out = service.making_of("u1", job["id"])
    assert out.status == "rendering" and out.planning_step == "Drawing the characters and places"
    # stopped before any part was made: nothing to show
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE youtube_jobs SET status = 'failed' WHERE id = :id"), {"id": job["id"]}
        )
    assert service.to_out(service.store.get(job["id"])).has_making_of is False
    assert _error(service.making_of, "u1", job["id"]).code == "making_of_not_found"


def test_parts_show_their_state_and_pictures_while_the_video_is_made(database_url, tmp_path):
    engine, service, job, _other, w_settings = _long_setup(database_url, tmp_path)
    worker = StandaloneWorker(w_settings)
    for _ in range(5):  # the short video, the plan, then part 1
        worker.run_once()
        if service.store.parts_done(job["id"]):
            break
    out = service.making_of("u1", job["id"])
    assert out.status == "rendering" and out.video_url is None
    states = [p.status for p in out.parts]
    assert states[0] == "done" and set(states[1:]) == {"waiting"}
    assert out.parts[0].pictures is not None and out.parts[1].pictures is None
    assert out.parts[0].start_seconds is None  # placed in the video only once it is joined
    path = service.part_picture("u1", job["id"], 1, "last")
    assert path.is_file() and path.read_bytes()[:2] == b"\xff\xd8"
    assert _error(service.part_picture, "u1", job["id"], 2, "first").code == ("picture_unavailable")


def test_the_drawings_are_listed_in_groups_and_served_as_safe_pictures(database_url, tmp_path):
    engine, service, job, _other, w_settings = _long_setup(database_url, tmp_path)
    _drain(StandaloneWorker(w_settings))
    _set_plan(engine, job["id"], kit_svg=_WORLD_KIT)

    drawings = service.making_of("u1", job["id"]).drawings
    groups = {d.id: d.group for d in drawings}
    assert groups == {
        "kit-world-station-back": "world",
        "kit-vehicle-green-train": "vehicles",
        "kit-sky-cloud": "characters",
        "kit-bholu-waving": "characters",
    }  # a world's front piece is shown inside its back piece, not on its own
    bholu = next(d for d in drawings if d.id == "kit-bholu-waving")
    assert bholu.description == "Bholu waving"
    world = next(d for d in drawings if d.id == "kit-world-station-back")
    assert world.description == "Gate · Platform"
    assert bholu.picture_url == f"/api/v1/youtube/jobs/{job['id']}/drawings/kit-bholu-waving"

    world = service.drawing("u1", job["id"], "kit-world-station-back")
    assert world.startswith("<svg") and 'viewBox="0 0 3840 1080"' in world
    assert world.index("#kit-world-station-back") < world.index("#kit-world-station-front")
    assert "<script" not in world
    assert _error(service.drawing, "u1", job["id"], "kit-nope").code == "drawing_not_found"
    assert _error(service.drawing, "u2", job["id"], "kit-bholu-waving").code == "job_not_found"


def test_drawing_captions_are_plain_words_for_customers():
    from app.youtube.making_of import caption

    station = (
        "World station, back. Views: gate at x 0, platform with benches at x 1920, footbridge "
        "at x 3840, clock tower at x 5760. Ground y 860 (feet stand here)."
    )
    assert caption("kit-world-station-back", station) == (
        "Gate · Platform with benches · Footbridge · Clock tower"
    )
    assert caption("kit-world-hall-back", "") == "Hall"
    assert caption("kit-bholu-standing", "Bholu standing (body 2/8 tall), facing right.") == (
        "Bholu standing, facing right."
    )
    assert caption("kit-crowd-1", "") == "Crowd 1"


def test_a_cinematic_video_has_no_drawings_to_show(database_url, tmp_path):
    engine, service, job, _other, w_settings = _long_setup(database_url, tmp_path)
    _drain(StandaloneWorker(w_settings))
    _set_plan(engine, job["id"], kit_svg="vec2 sdWorld(vec3 p){return vec2(0.0);}")
    assert service.making_of("u1", job["id"]).drawings == []


def test_the_page_never_shows_errors_or_retries(database_url, tmp_path):
    engine, service, job, _other, w_settings = _long_setup(database_url, tmp_path)
    _drain(StandaloneWorker(w_settings))
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE youtube_jobs SET error = 'secret failure' WHERE parent_id = :p"),
            {"p": job["id"]},
        )
    body = service.making_of("u1", job["id"]).model_dump_json()
    assert "secret failure" not in body and "render_attempts" not in body
    assert _rows(engine, "SELECT 1 FROM youtube_jobs WHERE parent_id = :p", p=job["id"])


def test_the_making_of_routes_serve_the_page_pictures_and_safe_drawings(
    database_url, tmp_path, sign_up, grant
):
    from fastapi.testclient import TestClient
    from openmontage_worker.config import WorkerSettings

    from app.core.config import Settings
    from app.main import create_app

    settings = Settings(database_url=database_url, data_dir=tmp_path, youtube_worker_mode="mock")
    with TestClient(create_app(settings, start_poller=False), base_url="https://testserver") as c:
        grant(c, sign_up(c), 1_000)
        r = c.post(
            "/api/v1/youtube/jobs",
            json={"prompt": "Explain black holes", "target_duration_seconds": 120},
        )
        assert r.status_code in (200, 201, 202), r.text
        job_id = r.json()["id"]
        _drain(
            StandaloneWorker(
                WorkerSettings(database_url=database_url, data_dir=tmp_path, worker_mode="mock")
            )
        )
        engine = c.app.state.service.store.engine  # type: ignore[attr-defined]
        _set_plan(engine, job_id, kit_svg=_WORLD_KIT)
        base = f"/api/v1/youtube/jobs/{job_id}"

        page = c.get(f"{base}/making-of")
        assert page.status_code == 200 and len(page.json()["parts"]) == 4
        assert c.get("/api/v1/youtube/jobs").json()["items"][0]["part_count"] == 4

        picture = c.get(f"{base}/parts/1/pictures/middle")
        assert picture.status_code == 200 and picture.headers["content-type"] == "image/jpeg"

        drawing = c.get(f"{base}/drawings/kit-bholu-waving")
        assert drawing.status_code == 200
        assert drawing.headers["content-type"].startswith("image/svg+xml")
        assert drawing.headers["content-security-policy"].startswith("default-src 'none'")
        assert drawing.headers["x-content-type-options"] == "nosniff"
        assert c.get(f"{base}/drawings/kit-nope").json()["code"] == "drawing_not_found"
