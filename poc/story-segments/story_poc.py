"""POC: three story segments, rendered by separate worker processes, become one video.

    python poc/story-segments/story_poc.py [--openmontage DIR]

Round 1 renders all three segments, two at a time, and kills segment 2's worker in the middle of
its render. Round 2 renders only what is missing. The segments are then merged and given the master
audio with the functions already proven in poc/segment-merge. Every run writes to a new folder
`out/run-NN`. Exit code 0 only when every check passes. Windows only (process list and kill).
"""

from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import time
from fractions import Fraction
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True  # leave no cache files in the other POC's folder
sys.path.insert(0, str(HERE.parent / "segment-merge"))

import merge_poc as step1  # noqa: E402
import story  # noqa: E402

WORKERS = 2
FAILING_SEGMENT = 2
WORKER_TIMEOUT = 480
RATE = step1.RATE
SECONDS = story.SEGMENTS * story.SEGMENT_SECONDS
FRAMES = story.SEGMENTS * story.FRAMES_PER_SEGMENT
SEGMENT_SAMPLES = RATE * story.SEGMENT_SECONDS

# Nothing here may reach a paid service, whatever the shell has set.
SECRETS = ("FAL_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN")
WORKER_ENV = {
    "HYPERFRAMES_NO_TELEMETRY": "1",
    "HYPERFRAMES_NO_UPDATE_CHECK": "1",
    # 0.10.67 keeps a helper process inside the page folder for 5 minutes after a check. Windows
    # then refuses the worker's rename of that folder. Linux does not.
    "HYPERFRAMES_NO_WARM_CHECK": "1",
    # By default a render waits until no other render of the same user account is running.
    "HYPERFRAMES_RENDER_LOCK": "off",
    # OpenMontage runs `npx --yes hyperframes` with no version, which can download a newer one.
    "npm_config_offline": "true",
}


class Events:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.rows: list[dict[str, Any]] = []

    def add(self, event: str, **more: Any) -> None:
        self.rows.append({"time": time.time(), "event": event, **more})
        shown = " ".join(f"{k}={v}" for k, v in more.items() if k != "render_processes")
        print(f"{time.strftime('%H:%M:%S')} {event} {shown}", flush=True)

    def save(self) -> None:
        self.rows.sort(key=lambda row: row["time"])
        self.path.write_text("".join(json.dumps(r) + "\n" for r in self.rows), encoding="utf-8")


# ---- the input: each segment's own plan, page and voice, and the one master track ----------------


def master_samples() -> array.array:
    """One unbroken tone, with a beep of its own at the start of every segment."""
    samples = array.array("h")
    for n in range(RATE * SECONDS):
        value = 0.15 * math.sin(2 * math.pi * step1.TONE_HZ * n / RATE)
        segment, offset = divmod(n, SEGMENT_SAMPLES)
        if offset < step1.MARKER_SAMPLES:
            value += 0.5 * math.sin(2 * math.pi * step1.MARKER_HZ[segment] * offset / RATE)
        samples.append(round(value * 32767))
    return samples


def write_inputs(out: Path, master: array.array) -> None:
    step1.write_wav(out / "master.wav", master)
    for segment in range(1, story.SEGMENTS + 1):
        folder = out / "input" / f"segment-{segment}"
        folder.mkdir(parents=True)
        plan = json.dumps(story.plan(segment), indent=2)
        (folder / "plan.json").write_text(plan, encoding="utf-8")
        page = story.page(segment, "assets/voiceover.wav")
        (folder / "page.html").write_text(page, encoding="utf-8")
        start = (segment - 1) * SEGMENT_SAMPLES
        step1.write_wav(folder / "voiceover.wav", master[start : start + SEGMENT_SAMPLES])


# ---- the workers --------------------------------------------------------------------------------


