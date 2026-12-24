"""Character Studio (R&D): one character given as pictures, used in every scene.

No network, no Claude, no paid service: DNS and the web are scripted, and videos are made in mock
mode."""

from __future__ import annotations

import asyncio
import socket
import subprocess
import sys
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app.core.config import Settings
from app.core.errors import ApiError
from app.main import create_app
from app.wallet import ledger
from app.youtube import character_refs as refs
from app.youtube.character_images import (
    atelier_character_brief,
    image_for_scene,
    job_character_dir,
    load_character_images,
    planner_character_brief,
)

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from openmontage_worker import runner  # noqa: E402
from openmontage_worker import worker as worker_mod  # noqa: E402
from openmontage_worker.config import WorkerSettings  # noqa: E402
from openmontage_worker.worker import _clean_work_dir  # noqa: E402

PUBLIC = "93.184.216.34"
RED = (220, 20, 60)
STORY = "The girl walks through a park, waves at the camera and sits under a tree."


def _picture(kind: str = "PNG", color: tuple[int, ...] = RED, cutout: bool = True) -> bytes:
    """A 300x400 figure in the middle of a see-through (or white) 600x600 picture."""
    image = Image.new("RGBA", (600, 600), (255, 255, 255, 0 if cutout else 255))
    ImageDraw.Draw(image).rectangle((150, 100, 449, 499), fill=(*color, 255))
    out = BytesIO()
    (image if kind != "JPEG" else image.convert("RGB")).save(out, kind)
    return out.getvalue()


def _file(name: str = "girl.png", data: bytes | None = None) -> refs.PictureFile:
    return refs.PictureFile(name, BytesIO(_picture() if data is None else data))


