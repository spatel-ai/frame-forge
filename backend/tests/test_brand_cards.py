"""Closing-card name and account credit (D-083, D-085) and portrait-only photos (D-084).

R-98 (speaker name), R-99 (account credit), R-100 (portrait reframe). Mock only: no network, no
paid call."""
# ruff: noqa: F811  (pytest fixtures are imported by name and used as arguments)

import asyncio
import shutil
from io import BytesIO

import pytest
from PIL import Image
from sqlalchemy import text

from app.jobs import db
from app.jobs import service as service_module
from app.media.branding import Credit
from app.providers import FalProvider, MockProvider, ProviderError, VideoPoll
from tests.conftest import CONSENT_FORM
from tests.test_banners import banners_on, media, setup  # noqa: F401  (fixtures by name)
from tests.test_charging import charging  # noqa: F401
from tests.test_job_access import settings  # noqa: F401
from tests.test_job_banner_choice import app_on, logo_png, upload_banner  # noqa: F401


def photo(size: tuple[int, int], color: str = "teal") -> bytes:
    out = BytesIO()
    Image.new("RGB", size, color).save(out, "PNG")
    return out.getvalue()


def post_job(c, image: bytes):
    return c.post(
        "/api/v1/jobs",
        files={"image": ("me.png", image, "image/png")},
        data={**CONSENT_FORM, "script": "Hello there.", "language": "English"},
    )


def wait_ready(c, job_id: str) -> None:
    for _ in range(200):
        if c.get(f"/api/v1/jobs/{job_id}").json()["status"] == "audio_ready":
            return
        c.portal.call(asyncio.sleep, 0.02)
    raise AssertionError("the voice was not ready")


def stored(c, job_id: str, *columns: str) -> tuple:
    service = c.app.state.service  # type: ignore[attr-defined]
    with service.store.engine.connect() as conn:
        return tuple(
            conn.execute(
                text(f"SELECT {', '.join(columns)} FROM jobs WHERE id = :i"), {"i": job_id}
            ).one()
        )


# ---------------------------------------------------------------- account credit (D-085)
def test_credit_starts_empty_and_is_saved_per_account(app_on, make_user):
    """R-99: each account has its own credit line; another account never sees it."""
    alice = make_user(app_on, "alice@example.com")
    bob = make_user(app_on, "bob@example.com")
    assert alice.get("/api/v1/account/credit").json() == {
        "name": None,
        "phone": None,
        "tagline": None,
    }
    body = {"name": "  Heaven's ", "phone": "98555-92799", "tagline": "For Branding & Printing"}
    r = alice.put("/api/v1/account/credit", json=body)
    assert r.status_code == 200, r.text
    assert r.json() == {
        "name": "Heaven's",
        "phone": "98555-92799",
        "tagline": "For Branding & Printing",
    }
    assert alice.get("/api/v1/account/credit").json()["name"] == "Heaven's"
    assert bob.get("/api/v1/account/credit").json()["name"] is None


def test_an_empty_name_removes_the_credit(app_on, make_user):
    alice = make_user(app_on, "alice@example.com")
    alice.put("/api/v1/account/credit", json={"name": "Heaven's", "phone": "9855592799"})
    r = alice.put("/api/v1/account/credit", json={"name": " "})
    assert r.status_code == 200
    assert r.json() == {"name": None, "phone": None, "tagline": None}


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"name": "ਹੈਵਨਜ਼"}, "name"),  # Gurmukhi: the card font cannot draw it yet (R-101)
        ({"name": "x" * 41}, "name"),
        ({"name": "Heaven's", "phone": "call me"}, "phone"),
        ({"name": "Heaven's", "phone": "12"}, "phone"),
        ({"name": "Heaven's", "tagline": "y" * 61}, "tagline"),
        ({"phone": "98555 92799"}, "name"),  # a phone without a name
    ],
)
def test_bad_credit_is_422_on_the_field(app_on, make_user, body, field):
    alice = make_user(app_on, "alice@example.com")
    r = alice.put("/api/v1/account/credit", json=body)
    assert r.status_code == 422 and field in r.json()["fields"], r.text
    assert alice.get("/api/v1/account/credit").json()["name"] is None