def rendering_now(workers: dict[int, subprocess.Popen[bytes]]) -> dict[int, list[int]]:
    """Per segment, the Chrome processes under that worker's own `hyperframes render`."""
    query = (
        "Get-CimInstance Win32_Process | Select-Object ProcessId,ParentProcessId,Name,CommandLine"
        " | ConvertTo-Json -Compress"
    )
    done = subprocess.run(["powershell", "-NoProfile", "-Command", query], capture_output=True)
    table = {p["ProcessId"]: p for p in json.loads(done.stdout.decode("utf-8", "replace"))}
    owners = {proc.pid: segment for segment, proc in workers.items()}
    found: dict[int, list[int]] = {}
    for pid, process in table.items():
        if not process["Name"].startswith("chrome-headless-shell"):
            continue
        in_render, at, seen = False, pid, set()
        while at in table and at not in seen:
            seen.add(at)
            line = table[at]["CommandLine"] or ""
            in_render = in_render or ("hyperframes" in line and " render " in line)
            if at in owners:
                if in_render:
                    found.setdefault(owners[at], []).append(pid)
                break
            at = table[at]["ParentProcessId"]
    return found


def kill_tree(proc: subprocess.Popen[bytes]) -> None:
    """End one worker this script started, with everything the worker started."""
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    proc.wait(timeout=30)


def start_worker(
    out: Path, segment: int, attempt: int, openmontage: Path, events: Events
) -> subprocess.Popen[bytes]:
    folder = out / "attempts" / f"segment-{segment}" / f"attempt-{attempt}"
    (folder / "tmp").mkdir(parents=True)
    env = {k: v for k, v in os.environ.items() if k not in SECRETS}
    # A killed render leaves its temporary files here and nowhere else.
    env |= {**WORKER_ENV, "TEMP": str(folder / "tmp"), "TMP": str(folder / "tmp")}
    cmd = [sys.executable, str(HERE / "segment_worker.py")]
    cmd += ["--segment", str(segment), "--attempt", str(attempt)]
    cmd += ["--input", str(out / "input" / f"segment-{segment}"), "--work", str(folder / "work")]
    cmd += ["--openmontage", str(openmontage)]
    cmd += ["--openmontage-python", str(openmontage / ".venv" / "Scripts" / "python.exe")]
    with (folder / "worker.log").open("wb") as log:
        proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, env=env)
    events.add("process_started", segment=segment, attempt=attempt, pid=proc.pid)
    return proc


def finished(out: Path) -> list[int]:
    return [
        n for n in range(1, story.SEGMENTS + 1) if (out / "segments" / f"segment-{n}.mp4").is_file()
    ]


def missing(out: Path) -> list[int]:
    done = finished(out)
    return [n for n in range(1, story.SEGMENTS + 1) if n not in done]


def run_round(out: Path, number: int, openmontage: Path, events: Events, *, fail: int = 0) -> None:
    """Render every segment that has no finished video, `WORKERS` at a time."""
    waiting = missing(out)
    events.add("round_started", round=number, segments=list(waiting), already_done=finished(out))
    running: dict[int, subprocess.Popen[bytes]] = {}
    started: dict[int, float] = {}
    injected = False
    while waiting or running:
        while waiting and len(running) < WORKERS:
            segment = waiting.pop(0)
            running[segment] = start_worker(out, segment, number, openmontage, events)
            started[segment] = time.monotonic()
        time.sleep(1)
        rendering = rendering_now(running)
        if len(rendering) > 1:
            events.add("rendering_at_once", segments=sorted(rendering), render_processes=rendering)
        if fail in rendering and len(rendering) > 1 and not injected:
            injected = True
            events.add("failure_injected", segment=fail, attempt=number, pid=running[fail].pid)
            kill_tree(running[fail])
        for segment, proc in list(running.items()):
            if proc.poll() is None:
                if time.monotonic() - started[segment] < WORKER_TIMEOUT:
                    continue
                events.add("timed_out", segment=segment, attempt=number)
                kill_tree(proc)
            del running[segment]
            folder = out / "attempts" / f"segment-{segment}" / f"attempt-{number}"
            events.add(
                "process_ended",
                segment=segment,
                attempt=number,
                pid=proc.pid,
                exit_code=proc.returncode,
            )
            if (folder / "events.jsonl").is_file():
                text = (folder / "events.jsonl").read_text(encoding="utf-8")
                events.rows += [json.loads(line) for line in text.splitlines()]
            if proc.returncode == 0:
                # Renamed into place, so a half-copied file can never look finished.
                target = out / "segments" / f"segment-{segment}.mp4"
                part = Path(shutil.copyfile(folder / "work" / "final.mp4", f"{target}.part"))
                part.rename(target)
                events.add("segment_kept", segment=segment, attempt=number)
    if fail and not injected:
        raise RuntimeError(f"segment {fail} ended before its failure could be injected")
    events.add("round_ended", round=number, missing=missing(out))


