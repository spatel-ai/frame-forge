"""Try the branded look (D-083) on many videos at once, using the same code the app runs.

For every input video: the opening card, the party logo top-right during the speech, and the
closing card with the speaker's name and the account credit are added exactly as the joining step
does it (`render_brand_clips` + `compose`). Optional: photos are run through the portrait rule
(D-084) with the free mock reframe, so you can see what a landscape or square photo becomes.

Free: no database, no network, no paid service. Needs ffmpeg and ffprobe on PATH.

Usage (from backend/):
    uv run python scripts/brand_samples.py VIDEO_OR_FOLDER [...] --logo LOGO.png --out OUT_DIR \\
        [--name "Jagdeep Singh"] [--names names.csv] \\
        [--credit-name NAME] [--credit-phone PHONE] [--credit-tagline LINE] [--no-credit] \\
        [--photos PHOTO_OR_FOLDER ...] [--jobs 2]

    The credit defaults to "Heaven's", "98555-92799" and "For Branding, Creativity & Printing";
    any of the three given on the command line replaces its default. --no-credit shows none.

    names.csv: one "file name,speaker name" per line (e.g. `vide.mp4,Jagdeep Singh`); it wins over
    --name for the files it lists.

Each output is OUT_DIR/<video name>_branded.mp4; reframed photos are OUT_DIR/<photo>_portrait.jpg.
A summary table is printed at the end and written to OUT_DIR/summary.csv.
"""

from __future__ import annotations

import argparse
import csv
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image  # noqa: E402

from app.account.text import clean_card_text, clean_phone  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.media import MediaError, compose, measure  # noqa: E402
from app.media.branding import Credit, render_brand_clips  # noqa: E402

# The credit shown when none is given on the command line (owner, 2026-11-20).
DEFAULT_CREDIT_NAME = "Heaven's"
DEFAULT_CREDIT_PHONE = "98555-92799"
DEFAULT_CREDIT_TAGLINE = "For Branding, Creativity & Printing"

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv"}
PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp"}


@dataclass
class Result:
    source: str
    size: str
    shape: str
    seconds_in: str
    seconds_out: str
    took: str
    status: str
    output: str


def expand(paths: list[str], exts: set[str]) -> list[Path]:
    found: list[Path] = []
    for p in map(Path, paths):
        if p.is_dir():
            found += sorted(f for f in p.iterdir() if f.suffix.lower() in exts and f.is_file())
        elif p.is_file():
            found.append(p)
        else:
            print(f"!! not found: {p}", file=sys.stderr)
    return found


def shape(w: int, h: int) -> str:
    if w <= 0.85 * h:
        return "portrait"
    return "square" if w <= 1.15 * h else "LANDSCAPE"


def brand_one(video: Path, logo: Path, out_dir: Path, name: str | None, credit: Credit | None):
    start = time.monotonic()
    out = out_dir / f"{video.stem}_branded.mp4"
    try:
        info = measure(video)
        with tempfile.TemporaryDirectory(prefix="brand-") as tmp:
            clips = render_brand_clips(
                logo,
                info.width,
                info.height,
                info.frame_rate,
                Path(tmp),
                speaker_name=name,
                credit=credit,
            )
            compose(video, clips.start, clips.end, clips.overlay, out, clips.pad_color)
        final = measure(out)
        status = "ok" if shape(info.width, info.height) == "portrait" else "ok (not portrait)"
        return Result(
            video.name,
            f"{info.width}x{info.height}",
            shape(info.width, info.height),
            f"{info.duration:.1f}",
            f"{final.duration:.1f}",
            f"{time.monotonic() - start:.1f}s",
            status,
            str(out),
        )
    except MediaError as exc:
        return Result(video.name, "-", "-", "-", "-", f"{time.monotonic() - start:.1f}s",
                      f"FAILED: {exc}", "-")  # fmt: skip


