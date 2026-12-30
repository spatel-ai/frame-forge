"""POC Step 1: separately rendered video segments merge into one correct video.

    python poc/segment-merge/merge_poc.py [--font FILE] [--ffmpeg FILE] [--ffprobe FILE]

Synthetic and self-contained: standard library, ffmpeg and ffprobe only. Every run writes to a new
folder `out/run-NN`, so nothing is overwritten. Exit code 0 only when every check passes AND every
deliberately broken merge is caught by those same checks.
"""

from __future__ import annotations

import argparse
import array
import json
import math
import subprocess
import sys
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent

FPS = 30  # test only
SEGMENTS = 3
FRAMES_PER_SEGMENT = 60
FRAMES = SEGMENTS * FRAMES_PER_SEGMENT
WIDTH, HEIGHT = 1280, 720

RATE = 48_000
SECONDS = 6
SAMPLES = RATE * SECONDS
TONE_HZ = 220  # runs through the whole track, so a gap or a jump anywhere shows
MARKER_HZ = (880, 1320, 1760)  # one beep per segment start: 0 s, 2 s and 4 s
MARKER_SAMPLES = RATE // 10

# A strip of black and white boxes: 8 bits of global frame number, then 2 bits of segment number.
BITS = 10
BOX_W, BOX_H = 80, 48
STRIP_X, STRIP_Y = (WIDTH - BITS * BOX_W) // 2, 640

FONTS = (
    "C:/Windows/Fonts/consolab.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
)
# The same settings for every segment and one time base: stream copy needs that.
ENCODE = [
    *("-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p"),
    *("-x264-params", "open-gop=0", "-video_track_timescale", "15360"),
]


class Tools:
    def __init__(self, ffmpeg: str, ffprobe: str) -> None:
        self.ffmpeg, self.ffprobe = ffmpeg, ffprobe
        self.commands: list[dict[str, str]] = []
        self.warnings: list[str] = []

    def run(self, step: str, cmd: list[str], cwd: Path, *, log: bool = False) -> bytes:
        if log:
            self.commands.append({"step": step, "command": subprocess.list2cmdline(cmd)})
        done = subprocess.run(cmd, cwd=cwd, capture_output=True)
        if done.returncode != 0:
            raise RuntimeError(f"{step} failed:\n{done.stderr.decode(errors='replace')[-3000:]}")
        # ffmpeg only warns about segments that do not fit together, and still exits with 0.
        if log and done.stderr.strip():
            self.warnings.append(f"{step}: {done.stderr.decode(errors='replace').strip()[-1000:]}")
        return done.stdout

    def ff(self, step: str, args: list[str], cwd: Path, *, log: bool = False) -> bytes:
        # -n: never overwrite a file.
        cmd = [self.ffmpeg, "-hide_banner", "-v", "warning" if log else "error", "-n", *args]
        return self.run(step, cmd, cwd, log=log)


# ---- making the test input ----------------------------------------------------------------------


def render_segment(tools: Tools, out: Path, index: int, font: str) -> Path:
    """One segment in its own ffmpeg process. It knows only its own number and first frame."""
    first = index * FRAMES_PER_SEGMENT
    font = font.replace(":", r"\:")
    text = f"drawtext=fontfile='{font}':fontcolor=white:box=1:boxcolor=black:boxborderw=16"
    filters = [
        f"{text}:fontsize=200:x=(w-tw)/2:y=190:text='%{{eif\\:n+{first}\\:d\\:3}}'",
        f"{text}:fontsize=64:x=(w-tw)/2:y=60:text='SEGMENT {index + 1}'",
    ]
    for bit in range(BITS):
        x = STRIP_X + bit * BOX_W
        box = f"drawbox=x={x}:y={STRIP_Y}:w={BOX_W}:h={BOX_H}:t=fill"
        on = f"mod(floor((n+{first})/{2**bit}),2)" if bit < 8 else str((index + 1) >> (bit - 8) & 1)
        filters += [f"{box}:color=black", f"{box}:color=white:enable='{on}'"]
    target = out / "segments" / f"segment-{index + 1}.mp4"
    source = f"testsrc2=size={WIDTH}x{HEIGHT}:rate={FPS}"
    tools.ff(
        f"1. render segment {index + 1}",
        ["-f", "lavfi", "-i", source, "-vf", ",".join(filters)]
        + ["-frames:v", str(FRAMES_PER_SEGMENT), *ENCODE, "-an"]
        + [target.relative_to(out).as_posix()],
        out,
        log=True,
    )
    return target