def fingerprints(out: Path) -> dict[str, tuple[str, int]]:
    return {
        path.name: (hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
        for path in sorted((out / "segments").glob("segment-*.mp4"))
    }


# ---- the merge ----------------------------------------------------------------------------------


def merge(tools: step1.Tools, out: Path) -> None:
    if missing(out):
        raise RuntimeError(f"segments not finished: {missing(out)}")
    names = []
    for n in range(1, story.SEGMENTS + 1):
        # The renderer always adds the segment's own voice; the master track replaces it.
        name = f"segments/video-only-{n}.mp4"
        args = ["-i", f"segments/segment-{n}.mp4", "-map", "0:v:0", "-c", "copy", name]
        tools.ff(f"1. drop segment {n}'s own audio (stream copy)", args, out, log=True)
        names.append(name)
    step1.concat(tools, out, names, "merged-video.mp4", log=True)
    aac = ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]
    step1.add_audio(tools, out, "merged-video.mp4", "master.wav", aac, "final.mp4", log=True)


def frame_labels(tools: step1.Tools, path: Path) -> list[tuple[int, int]]:
    """(global frame number, segment number) read from the picture of every decoded frame."""
    crop = f"crop={story.BITS * story.BOX_W}:{story.BOX_H}:{story.STRIP_X}:{story.STRIP_Y}"
    raw = tools.ff(
        "read frame labels",
        ["-i", path.name, "-map", "0:v:0", "-fps_mode", "passthrough"]
        + ["-vf", f"{crop},scale={story.BITS}:1:flags=area,format=gray", "-f", "rawvideo", "-"],
        path.parent,
    )
    labels = []
    for at in range(0, len(raw), story.BITS):
        value = sum((level > 127) << bit for bit, level in enumerate(raw[at : at + story.BITS]))
        labels.append((value & (2**story.FRAME_BITS - 1), value >> story.FRAME_BITS))
    return labels


# ---- the checks ---------------------------------------------------------------------------------

Checks = dict[str, dict[str, Any]]


def check(checks: Checks, name: str, wanted: Any, actual: Any, ok: bool | None = None) -> None:
    passed = wanted == actual if ok is None else ok
    checks[name] = {"passed": passed, "expected": wanted, "actual": actual}


def video_facts(info: dict[str, Any]) -> dict[str, Any]:
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    keys = ("codec_name", "profile", "level", "width", "height", "pix_fmt", "r_frame_rate")
    keys += ("time_base", "has_b_frames", "color_space", "color_range")
    return {key: video.get(key) for key in keys}


def check_execution(checks: Checks, events: Events, before: dict, after: dict) -> None:
    def rows(name: str) -> list[dict[str, Any]]:
        return [r for r in events.rows if r["event"] == name]

    at_once = rows("rendering_at_once")
    check(
        checks,
        "two_workers_were_rendering_at_the_same_moment",
        "at least 1 sample with Chrome running under two workers' renders",
        {"samples": len(at_once), "first": at_once[0] if at_once else None},
        bool(at_once),
    )
    pids = [r["pid"] for r in rows("process_started")]
    check(checks, "every_attempt_had_its_own_process", len(pids), len(set(pids)))
    attempts = [(r["segment"], r["attempt"]) for r in rows("process_started")]
    check(checks, "attempts", [(1, 1), (2, 1), (3, 1), (2, 2)], attempts)
    failed = [(r["segment"], r["attempt"]) for r in rows("process_ended") if r["exit_code"] != 0]
    check(checks, "only_the_injected_failure_failed", [(FAILING_SEGMENT, 1)], failed)
    check(checks, "merge_refused_while_a_segment_was_missing", 1, len(rows("merge_refused")))
    retried = [r["segments"] for r in rows("round_started") if r["round"] == 2]
    check(checks, "retry_rendered_only_the_failed_segment", [[FAILING_SEGMENT]], retried)
    kept = {name: after.get(name) for name in before}
    wanted_names = [f"segment-{n}.mp4" for n in (1, 3)]
    check(checks, "finished_segments_were_there_before_the_retry", wanted_names, list(before))
    check(checks, "finished_segments_untouched_by_the_retry", before, kept)
    costs = [r["cost_usd"] for r in rows("worker_finished")]
    check(checks, "nothing_was_paid", [0] * story.SEGMENTS, costs)


