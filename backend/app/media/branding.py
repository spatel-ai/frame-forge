"""Opening card, closing card and corner emblem made from a customer's banner image (D-083, which
replaces the D-066/D-067 look; R-12 for the owner's own image).

The look (owner-approved 2026-11-20, from the reference video `updated.mp4`):

- Opening card (2.0 s): navy background glowing behind the centre, faint circles drifting outward,
  a few twinkling dots; the banner image settles into the centre with a soft orange glow.
- Closing card (4.0 s): the same background; the banner image, then the speaker's name with an
  orange underline, a short rule and the account's credit footer ("Created by: <name> · <phone>"),
  each line coming into focus in turn. Name and credit are optional.
- Emblem: the banner image on a transparent square, pinned top-right by `joining.compose`.

Portrait and square frames stack the card vertically; a landscape frame puts the image on the left
and the text on the right.

Works on files alone: no database, no wallet, no network, no paid service, so it may be run again.
Frames are drawn with Pillow and piped to ffmpeg as raw video; ffmpeg gets an argument list, never
a shell string (joining rule 8). Text uses the bundled Noto Sans (SIL OFL 1.1, `fonts/`), so the
look does not depend on the machine's fonts.

Output files are written under temporary names and renamed at the end; on any failure none of the
three files is left behind."""

from __future__ import annotations

import math
import random
import shutil
import subprocess
import time
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

from .joining import MediaError

DEFAULT_PAD_COLOR = "0x121e5a"  # the cards' navy edge; also the pad colour for joining
START_SECONDS = 2.0
END_SECONDS = 4.0  # long enough to read the credit for about 2 s before the closing crossfade ends
OVERLAY_MAX_SIDE = 1024
_TIMEOUT_S = 180
_FAILURE = "We could not prepare your banner for the video."

FONT_FILE = Path(__file__).resolve().parent / "fonts" / "NotoSans.ttf"
NAVY_EDGE, NAVY_GLOW = (18, 30, 90), (66, 78, 132)
ORANGE, ORANGE_TEXT = (245, 140, 40), (255, 160, 60)
WHITE, SOFT = (255, 255, 255), (210, 216, 232)


@dataclass(frozen=True)
class Credit:
    """The account's credit line on the closing card (D-085): `tagline` above, then
    "Created by: <name> · <phone>" with the name and phone in orange."""

    name: str
    phone: str | None = None
    tagline: str | None = None


@dataclass(frozen=True)
class BrandClips:
    start: Path
    end: Path
    overlay: Path
    pad_color: str  # ffmpeg colour, e.g. "0x121e5a"


# ---------------------------------------------------------------------------------- drawing
def _font(size: float, weight: str) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(FONT_FILE), max(6, round(size)))
    f.set_variation_by_name(weight)
    return f