def master_samples() -> array.array:
    samples = array.array("h")
    for n in range(SAMPLES):
        value = 0.15 * math.sin(2 * math.pi * TONE_HZ * n / RATE)
        segment, offset = divmod(n, SAMPLES // SEGMENTS)
        if offset < MARKER_SAMPLES:
            value += 0.5 * math.sin(2 * math.pi * MARKER_HZ[segment] * offset / RATE)
        samples.append(round(value * 32767))
    return samples


def write_wav(path: Path, samples: array.array) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(RATE)
        wav.writeframes(samples.tobytes())


# ---- merging ------------------------------------------------------------------------------------


def concat(tools: Tools, out: Path, names: list[str], target: str, *, log: bool = False) -> None:
    listing = out / f"{Path(target).stem}.txt"
    listing.write_text("".join(f"file '{name}'\n" for name in names), encoding="utf-8")
    tools.ff(
        "2. merge segments (concat demuxer, stream copy)",
        ["-f", "concat", "-safe", "0", "-i", listing.name, "-map", "0:v:0", "-c", "copy", target],
        out,
        log=log,
    )


def add_audio(
    tools: Tools,
    out: Path,
    video: str,
    audio: str,
    codec: list[str],
    target: str,
    *,
    log: bool = False,
) -> None:
    tools.ff(
        f"3. add master audio ({codec[1]})",
        ["-i", video, "-channel_layout", "mono", "-i", audio]
        + ["-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy"]
        + [*codec, target],
        out,
        log=log,
    )


# ---- measuring ----------------------------------------------------------------------------------


def frame_hashes(tools: Tools, path: Path) -> list[str]:
    """MD5 of every decoded frame. `passthrough`: ffmpeg may not add or drop any to fix the rate."""
    text = tools.ff(
        "hash decoded frames",
        ["-i", path.name, "-map", "0:v:0", "-fps_mode", "passthrough", "-f", "framemd5", "-"],
        path.parent,
    ).decode()
    return [ln.split(",")[-1].strip() for ln in text.splitlines() if ln and ln[0] != "#"]


def frame_labels(tools: Tools, path: Path) -> list[tuple[int, int]]:
    """(global frame number, segment number) read from the picture of every decoded frame."""
    crop = f"crop={BITS * BOX_W}:{BOX_H}:{STRIP_X}:{STRIP_Y},scale={BITS}:1:flags=area,format=gray"
    raw = tools.ff(
        "read frame labels",
        ["-i", path.name, "-map", "0:v:0", "-vf", crop, "-fps_mode", "passthrough"]
        + ["-f", "rawvideo", "-"],
        path.parent,
    )
    labels = []
    for at in range(0, len(raw), BITS):
        value = sum((level > 127) << bit for bit, level in enumerate(raw[at : at + BITS]))
        labels.append((value & 0xFF, value >> 8))
    return labels


def probe(tools: Tools, path: Path) -> dict[str, Any]:
    cmd = [tools.ffprobe, "-v", "error", "-count_frames", "-show_streams", "-show_format"]
    cmd += ["-show_frames", "-of", "json", path.name]
    return json.loads(tools.run("probe", cmd, path.parent))


def decode_audio(tools: Tools, path: Path) -> array.array:
    args = ["-i", path.name, "-map", "0:a:0", "-f", "s16le", "-c:a", "pcm_s16le", "-"]
    return array.array("h", tools.ff("decode audio", args, path.parent))


def strength(samples: array.array, start: int, count: int, hz: float) -> float:
    """How loud one frequency is in a piece of audio (0 to 1)."""
    re = im = 0.0
    for n in range(count):
        angle = 2 * math.pi * hz * n / RATE
        value = samples[start + n] / 32767
        re += value * math.cos(angle)
        im += value * math.sin(angle)
    return 2 * math.hypot(re, im) / count


def match(samples: array.array, master: array.array, start: int, count: int, lag: int) -> float:
    """Correlation (1 = the same) of a piece of the audio, `lag` samples later, with the master."""
    a = samples[start + lag : start + lag + count] if start + lag >= 0 else []
    b = master[start : start + count]
    if len(a) != count:
        return 0.0
    power = math.sqrt(sum(x * x for x in a) * sum(y * y for y in b))
    return sum(x * y for x, y in zip(a, b, strict=True)) / power if power else 0.0


# ---- the checks ---------------------------------------------------------------------------------


def validate(
    tools: Tools, path: Path, expected: list[str], master: array.array, *, lossless: bool
) -> dict[str, dict[str, Any]]:
    checks: dict[str, dict[str, Any]] = {}

    def check(name: str, ok: bool, wanted: Any, actual: Any) -> None:
        checks[name] = {"passed": bool(ok), "expected": wanted, "actual": actual}

    info = probe(tools, path)
    video = [s for s in info["streams"] if s["codec_type"] == "video"]
    audio = [s for s in info["streams"] if s["codec_type"] == "audio"]
    found = [len(video), len(audio)]
    check("one_video_and_one_audio_stream", found == [1, 1], [1, 1], found)
    if found != [1, 1]:
        return checks
    v, a = video[0], audio[0]

    # Video: count, rate, time of every frame.
    hashes = frame_hashes(tools, path)
    counts = {"ffmpeg": len(hashes), "ffprobe": int(v["nb_read_frames"])}
    check("decoded_video_frames", set(counts.values()) == {FRAMES}, FRAMES, counts)
    rates = [v["r_frame_rate"], v["avg_frame_rate"]]
    check("frame_rate", all(Fraction(r) == FPS for r in rates), f"{FPS}/1", rates)
    base = Fraction(v["time_base"])
    times = [f["pts"] * base for f in info["frames"] if f["media_type"] == "video"]
    off = [n for n, t in enumerate(times) if t != Fraction(n, FPS)]
    seen = {"frames_off": off[:5], "first": str(times[0]), "last": str(times[-1])}
    check("every_frame_at_n_over_30_seconds", not off and len(times) == FRAMES, "all", seen)

    # Video: content and order.
    wrong = [n for n, (x, y) in enumerate(zip(hashes, expected, strict=False)) if x != y]
    seen = {"compared": min(len(hashes), len(expected)), "first_different": wrong[:5]}
    check("frame_hashes_equal_the_ordered_segment_hashes", hashes == expected, "all equal", seen)
    unique = len(set(hashes))
    check("no_two_frames_are_the_same", unique == len(hashes), len(hashes), unique)
    labels = frame_labels(tools, path)
    want = [(n, n // FRAMES_PER_SEGMENT + 1) for n in range(FRAMES)]
    numbers = [n for n, _ in labels]
    seen = {
        "missing": sorted(set(range(FRAMES)) - set(numbers))[:10],
        "repeated": sorted({n for n in numbers if numbers.count(n) > 1})[:10],
    }
    check("frame_numbers_in_the_picture_are_0_to_179_in_order", labels == want, "0..179", seen)
    for edge in range(FRAMES_PER_SEGMENT, FRAMES, FRAMES_PER_SEGMENT):
        near = range(edge - 3, edge + 3)
        rows = [
            {
                "frame": n,
                "number_in_picture": labels[n][0],
                "segment_in_picture": labels[n][1],
                "time": str(times[n]),
                "hash_equals_source": hashes[n] == expected[n],
            }
            for n in near
            if n < min(len(labels), len(times), len(hashes))
        ]
        ok = [(r["number_in_picture"], r["segment_in_picture"]) for r in rows]
        good = ok == [want[n] for n in near] and all(r["hash_equals_source"] for r in rows)
        check(f"boundary_at_frame_{edge}", good, [list(want[n]) for n in near], rows)

    # Audio: where it starts, how long it is, and that it is the master, unbroken.
    samples = decode_audio(tools, path)
    kind = [int(a["sample_rate"]), a["channels"]]
    check("audio_format", kind == [RATE, 1], [RATE, 1], kind)
    check("audio_starts_at_zero", Fraction(a["start_time"]) == 0, "0", a["start_time"])
    check("audio_sample_count", len(samples) == SAMPLES, SAMPLES, len(samples))
    if lossless:
        same = samples == master
        check("audio_samples_identical_to_master", same, "identical", "identical" if same else "no")
    # In 50 ms pieces, each against the master at the same position. A gap, a repeat or a shift
    # makes at least one piece unlike the master.
    piece = RATE // 20
    scores = [match(samples, master, at, piece, 0) for at in range(0, SAMPLES, piece)]
    low = min(range(len(scores)), key=scores.__getitem__)
    seen = {"lowest": round(scores[low], 6), "at_seconds": low / 20}
    check("audio_matches_master_without_a_break", scores[low] > 0.99, "> 0.99 everywhere", seen)
    for segment, hz in enumerate(MARKER_HZ):
        name, at = f"marker_at_{2 * segment}_seconds", segment * SAMPLES // SEGMENTS
        wanted = {"hz": hz, "level": 0.5, "level_after": 0, "shift_samples": 0}
        if at + 4 * MARKER_SAMPLES > len(samples):
            check(name, False, wanted, "the audio ends before it")
            continue
        level = strength(samples, at, MARKER_SAMPLES, hz)
        after = strength(samples, at + 2 * MARKER_SAMPLES, MARKER_SAMPLES, hz)
        shift = max(range(-48, 49), key=lambda lag: match(samples, master, at, 2400, lag))
        seen = {
            "hz": hz,
            "level": round(level, 4),
            "level_after": round(after, 4),
            "shift_samples": shift,
        }
        check(name, level > 0.4 and after < 0.02 and shift == 0, wanted, seen)

    # Lengths. The streams' are exact; the file's own is rounded by the container.
    video_seconds = int(v["duration_ts"]) * base
    audio_seconds = int(a["duration_ts"]) * Fraction(a["time_base"])
    check("video_duration", video_seconds == SECONDS, "6", str(video_seconds))
    check("audio_duration", audio_seconds == SECONDS, "6", str(audio_seconds))
    whole = info["format"]["duration"]
    close = abs(Fraction(whole) - SECONDS) <= Fraction(1, 1000)
    check("file_duration", close, "6 (+/- 1 ms)", whole)
    return checks


def broken_merges(
    tools: Tools, out: Path, parts: list[str], expected: list[str], master: array.array
) -> dict[str, Any]:
    """The checks are worth something only if they fail for a bad merge. Each of these is one."""
    folder = out / "broken"
    folder.mkdir()
    a, b, c = (f"../{part}" for part in parts)
    gap = array.array("h", master)
    gap[SAMPLES // 2 : SAMPLES // 2 + 480] = array.array("h", [0] * 480)
    write_wav(folder / "good.wav", master)
    write_wav(folder / "gap.wav", gap)
    write_wav(folder / "late.wav", array.array("h", [0] * 24) + master[:-24])
    for name, change in (("short", "select='not(eq(n,30))'"), ("double", "loop=1:1:30")):
        edit = ["-i", b, "-vf", f"{change},setpts=N/{FPS}/TB", *ENCODE, f"{name}.mp4"]
        tools.ff(f"broken: {name}", edit, folder)
    labels = "frame_numbers_in_the_picture_are_0_to_179_in_order"
    # name: the segments, the audio, and the check that has to fail
    cases = {
        "segment_missing": ([a, c], "good", "decoded_video_frames"),
        "segments_swapped": ([a, c, b], "good", labels),
        "one_frame_missing": ([a, "short.mp4", c], "good", "decoded_video_frames"),
        "one_frame_twice": ([a, "double.mp4", c], "good", labels),
        "audio_gap_of_10_ms": ([a, b, c], "gap", "audio_matches_master_without_a_break"),
        "audio_half_a_millisecond_late": ([a, b, c], "late", "marker_at_2_seconds"),
    }
    results = {}
    for name, (names, audio, must_fail) in cases.items():
        concat(tools, folder, names, f"{name}-video.mp4")
        pcm = ["-c:a", "pcm_s16le"]
        add_audio(tools, folder, f"{name}-video.mp4", f"{audio}.wav", pcm, f"{name}.mov")
        checks = validate(tools, folder / f"{name}.mov", expected, master, lossless=False)
        results[name] = {
            "caught": not checks[must_fail]["passed"],
            "by": must_fail,
            "failed_checks": [n for n, c in checks.items() if not c["passed"]],
        }
    return results


# ---- the run ------------------------------------------------------------------------------------


def new_folder() -> Path:
    for number in range(1, 1000):
        folder = HERE / "out" / f"run-{number:02d}"
        try:
            folder.mkdir(parents=True)
        except FileExistsError:
            continue
        (folder / "segments").mkdir()
        return folder
    raise RuntimeError("too many runs in out/")


def main() -> int:
    parser = argparse.ArgumentParser(description="Merge separately rendered segments and check it")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    parser.add_argument("--ffprobe", default="ffprobe")
    parser.add_argument("--font", default=next((f for f in FONTS if Path(f).is_file()), None))
    args = parser.parse_args()
    if not args.font:
        parser.error("no font found; give one with --font")
    tools = Tools(args.ffmpeg, args.ffprobe)
    versions = {
        name: tools.run(name, [exe, "-version"], HERE).decode().splitlines()[0]
        for name, exe in (("ffmpeg", args.ffmpeg), ("ffprobe", args.ffprobe))
    }
    out = new_folder()

    # Three processes at once, each knowing nothing of the others.
    with ThreadPoolExecutor(SEGMENTS) as pool:
        segments = list(
            pool.map(lambda i: render_segment(tools, out, i, args.font), range(SEGMENTS))
        )
    master = master_samples()
    write_wav(out / "master.wav", master)

    source = [frame_hashes(tools, path) for path in segments]
    expected = [h for hashes in source for h in hashes]
    parts = [path.relative_to(out).as_posix() for path in segments]
    concat(tools, out, parts, "merged-video.mp4", log=True)
    # The video people get, and one with the audio untouched, to show that muxing changes nothing.
    aac, pcm = ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"], ["-c:a", "pcm_s16le"]
    add_audio(tools, out, "merged-video.mp4", "master.wav", aac, "final.mp4", log=True)
    add_audio(tools, out, "merged-video.mp4", "master.wav", pcm, "final-pcm.mov", log=True)

    results = {
        "final.mp4": validate(tools, out / "final.mp4", expected, master, lossless=False),
        "final-pcm.mov": validate(tools, out / "final-pcm.mov", expected, master, lossless=True),
    }
    broken = broken_merges(tools, out, parts, expected, master)

    # For people: a small copy, and the frames around both boundaries in one picture.
    small = ["-vf", "scale=640:-2", "-c:v", "libx264", "-crf", "26", "-c:a", "copy"]
    tools.ff("4. preview", ["-i", "final.mp4", *small, "preview.mp4"], out, log=True)
    pick = "+".join(f"eq(n,{edge + d})" for edge in (60, 120) for d in (-2, -1, 0, 1))
    tile = f"select='{pick}',scale=480:-2,tile=4x2:padding=6"
    picture = ["-i", "final.mp4", "-vf", tile, "-frames:v", "1", "-update", "1", "boundaries.png"]
    tools.ff("5. boundary picture", picture, out, log=True)

    source_frames = [len(hashes) for hashes in source]
    passed = (
        not tools.warnings
        and source_frames == [FRAMES_PER_SEGMENT] * SEGMENTS
        and all(c["passed"] for checks in results.values() for c in checks.values())
        and all(c["caught"] for c in broken.values())
    )
    report = {
        "passed": passed,
        "made_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "versions": versions,
        "input": {
            "fps": FPS,
            "segments": SEGMENTS,
            "frames_per_segment": FRAMES_PER_SEGMENT,
            "size": [WIDTH, HEIGHT],
            "sample_rate": RATE,
            "samples": SAMPLES,
        },
        "source_segment_frames": source_frames,
        "merge_method": "concat demuxer, video stream copy (no re-encoding, no fallback)",
        "ffmpeg_warnings": tools.warnings,
        "checks": results,
        "broken_merges_caught": broken,
        "commands": sorted(tools.commands, key=lambda c: c["step"]),
        "frame_hashes": expected,
    }
    (out / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for name, checks in results.items():
        print(f"\n{name}")
        for check_name, c in checks.items():
            print(f"  {'pass' if c['passed'] else 'FAIL'}  {check_name}")
            if not c["passed"]:
                print(f"        expected {c['expected']}\n        actual   {c['actual']}")
    print(f"\nffmpeg warnings: {tools.warnings or 'none'}\n\nbroken merges")
    for name, c in broken.items():
        print(f"  {'caught' if c['caught'] else 'MISSED'}  {name}: {', '.join(c['failed_checks'])}")
    print(f"\n{'PASSED' if passed else 'FAILED'}  {out}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