# ---------------------------------------------------------------- speaker name (D-083)
def test_approval_stores_the_name_and_a_copy_of_the_credit(app_on, make_user, grant):
    """R-98, R-99: the job keeps the speaker name and its own copy of the credit; editing the
    credit later does not change the job."""
    alice = make_user(app_on, "alice@example.com")
    grant(app_on, alice.user_id, 1_000)
    alice.put("/api/v1/account/credit", json={"name": "Heaven's", "phone": "98555-92799"})
    banner_id = upload_banner(alice)
    r = post_job(alice, photo((600, 800)))
    job_id = r.json()["id"]
    wait_ready(alice, job_id)
    r = alice.post(
        f"/api/v1/jobs/{job_id}/approve",
        json={"banner_id": banner_id, "speaker_name": " Jagdeep   Singh "},
    )
    assert r.status_code == 200, r.text
    assert r.json()["speaker_name"] == "Jagdeep Singh"
    alice.put("/api/v1/account/credit", json={"name": "Someone Else"})
    assert stored(alice, job_id, "speaker_name", "credit_name", "credit_phone") == (
        "Jagdeep Singh",
        "Heaven's",
        "98555-92799",
    )


def test_approval_without_a_name_or_credit_stores_none(app_on, make_user, grant):
    alice = make_user(app_on, "alice@example.com")
    grant(app_on, alice.user_id, 1_000)
    banner_id = upload_banner(alice)
    job_id = post_job(alice, photo((600, 800))).json()["id"]
    wait_ready(alice, job_id)
    r = alice.post(f"/api/v1/jobs/{job_id}/approve", json={"banner_id": banner_id})
    assert r.status_code == 200 and r.json()["speaker_name"] is None
    assert stored(alice, job_id, "speaker_name", "credit_name") == (None, None)


@pytest.mark.parametrize("name", ["ਜਗਦੀਪ ਸਿੰਘ", "x" * 61])
def test_a_bad_speaker_name_is_422_and_nothing_is_held(app_on, make_user, grant, name):
    alice = make_user(app_on, "alice@example.com")
    grant(app_on, alice.user_id, 1_000)
    banner_id = upload_banner(alice)
    job_id = post_job(alice, photo((600, 800))).json()["id"]
    wait_ready(alice, job_id)
    r = alice.post(
        f"/api/v1/jobs/{job_id}/approve", json={"banner_id": banner_id, "speaker_name": name}
    )
    assert r.status_code == 422 and "speaker_name" in r.json()["fields"], r.text
    assert alice.get(f"/api/v1/jobs/{job_id}").json()["status"] == "audio_ready"
    assert alice.get("/api/v1/wallet").json()["reserved_credits"] == 0


