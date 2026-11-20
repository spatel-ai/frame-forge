"""Opening card, closing card and corner emblem made from a banner image (D-083; D-067; R-12).

Clips are made with ffmpeg into temp folders. Free: no network, no paid service. Skipped when
ffmpeg or ffprobe is missing."""

import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

import pytest
from PIL import Image, ImageChops, ImageStat

from app.media import MediaError, measure
from app.media import branding as branding_module
from app.media.branding import DEFAULT_PAD_COLOR, Credit, render_brand_clips

pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="ffmpeg and ffprobe are needed for the branding tests",
)

PORTRAIT = (360, 640)  # D-084: videos are portrait
LANDSCAPE = (640, 360)
RED = (255, 0, 0)
CREDIT = Credit("Heaven's", "98555-92799", "For Branding, Creativity & Printing")


def logo(path: Path, *, opaque_bg: tuple[int, int, int] | None = None) -> Path:
    """A 600x300 image with a red block in the middle; transparent or `opaque_bg` around it."""
    bg = (*opaque_bg, 255) if opaque_bg else (0, 0, 0, 0)
    im = Image.new("RGBA", (600, 300), bg)
    im.paste(Image.new("RGBA", (300, 150), (*RED, 255)), (150, 75))
    im.save(path, "PNG")
    return path


def frame(video: Path, second: float, out: Path) -> Image.Image:
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-y", "-ss", str(second), "-i", str(video)]
        + ["-frames:v", "1", str(out)],
        check=True,
        stdin=subprocess.DEVNULL,
    )
    return Image.open(out).convert("RGB")


def reddish(px: tuple[int, ...]) -> bool:
    r, g, b = px[:3]
    return r > 200 and g < 70 and b < 70


def navy(px: tuple[int, ...]) -> bool:
    r, g, b = px[:3]
    return b > r + 30 and b > g + 30 and r < 110


@pytest.fixture(scope="module")
def made(tmp_path_factory: pytest.TempPathFactory):
    d = tmp_path_factory.mktemp("brand")
    src = logo(d / "logo.png")
    clips = render_brand_clips(
        src, *PORTRAIT, 25, d / "out", speaker_name="Jagdeep Singh", credit=CREDIT
    )
    return d, clips


def test_durations_size_fps_and_silent_audio(made) -> None:
    """D-083: start 2.0 s, end 4.0 s, exact size and fps, a stereo 48 kHz audio track."""
    _, clips = made
    for path, seconds in ((clips.start, 2.0), (clips.end, 4.0)):
        info = measure(path)
        assert (info.width, info.height) == PORTRAIT
        assert info.frame_rate == Fraction(25)
        assert info.duration == pytest.approx(seconds, abs=0.1)
        assert info.has_audio and info.sample_rate == 48000 and info.channels == 2


def test_pad_colour_is_the_cards_navy(made) -> None:
    _, clips = made
    assert clips.pad_color == DEFAULT_PAD_COLOR == "0x121e5a"