def _text(txt: str, f: ImageFont.FreeTypeFont, fill: tuple[int, int, int]) -> Image.Image:
    left, top, right, bottom = (math.floor(v) for v in f.getbbox(txt))
    im = Image.new("RGBA", (right - left + 3, bottom - top + 3), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((-left + 1, -top + 1), txt, font=f, fill=fill)
    return im


def _fit_text(
    txt: str, size: float, weight: str, fill: tuple[int, int, int], max_w: float, wrap: bool
) -> Image.Image:
    """One line of text no wider than `max_w`: shrunk to fit, or (with `wrap`, when it would
    shrink below 75%) split into two balanced lines, centred, shrunk only if still too wide."""
    im = _text(txt, _font(size, weight), fill)
    if im.width <= max_w:
        return im
    scale = max_w / im.width
    words = txt.split()
    if wrap and scale < 0.75 and len(words) > 1:
        cut = min(
            range(1, len(words)),
            key=lambda i: abs(len(" ".join(words[:i])) - len(" ".join(words[i:]))),
        )
        f = _font(size, weight)
        lines = [_text(" ".join(words[:cut]), f, fill), _text(" ".join(words[cut:]), f, fill)]
        gap = round(size * 0.2)
        both = Image.new(
            "RGBA",
            (max(x.width for x in lines), sum(x.height for x in lines) + gap),
            (0, 0, 0, 0),
        )
        both.alpha_composite(lines[0], ((both.width - lines[0].width) // 2, 0))
        both.alpha_composite(lines[1], ((both.width - lines[1].width) // 2, lines[0].height + gap))
        return _within(both, max_w)
    return _within(_text(txt, _font(size * scale * 0.98, weight), fill), max_w)


def _within(im: Image.Image, max_w: float) -> Image.Image:
    """Font sizes are whole pixels, so a re-rendered line can still overshoot slightly."""
    if im.width <= max_w:
        return im
    target = max(1, math.floor(max_w))
    return im.resize(
        (target, max(1, round(im.height * target / im.width))), Image.Resampling.LANCZOS
    )


def _credit_line(credit: Credit, size: float) -> Image.Image:
    """'Created by: ' in white, the name and phone in orange, on one shared baseline."""
    fa, fb = _font(size, "Regular"), _font(size, "SemiBold")
    a = "Created by: "
    b = credit.name + (f" · {credit.phone}" if credit.phone else "")
    wa, wb = fa.getlength(a), fb.getlength(b)
    asc = max(fa.getmetrics()[0], fb.getmetrics()[0])
    desc = max(fa.getmetrics()[1], fb.getmetrics()[1])
    im = Image.new("RGBA", (round(wa + wb) + 4, asc + desc + 4), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.text((1, asc + 1), a, font=fa, fill=WHITE, anchor="ls")
    d.text((1 + wa, asc + 1), b, font=fb, fill=ORANGE_TEXT, anchor="ls")
    box = im.getbbox()
    return im.crop(box) if box else im


def _clamp(x: float) -> float:
    return max(0.0, min(1.0, x))


def _prog(t: float, start: float, dur: float) -> float:
    return _clamp((t - start) / dur)


def _ease_out_expo(x: float) -> float:
    return 1.0 if x >= 1 else 1 - 2 ** (-10 * x)


def _ease_out_cubic(x: float) -> float:
    return 1 - (1 - x) ** 3


def _with_opacity(im: Image.Image, op: float) -> Image.Image:
    if op >= 0.999:
        return im
    out = im.copy()
    out.putalpha(im.getchannel("A").point(lambda v: int(v * op)))
    return out


def _scaled(im: Image.Image, s: float) -> Image.Image:
    size = (max(1, round(im.width * s)), max(1, round(im.height * s)))
    return im.resize(size, Image.Resampling.LANCZOS)


def _fit(im: Image.Image, side: float) -> Image.Image:
    """Scale so the long edge is `side`, never above the source size."""
    side = min(side, max(im.size))
    return _scaled(im, side / max(im.size))


def _padded(im: Image.Image, p: int) -> Image.Image:
    out = Image.new("RGBA", (im.width + 2 * p, im.height + 2 * p), (0, 0, 0, 0))
    out.alpha_composite(im, (p, p))
    return out


def _glow(im: Image.Image, blur: float, op: float, color: tuple[int, int, int]) -> Image.Image:
    """A blurred copy of the image's own shape (works for round and non-round logos)."""
    a = im.getchannel("A").filter(ImageFilter.GaussianBlur(blur)).point(lambda v: int(v * op))
    g = Image.new("RGBA", im.size, (*color, 0))
    g.putalpha(a)
    return g


def _put(frame: Image.Image, im: Image.Image, x: float, y: float) -> None:
    frame.alpha_composite(im, (round(x), round(y)))


class _Background:
    """Navy with a glow at (cx, cy), circles drifting outward from radius r0, twinkling dots."""

    def __init__(self, w: int, h: int, cx: float, cy: float, r0: float, seed: int) -> None:
        self.w, self.h, self.cx, self.cy, self.r0 = w, h, cx, cy, r0
        big = max(w, h) * 2
        g = Image.radial_gradient("L").resize((big, big), Image.Resampling.BICUBIC)
        x0, y0 = round(big / 2 - cx), round(big / 2 - cy)
        g = g.crop((x0, y0, x0 + w, y0 + h)).point(lambda v: min(255, int(v * 1.6)))
        self.base = ImageOps.colorize(g, black=NAVY_GLOW, white=NAVY_EDGE).convert("RGBA")
        self.spacing = 0.075 * max(w, h)
        self.rmax = math.hypot(max(cx, w - cx), max(cy, h - cy))
        rnd = random.Random(seed)
        unit = max(w, h) / 1000
        self.dots = [
            (
                rnd.uniform(0, w),
                rnd.uniform(0, h),
                rnd.uniform(1.0, 2.4) * unit,
                rnd.uniform(0.4, 1.1),
                rnd.uniform(0, 1),
            )
            for _ in range(28)
        ]
        self.line = max(1.0, min(w, h) / 400)

    def frame(self, t: float) -> Image.Image:
        f = self.base.copy()
        s = 2  # draw at 2x and scale down: smooth circles
        layer = Image.new("RGBA", (self.w * s, self.h * s), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        phase = (t * 0.30) % 1.0
        k = 0
        while True:
            r = self.r0 * 1.15 + (k + phase) * self.spacing
            if r > self.rmax:
                break
            a = 0.20 * (1 - r / self.rmax) ** 0.8 * (phase if k == 0 else 1.0)
            box = [(self.cx - r) * s, (self.cy - r) * s, (self.cx + r) * s, (self.cy + r) * s]
            d.ellipse(
                box, outline=(255, 255, 255, int(255 * a)), width=max(1, round(self.line * s))
            )
            k += 1
        for x, y, rad, speed, ph in self.dots:
            a = 0.55 * (0.5 + 0.5 * math.sin(2 * math.pi * (t * speed + ph)))
            d.ellipse(
                [(x - rad) * s, (y - rad) * s, (x + rad) * s, (y + rad) * s],
                fill=(255, 255, 255, int(255 * a)),
            )
        f.alpha_composite(layer.resize((self.w, self.h), Image.Resampling.BILINEAR))
        return f


def _settle(
    frame: Image.Image, logo: Image.Image, cx: float, cy: float, p: float, from_scale: float
) -> None:
    """The image fades in, grows to full size and comes into focus, with an orange glow."""
    if p <= 0:
        return
    im = _scaled(logo, from_scale + (1 - from_scale) * p)
    if p < 0.95:
        im = im.filter(ImageFilter.GaussianBlur((1 - p) * 5))
    pad = max(8, round(max(im.size) * 0.25))
    glow = _glow(_padded(im, pad), max(im.size) * 0.06, 0.45 * p, ORANGE)
    _put(frame, glow, cx - glow.width / 2, cy - glow.height / 2)
    shadow = _glow(_padded(im, pad), max(im.size) * 0.05, 0.45 * p, (0, 0, 0))
    _put(frame, shadow, cx - shadow.width / 2, cy - shadow.height / 2 + max(im.size) * 0.02)
    _put(frame, _with_opacity(im, p), cx - im.width / 2, cy - im.height / 2)


def _focus_in(
    frame: Image.Image, im: Image.Image, x: float, y: float, p: float, rise: float
) -> None:
    """Text arrives out of focus and sharpens while rising a little."""
    if p <= 0:
        return
    if p < 0.97:
        im = _padded(im, 12).filter(ImageFilter.GaussianBlur((1 - p) * 7))
        x, y = x - 12, y - 12
    _put(frame, _with_opacity(im, p), x, y + (1 - p) * rise)


class _Cards:
    def __init__(
        self, logo: Image.Image, w: int, h: int, speaker_name: str | None, credit: Credit | None
    ) -> None:
        self.w, self.h = w, h
        s = min(w, h)
        self.stacked = h >= w * 0.87  # portrait and square
        # opening
        self.o_logo = _fit(logo, (0.30 if self.stacked else 0.42) * s)
        self.o_bg = _Background(w, h, w / 2, h / 2, max(self.o_logo.size) / 2, seed=1)
        # closing: build the text column
        k = 1.0 if self.stacked else 1.25
        # widest a text line may be: card margins (stacked) or the column right of the logo
        max_w = 0.86 * w if self.stacked else 0.38 * w
        rows: list[tuple[str, Image.Image | tuple[float, int], float]] = []
        if speaker_name:
            name = _fit_text(speaker_name, 0.062 * s * k, "Bold", WHITE, max_w, wrap=True)
            rule = (min(name.width * 0.55, 0.5 * max_w), max(2, round(0.004 * s)))
            rows += [("name", name, 0.022 * s), ("rule", rule, 0.06 * s)]
        if credit:
            rows.append(("small", (0.10 * s * k, max(2, round(0.003 * s))), 0.035 * s))
            if credit.tagline:
                rows.append(
                    (
                        "tagline",
                        _fit_text(credit.tagline, 0.024 * s * k, "Regular", SOFT, max_w, False),
                        0.012 * s,
                    )
                )
            line = _credit_line(credit, 0.027 * s * k)
            if line.width > max_w:
                line = _within(
                    _credit_line(credit, 0.027 * s * k * max_w / line.width * 0.98), max_w
                )
            rows.append(("credit", line, 0.0))
        heights = [r[1].height if isinstance(r[1], Image.Image) else r[1][1] for r in rows]
        col_h = sum(heights) + sum(r[2] for r in rows[:-1])
        if self.stacked:
            self.e_logo = _fit(logo, 0.36 * s)
            gap = 0.06 * s if rows else 0
            top = (h - (self.e_logo.height + gap + col_h)) / 2
            self.e_center = (w / 2, top + self.e_logo.height / 2)
            y, self.text_cx = top + self.e_logo.height + gap, w / 2
        else:
            self.e_logo = _fit(logo, min(0.62 * h, 0.36 * w))
            self.e_center = (w * 0.27 if rows else w / 2, h / 2)
            y, self.text_cx = (h - col_h) / 2, w * 0.66
        self.rows: list[tuple[str, Image.Image | tuple[float, int], float]] = []
        for (key, item, gap_after), height in zip(rows, heights, strict=True):
            self.rows.append((key, item, y))
            y += height + gap_after
        self.e_bg = _Background(w, h, *self.e_center, max(self.e_logo.size) / 2, seed=2)

    def opening(self, t: float) -> Image.Image:
        f = self.o_bg.frame(t)
        _settle(f, self.o_logo, self.w / 2, self.h / 2, _ease_out_expo(_prog(t, 0.25, 0.8)), 0.82)
        return f

    # when each closing-card element starts (seconds into the card)
    _STARTS = {"name": 0.25, "rule": 0.45, "small": 0.9, "tagline": 1.05, "credit": 1.2}

    def closing(self, t: float) -> Image.Image:
        f = self.e_bg.frame(t + 3.0)
        _settle(f, self.e_logo, *self.e_center, _ease_out_expo(_prog(t, 0.0, 0.8)), 0.9)
        cx = self.text_cx
        for key, item, y in self.rows:
            start = self._STARTS[key]
            if isinstance(item, Image.Image):
                p = _ease_out_cubic(_prog(t, start, 0.5))
                _focus_in(f, item, cx - item.width / 2, y, p, 8 if key == "name" else 6)
            else:  # a rule that grows from its centre
                p = _ease_out_expo(_prog(t, start, 0.6))
                if p > 0:
                    rw = max(1, round(item[0] * p))
                    alpha = 255 if key == "rule" else 220
                    _put(f, Image.new("RGBA", (rw, item[1]), (*ORANGE, alpha)), cx - rw / 2, y)
        return f


# ---------------------------------------------------------------------------------- encoding
def pad_color(image: Image.Image) -> str:
    """The cards' navy edge: joining pads with it if a clip ever needs padding (it should not,
    since the clips are made at the AI video's own size)."""
    return DEFAULT_PAD_COLOR


def _remove(*paths: Path) -> None:
    for p in paths:
        p.unlink(missing_ok=True)


def _encode(
    ffmpeg: str, draw, out: Path, *, width: int, height: int, fps: str, duration: float
) -> None:
    """Pipe `draw(t)` frames into ffmpeg: H.264 yuv420p at exactly `width` x `height` and `fps`,
    with a silent stereo 48 kHz AAC track, `duration` seconds long."""
    rate = Fraction(fps)
    n = round(duration * rate)
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{width}x{height}",
        "-r",
        fps,
        "-i",
        "-",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=48000:cl=stereo",
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-t",
        f"{n / rate:.6f}",
        "-r",
        fps,
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-movflags",
        "+faststart",
        "-f",
        "mp4",
        str(out),
    ]
    deadline = time.monotonic() + _TIMEOUT_S
    try:
        proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
        )
    except OSError as exc:
        raise MediaError(_FAILURE, str(exc)) from exc
    assert proc.stdin is not None and proc.stderr is not None
    try:
        for i in range(n):
            if time.monotonic() > deadline:
                raise MediaError(f"{_FAILURE} It took too long.")
            proc.stdin.write(draw(float(i / rate)).convert("RGB").tobytes())
        proc.stdin.close()
        err = proc.stderr.read().decode("utf-8", "replace")
        rc = proc.wait(timeout=max(1.0, deadline - time.monotonic()))
    except BrokenPipeError:
        err = proc.stderr.read().decode("utf-8", "replace")
        proc.wait()
        raise MediaError(_FAILURE, err[-4000:]) from None
    except subprocess.TimeoutExpired as exc:
        proc.kill()
        proc.wait()
        raise MediaError(f"{_FAILURE} It took too long.") from exc
    except BaseException:
        proc.kill()
        proc.wait()
        raise
    if rc != 0:
        raise MediaError(_FAILURE, err[-4000:])


def render_brand_clips(
    image: Path,
    width: int,
    height: int,
    fps: int | float | Fraction | str,
    out_dir: Path,
    *,
    speaker_name: str | None = None,
    credit: Credit | None = None,
) -> BrandClips:
    """Make `start.mp4` (2.0 s), `end.mp4` (4.0 s) and `overlay.png` in `out_dir` from one image.

    Each clip is H.264 yuv420p at exactly `width` x `height` and `fps`, with a silent stereo
    48 kHz AAC track. `speaker_name` and `credit` appear on the closing card when given.
    Raises MediaError; no partial file is left in `out_dir`."""
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise MediaError("ffmpeg is not installed or not on PATH; banners cannot be added.")
    if width < 2 or height < 2 or width % 2 or height % 2:
        raise MediaError(f"{_FAILURE} The video size must be even.")
    fps_text = str(fps)
    try:
        if Fraction(fps_text) <= 0:
            raise ValueError
    except (ValueError, ZeroDivisionError):
        raise MediaError(f"{_FAILURE} The frame rate is not valid.") from None
    if not FONT_FILE.is_file():
        raise MediaError(_FAILURE, f"bundled font missing: {FONT_FILE}")

    try:
        with Image.open(image) as opened:
            opened.load()
            source = opened.convert("RGBA")
        box = source.getbbox()
        if box is None:
            raise ValueError("the image is fully transparent")
        logo = source.crop(box)
    except Exception as exc:
        raise MediaError(_FAILURE, f"unreadable banner image: {type(exc).__name__}") from exc

    out_dir.mkdir(parents=True, exist_ok=True)
    names = {"start": "start.mp4", "end": "end.mp4", "overlay": "overlay.png"}
    final = {k: out_dir / v for k, v in names.items()}
    part = {k: out_dir / f".{v}.part" for k, v in names.items()}
    name = (speaker_name or "").strip() or None
    try:
        cards = _Cards(logo, width, height, name, credit)
        _encode(
            ffmpeg,
            cards.opening,
            part["start"],
            width=width,
            height=height,
            fps=fps_text,
            duration=START_SECONDS,
        )
        _encode(
            ffmpeg,
            cards.closing,
            part["end"],
            width=width,
            height=height,
            fps=fps_text,
            duration=END_SECONDS,
        )
        # The emblem keeps the whole image, margins included, as before (D-067).
        side = max(source.size)
        square = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        square.paste(source, ((side - source.width) // 2, (side - source.height) // 2))
        if side > OVERLAY_MAX_SIDE:
            square = square.resize((OVERLAY_MAX_SIDE, OVERLAY_MAX_SIDE), Image.Resampling.LANCZOS)
        square.save(part["overlay"], "PNG")
        for key in names:
            part[key].replace(final[key])
    except BaseException as exc:
        _remove(*part.values(), *final.values())
        if isinstance(exc, (MediaError, KeyboardInterrupt, SystemExit)):
            raise
        if isinstance(exc, Exception):
            raise MediaError(_FAILURE, f"{type(exc).__name__}: {exc}") from exc
        raise
    return BrandClips(final["start"], final["end"], final["overlay"], DEFAULT_PAD_COLOR)