# ---------------------------------------------------------------- portrait only (D-084)
@pytest.mark.parametrize(
    ("size", "reframed"),
    [
        ((600, 800), False),
        ((630, 750), False),
        ((660, 750), True),
        ((800, 800), True),
        ((1200, 600), True),
    ],
)
def test_photos_that_are_not_portrait_are_extended_to_portrait(
    app_on, make_user, grant, size, reframed
):
    """R-100: portrait photos (at most 0.85 as wide as tall) are kept; square and landscape ones
    are extended by the provider to 3:4 with the whole photo kept, and the job says so."""
    alice = make_user(app_on, "alice@example.com")
    grant(app_on, alice.user_id, 1_000)
    r = post_job(alice, photo(size, "red"))
    assert r.status_code == 201, r.text
    job = r.json()
    assert job["image_reframed"] is reframed
    service = app_on.app.state.service  # type: ignore[attr-defined]
    (image_file,) = stored(alice, job["id"], "image_file")
    with Image.open(service.job_dir(job["id"]) / image_file) as im:
        w, h = im.size
        served = alice.get(job["image_url"])
        assert served.status_code == 200
        assert Image.open(BytesIO(served.content)).size == (w, h)
        if reframed:
            assert w == size[0] and abs(w / h - 0.75) < 0.01
            # the original photo sits whole in the middle
            assert im.convert("RGB").getpixel((w // 2, h // 2)) == (255, 0, 0)
        else:
            assert (w, h) == size


def test_a_sideways_phone_photo_is_turned_upright_and_kept_portrait(app_on, make_user, grant):
    """A portrait phone photo stored as 800x600 with EXIF orientation 6 is turned upright before
    the checks, so it is stored 600x800 and not reframed (D-084)."""
    alice = make_user(app_on, "alice@example.com")
    grant(app_on, alice.user_id, 1_000)
    exif = Image.Exif()
    exif[0x0112] = 6  # rotate 90 degrees clockwise to display
    out = BytesIO()
    Image.new("RGB", (800, 600), "red").save(out, "JPEG", exif=exif.tobytes())
    r = alice.post(
        "/api/v1/jobs",
        files={"image": ("phone.jpg", out.getvalue(), "image/jpeg")},
        data={**CONSENT_FORM, "script": "Hello there.", "language": "English"},
    )
    assert r.status_code == 201, r.text
    assert r.json()["image_reframed"] is False
    service = app_on.app.state.service  # type: ignore[attr-defined]
    (image_file,) = stored(alice, r.json()["id"], "image_file")
    with Image.open(service.job_dir(r.json()["id"]) / image_file) as im:
        assert im.size == (600, 800)


def test_mock_reframe_keeps_the_photo_whole():
    provider = MockProvider.__new__(MockProvider)
    src = Image.new("RGB", (1000, 500), (10, 120, 200))
    out = provider.reframe_portrait(src, 0.75)
    assert out.width == 1000 and out.height % 2 == 0 and abs(out.width / out.height - 0.75) < 0.01
    top = (out.height - 500) // 2
    assert out.crop((0, top, 1000, top + 500)).tobytes() == src.tobytes()


def test_the_real_provider_refuses_reframing_until_a_model_is_approved():
    """D-084: no paid reframe call exists; with fal a non-portrait photo is a clear refusal."""
    with pytest.raises(ProviderError):
        FalProvider.reframe_portrait(None, Image.new("RGB", (800, 600)), 0.75)  # type: ignore[arg-type]


def test_a_refused_reframe_is_a_422_on_the_image_and_no_voice_is_charged(
    app_on, make_user, grant, monkeypatch
):
    alice = make_user(app_on, "alice@example.com")
    grant(app_on, alice.user_id, 1_000)
    provider = app_on.app.state.service.provider  # type: ignore[attr-defined]

    def refuse(image, ratio):
        raise ProviderError("Please upload a portrait photo.")

    monkeypatch.setattr(provider, "reframe_portrait", refuse)
    before = alice.get("/api/v1/wallet").json()
    r = post_job(alice, photo((1200, 600)))
    assert r.status_code == 422 and "image" in r.json()["fields"], r.text
    assert alice.get("/api/v1/wallet").json() == before


# ---------------------------------------------------------------- the made video (D-083)
@pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg and ffprobe are needed to add banners",
)
def test_the_closing_card_gets_the_jobs_name_and_credit(
    charging,  # noqa: F811
    banners_on,  # noqa: F811
    media,  # noqa: F811
    tmp_path,
    monkeypatch,
):
    """The joining step passes the job's own name and credit copy to the card renderer."""
    seen: list[dict] = []
    real = service_module.render_brand_clips

    def spy(*args, **kwargs):
        seen.append(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(service_module, "render_brand_clips", spy)

    async def run():
        c = setup(charging, banners_on, media, VideoPoll("done", data=media["ai"].read_bytes()))
        with c.store.engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO banners (id, user_id, name, image_file, width, height, "
                    "created_at) VALUES ('b1', :u, 'Logo', 'b1.png', 300, 300, now())"
                ),
                {"u": c.owner},
            )
        source = tmp_path / "b1.png"
        source.write_bytes(logo_png())
        job_id = await c.ready_job()
        credit = {"name": "Heaven's", "phone": "98555-92799", "tagline": None}
        c.service.approve_audio(
            c.owner, job_id, "b1", source, speaker_name="Jagdeep Singh", credit=credit
        )
        await c.drain()
        await c.service.poll_once()
        assert c.job(job_id)["status"] == db.COMPLETED

    asyncio.run(run())
    assert seen == [
        {"speaker_name": "Jagdeep Singh", "credit": Credit("Heaven's", "98555-92799", None)}
    ]