def check_segments(checks: Checks, tools: step1.Tools, out: Path) -> list[str]:
    facts, hashes = [], []
    for n in range(1, story.SEGMENTS + 1):
        path = out / "segments" / f"segment-{n}.mp4"
        facts.append(video_facts(step1.probe(tools, path)))
        own = step1.frame_hashes(tools, path)
        first = (n - 1) * story.FRAMES_PER_SEGMENT
        labels = [(first + i, n) for i in range(story.FRAMES_PER_SEGMENT)]
        check(checks, f"segment_{n}_frames", story.FRAMES_PER_SEGMENT, len(own))
        good = frame_labels(tools, path) == labels
        check(checks, f"segment_{n}_frame_numbers_in_order", True, good)
        hashes += own
    check(checks, "segments_share_the_same_video_format", [facts[0]] * len(facts), facts)
    return hashes


def check_final(
    checks: Checks, tools: step1.Tools, path: Path, sources: list[str], master: array.array
) -> None:
    info = step1.probe(tools, path)
    kinds = sorted(s["codec_type"] for s in info["streams"])
    check(checks, "one_video_and_one_audio_stream", ["audio", "video"], kinds)
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    audio = next(s for s in info["streams"] if s["codec_type"] == "audio")
    shown = [f for f in info["frames"] if f["media_type"] == "video"]

    hashes = step1.frame_hashes(tools, path)
    counts = {"ffmpeg": len(hashes), "ffprobe": len(shown)}
    check(checks, "decoded_video_frames", {"ffmpeg": FRAMES, "ffprobe": FRAMES}, counts)
    rates = [video["r_frame_rate"], video["avg_frame_rate"]]
    check(checks, "frame_rate", [f"{story.FPS}/1"] * 2, rates)
    base = Fraction(video["time_base"])
    times = [f["pts"] * base for f in shown]
    off = [n for n, at in enumerate(times) if at != Fraction(n, story.FPS)]
    check(checks, "every_frame_at_its_exact_time", [], off)
    differ = [n for n, (a, b) in enumerate(zip(hashes, sources, strict=False)) if a != b]
    same = {"frames_that_differ": differ[:10], "count": len(hashes)}
    check(checks, "frames_equal_the_segments", {"frames_that_differ": [], "count": FRAMES}, same)
    labels = frame_labels(tools, path)
    wanted = [(n, n // story.FRAMES_PER_SEGMENT + 1) for n in range(FRAMES)]
    wrong = [n for n, (a, b) in enumerate(zip(labels, wanted, strict=False)) if a != b]
    check(checks, "frame_numbers_in_the_picture", [], wrong, labels == wanted)
    check(checks, "no_two_frames_are_the_same", FRAMES, len(set(hashes)))
    for edge in range(story.FRAMES_PER_SEGMENT, FRAMES, story.FRAMES_PER_SEGMENT):
        around = range(edge - 3, edge + 3)
        check(
            checks,
            f"boundary_at_frame_{edge}",
            [(*wanted[n], str(Fraction(n, story.FPS))) for n in around],
            [(*labels[n], str(times[n])) for n in around if n < min(len(labels), len(times))],
        )

    samples = step1.decode_audio(tools, path)
    check(checks, "audio_starts_at_zero", 0.0, float(audio["start_time"]))
    check(checks, "audio_sample_count", RATE * SECONDS, len(samples))
    piece = RATE // 20
    scores = [step1.match(samples, master, at, piece, 0) for at in range(0, len(master), piece)]
    worst = round(min(scores), 5)
    check(checks, "audio_matches_master_in_every_50_ms", "> 0.99", worst, worst > 0.99)
    for n in range(story.SEGMENTS):
        start, hz = n * SEGMENT_SAMPLES, step1.MARKER_HZ[n]
        first = wanted[n * story.FRAMES_PER_SEGMENT]
        lags = {lag: step1.match(samples, master, start, 2400, lag) for lag in range(-24, 25)}
        found = {
            "shift_samples": max(lags, key=lambda lag: lags[lag]),
            "beep_heard": step1.strength(samples, start, step1.MARKER_SAMPLES, hz) > 0.4,
            "first_frame_of_segment_at_seconds": float(times[labels.index(first)]),
        }
        at = float(n * story.SEGMENT_SECONDS)
        right = {"shift_samples": 0, "beep_heard": True, "first_frame_of_segment_at_seconds": at}
        check(checks, f"sound_and_picture_meet_at_{at:g}_seconds", right, found)
    for name, stream in (("video", video), ("audio", audio)):
        length = float(stream["duration_ts"] * Fraction(stream["time_base"]))
        check(checks, f"{name}_duration", float(SECONDS), length)
    file_length = float(info["format"]["duration"])
    ok = abs(file_length - SECONDS) <= 0.001
    check(checks, "file_duration", float(SECONDS), file_length, ok)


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
    ap = argparse.ArgumentParser()
    ap.add_argument("--openmontage", type=Path, default=HERE.parents[2] / "OpenMontage")
    openmontage = ap.parse_args().openmontage.resolve()

    out = new_folder()
    events = Events(out / "events.jsonl")
    tools = step1.Tools("ffmpeg", "ffprobe")
    checks: Checks = {}
    master = master_samples()
    write_inputs(out, master)
    try:
        run_round(out, 1, openmontage, events, fail=FAILING_SEGMENT)
        before = fingerprints(out)
        try:
            merge(tools, out)
        except RuntimeError as exc:
            events.add("merge_refused", reason=str(exc))
        run_round(out, 2, openmontage, events)
        merge(tools, out)
        events.add("merged", output="final.mp4")
    finally:
        events.save()

    check_execution(checks, events, before, fingerprints(out))
    check(checks, "ffmpeg_warnings", [], tools.warnings)
    check_final(checks, tools, out / "final.mp4", check_segments(checks, tools, out), master)

    # For people only: the frames around both joins, and a small preview.
    edges = range(story.FRAMES_PER_SEGMENT, FRAMES, story.FRAMES_PER_SEGMENT)
    pick = "+".join(f"eq(n,{n})" for edge in edges for n in range(edge - 2, edge + 2))
    tile = f"select='{pick}',scale=640:-2,tile=4x2:padding=6"
    picture = ["-i", "final.mp4", "-vf", tile, "-frames:v", "1", "-update", "1", "boundaries.png"]
    tools.ff("4. boundary picture", picture, out, log=True)
    small = ["-i", "final.mp4", "-vf", "scale=640:-2", "-crf", "26", "-c:a", "copy", "preview.mp4"]
    tools.ff("5. preview", small, out, log=True)

    passed = all(c["passed"] for c in checks.values())
    version = subprocess.run(
        ["cmd", "/c", "npx", "--offline", "hyperframes", "--version"],
        capture_output=True,
        text=True,
    ).stdout.strip()
    commit = subprocess.run(
        ["git", "-C", str(openmontage), "rev-parse", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    report = {
        "passed": passed,
        "renderer": {
            "path": "openmontage_worker.runner.render_youtube_job (mode=standard)",
            "hyperframes": version,
            "openmontage_commit": commit,
            "replaced_for_the_test": ["Claude page call", "voice step", "Windows Python path"],
        },
        "checks": checks,
        "commands": tools.commands,
    }
    text = json.dumps(report, indent=2, default=str)
    (out / "report.json").write_text(text, encoding="utf-8")
    print()
    for name, result in checks.items():
        print(f"  {'pass' if result['passed'] else 'FAIL'}  {name}")
    print(f"\n{'PASSED' if passed else 'FAILED'}  {out}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