class Web:
    """A scripted internet: host name -> addresses, and link -> answer."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.dns: dict[str, list[str]] = {}
        self.pages: dict[str, httpx.Response] = {}
        self.requests: list[httpx.Request] = []

        def getaddrinfo(host: str, port: int, **_: Any) -> list[Any]:
            try:
                socket.inet_pton(socket.AF_INET6 if ":" in host else socket.AF_INET, host)
                found = [host]
            except OSError:
                found = self.dns.get(host, [PUBLIC] if host.endswith(".example") else [])
            if not found:
                raise socket.gaierror("unknown host")
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in found]

        monkeypatch.setattr(refs, "socket", _FakeSocket(getaddrinfo))

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        link = f"{request.url.scheme}://{request.headers['host']}{request.url.raw_path.decode()}"
        page = self.pages.get(link, httpx.Response(404))
        return httpx.Response(page.status_code, headers=page.headers, stream=page.stream)

    def put(self, link: str, data: bytes | None = None, kind: str = "image/png") -> str:
        body = data if data is not None else _picture()
        self.pages[link] = httpx.Response(200, content=body, headers={"content-type": kind})
        return link

    def fetcher(self, **kwargs: Any) -> refs.ReferenceFetcher:
        return refs.ReferenceFetcher(transport=httpx.MockTransport(self.answer), **kwargs)


class _FakeSocket:
    SOCK_STREAM = socket.SOCK_STREAM

    def __init__(self, getaddrinfo: Any) -> None:
        self.getaddrinfo = getaddrinfo


@pytest.fixture
def web(monkeypatch: pytest.MonkeyPatch) -> Web:
    return Web(monkeypatch)


# ---- Links that must not be fetched --------------------------------------------------------------


@pytest.mark.parametrize(
    "link",
    [
        "file:///etc/passwd",
        "C:\\Users\\someone\\girl.png",
        "/data/youtube/job/final.mp4",
        "ftp://pictures.example/a.png",
        "data:image/png;base64,AAAA",
        "https://user:pw@pictures.example/a.png",
        "https://pictures.example:8443/a.png",
        "http://127.0.0.1/a.png",
        "http://localhost/a.png",
        "http://10.1.2.3/a.png",
        "http://192.168.1.1/a.png",
        "http://169.254.169.254/latest/meta-data/",
        "http://100.64.0.1/a.png",
        "http://0.0.0.0/a.png",
        "http://[::1]/a.png",
        "http://[::ffff:127.0.0.1]/a.png",
        "http://[64:ff9b::7f00:1]/a.png",
        "http://[fd00::1]/a.png",
        "http://inside.example/a.png",
        "http://mixed.example/a.png",
        "https://unknown.invalid/a.png",
        "",
        "girl.png",
    ],
)
def test_unsafe_or_wrong_links_are_refused_without_a_request(web: Web, link: str) -> None:
    web.dns |= {
        "localhost": ["127.0.0.1"],
        "inside.example": ["10.0.0.5"],
        "mixed.example": [PUBLIC, "127.0.0.1"],
    }
    with pytest.raises(refs.ReferenceProblem):
        web.fetcher().fetch(link)
    assert web.requests == []


def test_a_redirect_to_a_private_address_is_refused(web: Web) -> None:
    web.pages["https://pictures.example/a.png"] = httpx.Response(
        302, headers={"location": "http://169.254.169.254/latest/meta-data/"}
    )
    with pytest.raises(refs.ReferenceProblem, match="public website"):
        web.fetcher().fetch("https://pictures.example/a.png")
    assert len(web.requests) == 1


def test_redirects_are_followed_a_few_times_only(web: Web) -> None:
    web.pages["https://pictures.example/a"] = httpx.Response(302, headers={"location": "/b"})
    web.put("https://pictures.example/b", b"data")
    assert web.fetcher().fetch("https://pictures.example/a") == b"data"
    web.pages["https://pictures.example/b"] = httpx.Response(302, headers={"location": "/a"})
    with pytest.raises(refs.ReferenceProblem, match="too many times"):
        web.fetcher().fetch("https://pictures.example/a")


def test_the_request_goes_to_the_checked_address_under_the_real_name(web: Web) -> None:
    """DNS cannot answer one address for the check and another for the download."""
    web.dns["pictures.example"] = ["2606:2800:220:1::1", PUBLIC]
    web.fetcher().fetch(web.put("https://pictures.example/a.png"))
    sent = web.requests[0]
    assert sent.url.host == "2606:2800:220:1::1"
    assert sent.headers["host"] == "pictures.example"
    assert sent.extensions["sni_hostname"] == "pictures.example"


def test_the_next_address_is_tried_when_one_cannot_be_reached(web: Web) -> None:
    """Some networks have IPv6 only, some IPv4 only."""
    web.dns["pictures.example"] = ["64:ff9b::5db8:d822", PUBLIC]
    link, tried = web.put("https://pictures.example/a.png", b"data"), []

    def answer(request: httpx.Request) -> httpx.Response:
        tried.append(request.url.host)
        if len(tried) == 1:
            raise httpx.ConnectTimeout("no route")
        return web.answer(request)

    fetcher = refs.ReferenceFetcher(transport=httpx.MockTransport(answer))
    assert fetcher.fetch(link) == b"data"
    assert tried == ["64:ff9b::5db8:d822", PUBLIC]


def test_only_a_named_host_and_port_can_be_allowed_for_a_local_demo(web: Web) -> None:
    fetcher = web.fetcher(allow_hosts=["127.0.0.1:8899"])
    assert fetcher.fetch(web.put("http://127.0.0.1:8899/a.png", b"data")) == b"data"
    with pytest.raises(refs.ReferenceProblem):
        fetcher.fetch("http://127.0.0.1:5432/a.png")


@pytest.mark.parametrize(
    ("answer", "message"),
    [
        (httpx.Response(404), "error 404"),
        (httpx.Response(302), "error 302"),
        (httpx.Response(200, text="<html>", headers={"content-type": "text/html"}), "PNG, JPEG"),
        (
            httpx.Response(
                200, headers={"content-type": "image/png", "content-length": "99999999"}
            ),
            "larger than 10 MB",
        ),
        (
            httpx.Response(
                200,
                stream=httpx.ByteStream(b"x" * (refs.MAX_IMAGE_BYTES + 1)),
                headers={"content-type": "image/png"},
            ),
            "larger than 10 MB",
        ),
    ],
)
def test_answers_that_are_not_a_picture_are_refused(
    web: Web, answer: httpx.Response, message: str
) -> None:
    web.pages["https://pictures.example/a.png"] = answer
    with pytest.raises(refs.ReferenceProblem, match=message):
        web.fetcher().fetch("https://pictures.example/a.png")


# ---- Checking and storing ------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["PNG", "JPEG", "WEBP"])
def test_pictures_are_re_encoded_as_png(kind: str) -> None:
    clean = refs.clean_reference(_picture(kind))
    with Image.open(BytesIO(clean.png)) as image:
        assert image.format == "PNG"
        # A see-through margin is cut to the figure, so its feet are on the bottom edge.
        assert image.size == ((600, 600) if kind == "JPEG" else (300, 400))
    assert clean.transparent is (kind != "JPEG")


def test_metadata_is_not_kept() -> None:
    image = Image.new("RGB", (300, 300), RED)
    exif = image.getexif()
    exif[0x010E] = "home address"
    out = BytesIO()
    image.save(out, "JPEG", exif=exif)
    assert b"home address" in out.getvalue()
    assert b"home address" not in refs.clean_reference(out.getvalue()).png


@pytest.mark.parametrize("raw", [b"", b"<svg></svg>", b"not a picture", _picture()[:200]])
def test_a_file_that_is_not_a_picture_is_refused(raw: bytes) -> None:
    with pytest.raises(refs.ReferenceProblem, match="not a readable"):
        refs.clean_reference(raw)


def test_wrong_format_size_and_empty_pictures_are_refused() -> None:
    def save(image: Image.Image, kind: str) -> bytes:
        out = BytesIO()
        image.save(out, kind)
        return out.getvalue()

    for raw, message in (
        (save(Image.new("RGB", (300, 300)), "GIF"), "PNG, JPEG or WebP"),
        (save(Image.new("RGB", (100, 300)), "PNG"), "100 x 300"),
        (save(Image.new("1", (7000, 300)), "PNG"), "7000 x 300"),
        (save(Image.new("RGBA", (300, 300), (0, 0, 0, 0)), "PNG"), "empty"),
    ):
        with pytest.raises(refs.ReferenceProblem, match=message):
            refs.clean_reference(raw)


@pytest.mark.parametrize("name", ["a.png", "a.JPG", "a.jpeg", "a.b.WebP", "../../x/a.png"])
def test_allowed_extensions_are_read(name: str) -> None:
    assert refs.read_upload(_file(name, b"data")) == b"data"


@pytest.mark.parametrize("name", ["a.gif", "a.svg", "a.png.exe", "png", ".png", "", "a.pdf"])
def test_other_extensions_are_refused(name: str) -> None:
    with pytest.raises(refs.ReferenceProblem, match="Use a PNG, JPG, JPEG or WebP"):
        refs.read_upload(_file(name))


def test_empty_and_oversized_files_are_refused() -> None:
    assert len(refs.read_upload(_file(data=b"x" * refs.MAX_IMAGE_BYTES))) == refs.MAX_IMAGE_BYTES
    big = _file(data=b"x" * (refs.MAX_IMAGE_BYTES + 500))
    with pytest.raises(refs.ReferenceProblem, match="larger than 10 MB"):
        refs.read_upload(big)
    assert big.file.tell() == refs.MAX_IMAGE_BYTES + 1  # the rest was never read
    with pytest.raises(refs.ReferenceProblem, match="empty"):
        refs.read_upload(_file(data=b""))


def test_labels_become_safe_unique_pose_names() -> None:
    taken = {"original"}
    names = []
    for label in (
        "Expressions",
        "Happy expression",
        "Full body",
        "Walking pose",
        "Front view",
        "Walking",
        "walking",
        "../../etc/passwd",
        "नमस्ते",
        "Original",
    ):
        names.append(refs.pose_name(label, taken))
        taken.add(names[-1])
    assert names == [
        "expressions",
        "happy",
        "full-body",
        "walking",
        "front",
        "walking-2",
        "walking-3",
        "etc-passwd",
        "extra",
        "original-2",
    ]


def test_all_pictures_are_saved_and_file_names_are_not_kept(tmp_path: Path) -> None:
    walk = _file("../../secret walk.jpg", _picture("JPEG"))
    record = refs.store_references(tmp_path, _file("my-secret.png"), [(walk, "Walking pose")])
    images = load_character_images(tmp_path / "character")
    assert [i.path.name for i in images] == ["character-original.png", "character-walking.png"]
    assert [(r["label"], r["main"], r["transparent"]) for r in record["references"]] == [
        ("Main character", True, True),
        ("Walking pose", False, False),
    ]
    assert "secret" not in str(record)
    assert sorted(p.name for p in tmp_path.rglob("*")) == [
        "character", "character-original.png", "character-walking.png",
    ]  # fmt: skip


def test_every_bad_picture_is_named_and_nothing_is_saved(tmp_path: Path) -> None:
    with pytest.raises(ApiError) as caught:
        refs.store_references(
            tmp_path,
            _file(),
            [(_file("a.gif"), "Left"), (_file(), "Right"), (_file(data=b"text"), "Back")],
        )
    assert caught.value.status_code == 422
    assert set(caught.value.fields or {}) == {"reference_images.0", "reference_images.2"}
    assert not (tmp_path / "character").exists()


# ---- What Claude is told ------------------------------------------------------------------------


@pytest.fixture
def images(tmp_path: Path) -> list[Any]:
    others = [(_file(), label) for label in ("Right", "Walking", "Sitting", "Waving")]
    refs.store_references(tmp_path, _file(), others)
    return load_character_images(tmp_path / "character")


def test_the_brief_separates_the_main_character_from_the_references(images) -> None:
    brief = atelier_character_brief(images, [{"action": "She walks", "pose": "walking"}])
    main, extra = brief.split("ADDITIONAL REFERENCES")
    assert "MAIN CHARACTER" in main and "assets/character-original.png" in main
    assert "assets/character-walking.png" in extra
    assert "- Scene 1: assets/character-walking.png" in brief
    assert "You cannot see these pictures" in brief
    assert "http" not in brief
    assert '"pose"' in planner_character_brief(images)


def test_the_planned_pose_wins_and_a_direction_is_only_a_fallback(images) -> None:
    def pose(**scene: str) -> str:
        found = image_for_scene(scene, images)
        assert found is not None
        return found.pose

    assert pose(pose="sitting", action="She waves") == "sitting"
    assert pose(pose="flying", action="She waves") == "waving"
    assert pose(action="She raises her right hand and waves") == "waving"
    assert pose(action="She turns to the right") == "right"
    assert pose(action="She looks at the sky") == "original"


def test_only_a_character_job_uses_its_own_folder(tmp_path: Path) -> None:
    default = tmp_path / "default"
    assert job_character_dir({"plan_json": None}, tmp_path, default) == default
    assert job_character_dir({"plan_json": {"scenes": []}}, tmp_path, None) is None
    own = job_character_dir({"plan_json": {"character": {}, "scenes": []}}, tmp_path, default)
    assert own is None or own == default  # an empty record is not a character job
    assert (
        job_character_dir({"plan_json": {"character": {"references": []}}}, tmp_path, default)
        == tmp_path / "character"
    )


# ---- The API, end to end in mock mode ---------------------------------------------------------


@pytest.fixture
def app_client(database_url: str, tmp_path: Path, sign_up, grant):
    settings = Settings(database_url=database_url, data_dir=tmp_path, youtube_worker_mode="mock")
    with TestClient(
        create_app(replace(settings), start_poller=False), base_url="https://testserver"
    ) as client:
        user_id = sign_up(client)
        grant(client, user_id, 200)
        client.user_id = user_id  # type: ignore[attr-defined]
        yield client


PNG = "image/png"


def _form(**changes: Any) -> dict[str, Any]:
    """The multipart form the page sends, as arguments for `client.post`."""
    pictures = changes.pop("reference_images", None)
    files: list[Any] = [("main_image", changes.pop("main_image", ("girl.png", _picture(), PNG)))]
    if pictures is None:
        pictures = [("w.png", _picture(), PNG), ("s.jpg", _picture("JPEG"), "image/jpeg")]
    files += [("reference_images", p) for p in pictures]
    data = {
        "reference_labels": ["Walking pose", "Sitting pose"],
        "prompt": STORY,
        "target_duration_seconds": "15",
        "rights_confirmed": "true",
    } | changes
    return {
        "files": [f for f in files if f[1] is not None],
        "data": {k: v for k, v in data.items() if v is not None},
    }


URL = "/api/v1/youtube/character-jobs"


def _reserved(client: TestClient) -> int:
    engine = client.app.state.youtube.store.engine  # type: ignore[attr-defined]
    return ledger.get_wallet(engine, client.user_id).reserved_credits  # type: ignore[attr-defined]


def test_a_character_video_is_made_from_the_pictures(app_client, tmp_path: Path) -> None:
    made = app_client.post(URL, **_form(), headers={"Idempotency-Key": "k1"})
    assert made.status_code == 202, made.text
    job = made.json()
    assert [r["pose"] for r in job["character_references"]] == ["original", "walking", "sitting"]
    assert [r["transparent"] for r in job["character_references"]] == [True, True, False]
    assert _reserved(app_client) == 25

    # The same request again is the same job, and nothing is stored twice.
    again = app_client.post(URL, **_form(), headers={"Idempotency-Key": "k1"})
    assert again.json()["id"] == job["id"]
    assert len(list((tmp_path / "youtube").iterdir())) == 1

    service = app_client.app.state.youtube
    asyncio.run(service.process_one_queued())
    done = app_client.get(f"/api/v1/youtube/jobs/{job['id']}").json()
    assert done["status"] == "completed", done
    assert len(done["character_references"]) == 3  # still there after the plan was written
    video = app_client.get(done["video_url"])
    assert video.status_code == 200
    final = tmp_path / "youtube" / job["id"] / "final.mp4"
    if final.stat().st_size > 10_000:  # ffmpeg is installed: the character is really in the video
        frame = tmp_path / "frame.png"
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-ss", "1", "-i", str(final), "-frames:v", "1",
             str(frame)], check=True, timeout=60,
        )  # fmt: skip
        with Image.open(frame) as image:
            colors = image.convert("RGB").getcolors(maxcolors=1 << 24) or []
        near = sum(
            n for n, c in colors if all(abs(a - b) < 25 for a, b in zip(c, RED, strict=True))
        )
        assert near > 20_000


def test_character_and_ordinary_videos_have_separate_lists(app_client) -> None:
    character = app_client.post(URL, **_form()).json()
    plain = app_client.post(
        "/api/v1/youtube/jobs",
        json={"prompt": "Explain black holes", "target_duration_seconds": 15},
    ).json()
    assert plain["character_references"] is None
    assert [j["id"] for j in app_client.get(URL).json()["items"]] == [character["id"]]
    ordinary = app_client.get("/api/v1/youtube/jobs").json()["items"]
    assert [j["id"] for j in ordinary] == [plain["id"]]


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"main_image": None}, "main_image"),
        ({"main_image": ("girl.png", b"", PNG)}, "main_image"),
        # A right name and type do not help a file that is not a picture, or is another kind.
        ({"main_image": ("girl.png", b"<script>alert(1)</script>", PNG)}, "main_image"),
        ({"main_image": ("girl.png", _picture("GIF"), PNG)}, "main_image"),
        ({"main_image": ("girl.png", _picture()[:300], PNG)}, "main_image"),
        ({"main_image": ("girl.exe", _picture(), PNG)}, "main_image"),
        ({"main_image": ("girl.png", b"x" * (refs.MAX_IMAGE_BYTES + 1), PNG)}, "main_image"),
        (
            {"reference_images": [("a.png", _picture(), PNG), ("b.png", b"no", PNG)]},
            "reference_images.1",
        ),
        ({"reference_images": [("a.png", _picture(), PNG)]}, "reference_images"),  # two labels
        ({"reference_images": [("a.png", b"x", PNG)] * 9}, "reference_images"),
        ({"reference_labels": ["Walking pose", "x" * 41]}, "reference_labels"),
        ({"prompt": "short"}, "prompt"),
        ({"prompt": None}, "prompt"),
        ({"target_duration_seconds": "60"}, "target_duration_seconds"),
        ({"rights_confirmed": "false"}, "rights_confirmed"),
        ({"rights_confirmed": None}, "rights_confirmed"),
    ],
)
def test_a_bad_request_names_the_field_and_charges_nothing(
    app_client, tmp_path: Path, changes: dict[str, Any], field: str
) -> None:
    answer = app_client.post(URL, **_form(**changes))
    assert answer.status_code == 422, answer.text
    assert field in answer.json()["fields"]
    assert _reserved(app_client) == 0
    assert app_client.get(URL).json()["items"] == []
    assert not list((tmp_path / "youtube").glob("*"))


def test_the_browsers_mime_type_is_not_needed(app_client) -> None:
    form = _form(main_image=("girl.webp", _picture("WEBP"), "text/plain"))
    assert app_client.post(URL, **form).status_code == 202


def test_eight_more_pictures_or_none_are_accepted(app_client, tmp_path: Path) -> None:
    none = app_client.post(URL, **_form(reference_images=[], reference_labels=None))
    assert [r["pose"] for r in none.json()["character_references"]] == ["original"]
    eight = [(f"{i}.png", _picture(), PNG) for i in range(8)]
    labels = ["Front view", "Side view", "Left view", "Right view", "Back view", "Full body",
              "Happy expression", "Happy expression"]  # fmt: skip
    made = app_client.post(URL, **_form(reference_images=eight, reference_labels=labels)).json()
    assert [r["label"] for r in made["character_references"][1:]] == labels
    stored = tmp_path / "youtube" / made["id"] / "character"
    assert len(list(stored.glob("*.png"))) == 9


def test_nothing_is_stored_without_login_or_enough_credits(
    app_client, tmp_path: Path, make_user
) -> None:
    poor = make_user(app_client, "poor@example.com")
    assert poor.post(URL, **_form()).status_code == 402
    app_client.cookies.clear()
    assert app_client.post(URL, **_form()).status_code == 401
    assert not list((tmp_path / "youtube").glob("*"))


def test_another_user_cannot_see_the_job(app_client, make_user) -> None:
    job = app_client.post(URL, **_form()).json()
    other = make_user(app_client, "other@example.com")
    assert other.get(f"/api/v1/youtube/jobs/{job['id']}").status_code == 404
    assert other.get(URL).json()["items"] == []


def test_cancelling_returns_the_credits_and_removes_the_pictures(
    app_client, tmp_path: Path
) -> None:
    job = app_client.post(URL, **_form()).json()
    folder = tmp_path / "youtube" / job["id"] / "character"
    assert len(list(folder.glob("*.png"))) == 3
    assert app_client.post(f"/api/v1/youtube/jobs/{job['id']}/cancel").status_code == 200
    assert not folder.exists() and _reserved(app_client) == 0


# ---- The separate worker -----------------------------------------------------------------------


def test_the_worker_uses_the_jobs_pictures_and_keeps_the_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = tmp_path / "youtube" / "job-1"
    record = refs.store_references(work, _file(), [])
    seen: list[Path | None] = []

    class Stop(Exception):
        pass

    def plan(**kwargs: Any) -> Any:
        seen.append(kwargs["character_images_dir"])
        raise Stop

    monkeypatch.setattr(runner, "plan_scenes_sync", plan)
    settings = WorkerSettings(data_dir=tmp_path, worker_mode="openmontage")
    job = {
        "id": "job-1", "prompt": STORY, "language": "English", "pipeline": "animated-explainer",
        "tier": "standard", "mode": "standard", "target_duration_seconds": 15,
    }  # fmt: skip
    for plan_json in ({"character": record}, None):
        with pytest.raises(Stop):
            runner.render_youtube_job({**job, "plan_json": plan_json}, work, settings)
    assert seen == [work / "character", None]


def test_the_pictures_stay_with_the_finished_video(tmp_path: Path) -> None:
    for folder in ("character", "hyperframes"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "a.png").write_bytes(b"x")
    for name in ("final.mp4", "voiceover.wav"):
        (tmp_path / name).write_bytes(b"x")
    _clean_work_dir(tmp_path, keep={"final.mp4", "character"})
    assert sorted(p.name for p in tmp_path.iterdir()) == ["character", "final.mp4"]
    _clean_work_dir(tmp_path, keep=set())  # a failed job keeps nothing
    assert not tmp_path.exists()


def test_the_worker_keeps_the_pictures_and_the_video_cannot_be_edited(
    app_client, database_url: str, tmp_path: Path, monkeypatch
) -> None:
    """D-106 with Character Studio: the worker leaves the video, its recipe and the pictures. An
    edit would make the page again without the pictures, so it is refused; other videos can
    still be edited."""

    def fake_render(job, work_dir, _settings, _progress=None):
        for name in ("recipe", "hyperframes"):
            (work_dir / name).mkdir(parents=True)
        (work_dir / "final.mp4").write_bytes(b"video")
        scene = {"start_seconds": 0, "end_seconds": 15, "description": "Walk", "narration": "Hi"}
        plan = {**(job["plan_json"] or {}), "scenes": [scene], "editable": True}
        return runner.RenderOutcome(
            work_dir / "final.mp4", 0.0, "hyperframes", plan_json=plan, recipe_saved=True
        )

    monkeypatch.setattr(worker_mod, "render_youtube_job", fake_render)
    uname = SimpleNamespace(nodename="test")  # os.uname does not exist on Windows
    monkeypatch.setattr(worker_mod.os, "uname", lambda: uname, raising=False)
    worker = worker_mod.StandaloneWorker(
        WorkerSettings(
            database_url=database_url, data_dir=tmp_path, worker_mode="mock", s3_bucket=""
        )
    )

    def make(url: str, **request: Any) -> dict[str, Any]:
        made = app_client.post(url, **request)
        assert made.status_code == 202, made.text
        assert worker.run_once() is True
        return app_client.get(f"/api/v1/youtube/jobs/{made.json()['id']}").json()

    job = make(URL, **_form())
    assert job["status"] == "completed" and len(job["character_references"]) == 3
    left = sorted(p.name for p in (tmp_path / "youtube" / job["id"]).iterdir())
    assert left == ["character", "final.mp4", "recipe"]
    assert job["editable"] is False
    refused = app_client.get(f"/api/v1/youtube/jobs/{job['id']}/scenes")
    assert (refused.status_code, refused.json()["code"]) == (409, "job_not_editable")

    ordinary = make("/api/v1/youtube/jobs", json={"prompt": "Explain how bees make honey"})
    assert ordinary["editable"] is True and ordinary["character_references"] is None