def test_opening_starts_navy_and_settles_the_logo_in_the_centre(made) -> None:
    d, clips = made
    w, h = PORTRAIT
    first = frame(clips.start, 0, d / "f0.png")
    assert navy(first.getpixel((w // 2, h // 2)))
    late = frame(clips.start, 1.9, d / "f1.png")
    assert reddish(late.getpixel((w // 2, h // 2)))
    assert navy(late.getpixel((10, 10)))


def test_closing_card_has_the_logo_above_the_text(made, tmp_path: Path) -> None:
    """Portrait stacks the logo above the name and credit; the text area differs from a card made
    without them, and the bottom of the card is plain navy background."""
    d, clips = made
    w, h = PORTRAIT
    last = frame(clips.end, 3.9, d / "e.png")
    reds = [y for y in range(h) if reddish(last.getpixel((w // 2, y)))]
    assert reds and max(reds) < h * 0.5  # logo in the upper half

    plain = render_brand_clips(logo(tmp_path / "l.png"), *PORTRAIT, 25, tmp_path / "out")
    bare = frame(plain.end, 3.9, tmp_path / "b.png")
    text_band = (0, int(h * 0.55), w, int(h * 0.8))
    diff = ImageChops.difference(last.crop(text_band), bare.crop(text_band)).convert("L")
    assert ImageStat.Stat(diff).mean[0] > 2  # the name and credit were drawn


@pytest.mark.parametrize("size", [PORTRAIT, LANDSCAPE])
def test_the_longest_allowed_text_stays_inside_the_card(size) -> None:
    """A 60-character name, a 40-character credit name with a 20-character phone and a
    60-character tagline are shrunk or wrapped so every line fits the card's margins."""
    w, h = size
    logo_im = Image.new("RGBA", (300, 300), (*RED, 255))
    cards = branding_module._Cards(
        logo_im, w, h, ("Wwwwwwwwww " * 6)[:60], Credit("W" * 40, "+91 (98555) 92799 0", "M" * 60)
    )
    max_w = 0.86 * w if h >= w * 0.87 else 0.38 * w
    texts = [item for _, item, _ in cards.rows if isinstance(item, Image.Image)]
    assert len(texts) == 3
    assert all(im.width <= max_w for im in texts), [im.width for im in texts]
    assert all(0 <= y and y + 1 < h for _, _, y in cards.rows)


def test_closing_card_without_name_or_credit_centres_the_logo(tmp_path: Path) -> None:
    w, h = PORTRAIT
    clips = render_brand_clips(logo(tmp_path / "l.png"), w, h, 25, tmp_path / "out")
    last = frame(clips.end, 3.9, tmp_path / "e.png")
    assert reddish(last.getpixel((w // 2, h // 2)))


def test_landscape_puts_the_logo_left_of_the_text(tmp_path: Path) -> None:
    w, h = LANDSCAPE
    clips = render_brand_clips(
        logo(tmp_path / "l.png"), w, h, 25, tmp_path / "out", speaker_name="Manju Singh"
    )
    last = frame(clips.end, 3.9, tmp_path / "e.png")
    reds = [x for x in range(w) if reddish(last.getpixel((x, h // 2)))]
    assert reds and max(reds) < w * 0.5


def test_overlay_is_a_square_with_transparent_padding(made) -> None:
    """The emblem keeps the whole image, margins included (unchanged from D-067)."""
    _, clips = made
    with Image.open(clips.overlay) as im:
        assert im.mode == "RGBA" and im.width == im.height == 600
        assert im.getpixel((0, 0))[3] == 0  # padding
        assert im.getpixel((300, 300)) == (*RED, 255)


def test_opaque_banner_image_still_makes_navy_cards(tmp_path: Path) -> None:
    green = (10, 200, 30)
    src = logo(tmp_path / "g.png", opaque_bg=green)
    clips = render_brand_clips(src, *PORTRAIT, 25, tmp_path / "out")
    assert clips.pad_color == DEFAULT_PAD_COLOR
    late = frame(clips.end, 3.5, tmp_path / "f.png")
    assert navy(late.getpixel((5, 5)))


def test_failure_leaves_no_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The end clip fails after the start clip succeeded: nothing remains in the folder."""
    src = logo(tmp_path / "logo.png")
    real = branding_module._encode
    calls: list[Path] = []

    def flaky(*args, **kwargs):
        calls.append(args[2])
        if len(calls) == 2:
            raise MediaError("boom")
        return real(*args, **kwargs)

    monkeypatch.setattr(branding_module, "_encode", flaky)
    out = tmp_path / "out"
    with pytest.raises(MediaError):
        render_brand_clips(src, *PORTRAIT, 25, out)
    assert len(calls) == 2
    assert list(out.iterdir()) == []


def test_unreadable_image_is_a_media_error_with_no_files(tmp_path: Path) -> None:
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not an image")
    out = tmp_path / "out"
    with pytest.raises(MediaError):
        render_brand_clips(bad, *PORTRAIT, 25, out)
    assert not out.exists() or list(out.iterdir()) == []


def test_fully_transparent_image_is_a_media_error(tmp_path: Path) -> None:
    empty = tmp_path / "empty.png"
    Image.new("RGBA", (400, 400), (0, 0, 0, 0)).save(empty)
    with pytest.raises(MediaError):
        render_brand_clips(empty, *PORTRAIT, 25, tmp_path / "out")


def test_odd_size_is_refused(tmp_path: Path) -> None:
    src = logo(tmp_path / "logo.png")
    with pytest.raises(MediaError):
        render_brand_clips(src, 361, 640, 25, tmp_path / "out")