def reframe_one(photo: Path, out_dir: Path, settings: Settings) -> Result:
    from app.providers import MockProvider

    start = time.monotonic()
    with Image.open(photo) as im:
        im.load()
        w, h = im.size
        if w <= settings.portrait_max_width_ratio * h:
            return Result(photo.name, f"{w}x{h}", "portrait", "-", "-", "0.0s",
                          "kept as it is", "-")  # fmt: skip
        result = MockProvider(settings).reframe_portrait(im, settings.portrait_target_ratio)
    out = out_dir / f"{photo.stem}_portrait.jpg"
    result.convert("RGB").save(out, "JPEG", quality=92)
    return Result(photo.name, f"{w}x{h}", shape(w, h), "-", f"{result.width}x{result.height}",
                  f"{time.monotonic() - start:.1f}s", "reframed (mock)", str(out))  # fmt: skip


def load_names(path: Path | None) -> dict[str, str]:
    if path is None:
        return {}
    names: dict[str, str] = {}
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.reader(f):
            if len(row) >= 2 and row[0].strip() and not row[0].startswith("#"):
                names[row[0].strip()] = row[1].strip()
    return names


def checked(value: str | None, label: str, max_len: int) -> str | None:
    text, error = clean_card_text(value, label, label, max_len)
    if error:
        sys.exit(f"{label}: {error}")
    return text


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("videos", nargs="*", help="video files or folders")
    ap.add_argument("--logo", type=Path, required=True, help="the party logo / banner image")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--name", help="speaker name for every video")
    ap.add_argument("--names", type=Path, help="CSV of file name,speaker name")
    ap.add_argument("--credit-name", default=DEFAULT_CREDIT_NAME)
    ap.add_argument("--credit-phone", default=DEFAULT_CREDIT_PHONE)
    ap.add_argument("--credit-tagline", default=DEFAULT_CREDIT_TAGLINE)
    ap.add_argument("--no-credit", action="store_true", help="show no credit line")
    ap.add_argument("--photos", nargs="*", default=[], help="photos to run the portrait rule on")
    ap.add_argument("--jobs", type=int, default=2, help="videos processed at the same time")
    a = ap.parse_args()

    if not a.logo.is_file():
        sys.exit(f"logo not found: {a.logo}")
    a.out.mkdir(parents=True, exist_ok=True)
    credit = None
    if a.credit_name and not a.no_credit:
        phone, error = clean_phone(a.credit_phone)
        if error:
            sys.exit(f"credit phone: {error}")
        credit = Credit(
            checked(a.credit_name, "credit name", 40) or "",
            phone,
            checked(a.credit_tagline, "credit tagline", 60),
        )
    default_name = checked(a.name, "speaker name", 60)
    names = {k: checked(v, f"name for {k}", 60) for k, v in load_names(a.names).items()}

    videos = expand(a.videos, VIDEO_EXT)
    photos = expand(a.photos, PHOTO_EXT)
    if not videos and not photos:
        sys.exit("nothing to do: give video files/folders and/or --photos")
    print(f"{len(videos)} video(s), {len(photos)} photo(s) -> {a.out}")
    if credit:
        line = f"{credit.name}" + (f" · {credit.phone}" if credit.phone else "")
        print(f"credit: {credit.tagline + ' / ' if credit.tagline else ''}Created by: {line}")
    else:
        print("credit: none")

    results: list[Result] = []
    settings = Settings()
    for photo in photos:
        results.append(reframe_one(photo, a.out, settings))
        print(f"  photo {photo.name}: {results[-1].status}")
    with ProcessPoolExecutor(max_workers=max(1, a.jobs)) as pool:
        futures = [
            pool.submit(brand_one, v, a.logo, a.out, names.get(v.name, default_name), credit)
            for v in videos
        ]
        for v, fut in zip(videos, futures, strict=True):
            results.append(fut.result())
            print(f"  video {v.name}: {results[-1].status} ({results[-1].took})")

    cols = ["source", "size", "shape", "seconds_in", "seconds_out", "took", "status", "output"]
    widths = {c: max(len(c), *(len(str(getattr(r, c))) for r in results)) for c in cols[:-1]}
    print()
    print("  ".join(c.ljust(widths[c]) for c in cols[:-1]))
    for r in results:
        print("  ".join(str(getattr(r, c)).ljust(widths[c]) for c in cols[:-1]))
    with (a.out / "summary.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        w.writerows([getattr(r, c) for c in cols] for r in results)
    failed = sum(r.status.startswith("FAILED") for r in results)
    print(f"\n{len(results) - failed} done, {failed} failed. Summary: {a.out / 'summary.csv'}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
