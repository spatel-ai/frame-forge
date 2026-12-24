"""Local visual card + clean audio renderer for OpenMontage YouTube previews."""

from __future__ import annotations

import logging
import shutil
import subprocess
import wave
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from ..media.branding import FONT_FILE
from .character_images import CharacterImage

log = logging.getLogger("avatar")

_FALLBACK_MP4_BYTES = b"\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom\x00\x00\x00\x08free"

_WIDTH = 1280
_HEIGHT = 720
_BG_DARK = (15, 23, 42)
_CARD_BG = (30, 41, 59)
_CARD_BORDER = (71, 85, 105)
_ACCENT_INDIGO = (99, 102, 241)
_ACCENT_AMBER = (249, 115, 22)
_INK_PRIMARY = (248, 250, 252)
_INK_MUTED = (203, 213, 225)
_PILL_BG = (51, 65, 85)


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if FONT_FILE.is_file():
        return ImageFont.truetype(str(FONT_FILE), size)
    return ImageFont.load_default()


def _wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
    max_lines: int,
) -> list[str]:
    words = text.split()
    if not words:
        return []
    lines: list[str] = []
    current = words[0]
    for word in words[1:]:
        candidate = f"{current} {word}"
        if draw.textlength(candidate, font=font) <= max_width:
            current = candidate
        else:
            if len(lines) + 1 >= max_lines:
                break
            lines.append(current)
            current = word
    remaining_idx = sum(len(line.split()) for line in lines)
    tail = " ".join(words[remaining_idx:])
    if tail:
        while draw.textlength(tail, font=font) > max_width and len(tail) > 4:
            tail = tail[:-4].rstrip() + "..."
        lines.append(tail)
    return lines[:max_lines]


def write_silent_wav(path: Path, duration_seconds: float, sample_rate: int = 48000) -> Path:
    """Write a clean silent stereo WAV file so mock previews never emit harsh tones."""
    path.parent.mkdir(parents=True, exist_ok=True)
    frames = max(sample_rate, int(round(duration_seconds * sample_rate)))
    silence_chunk = b"\x00\x00\x00\x00" * 4096
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        remaining = frames
        while remaining > 0:
            take = min(4096, remaining)
            wf.writeframes(silence_chunk[: take * 4] if take < 4096 else silence_chunk)
            remaining -= take
    return path


def render_scene_cards(
    *,
    job: dict[str, Any],
    plan: dict[str, Any],
    work_dir: Path,
    character_images: Sequence[CharacterImage] = (),
) -> list[tuple[Path, float]]:
    """Render HD PNG storyboard cards with scene title, visual card, and caption box, and a pose of
    the supplied character, if any (the offline plan names no poses, so they take turns)."""
    raw_scenes = plan.get("scenes") or []
    if not raw_scenes:
        raw_scenes = [
            {
                "scene_number": 1,
                "duration_seconds": max(
                    3.0, min(float(job.get("target_duration_seconds", 15)), 8.0)
                ),
                "on_screen_text": str(job.get("prompt") or "YouTube Video")[:72],
                "narration": str(job.get("prompt") or ""),
            }
        ]

    title_font = _load_font(48)
    meta_font = _load_font(22)
    caption_font = _load_font(26)
    total = len(raw_scenes)
    pipeline_label = str(job.get("pipeline") or "explainer").replace("-", " ").title()
    language = str(job.get("language") or "English")
    rendered: list[tuple[Path, float]] = []

    for idx, scene in enumerate(raw_scenes, start=1):
        img = Image.new("RGB", (_WIDTH, _HEIGHT), _BG_DARK)
        draw = ImageDraw.Draw(img)

        # Top accent stripe & header metadata
        draw.rectangle((0, 0, _WIDTH, 8), fill=_ACCENT_INDIGO)
        draw.rectangle((0, 8, int(_WIDTH * (idx / total)), 14), fill=_ACCENT_AMBER)

        badge = f"FRAMEFORGE  ·  {pipeline_label}  ·  Scene {idx} / {total}"
        draw.text((72, 46), badge, font=meta_font, fill=_INK_MUTED)
        lang_w = int(draw.textlength(language, font=meta_font))
        pill_x = _WIDTH - 72 - lang_w - 32
        draw.rounded_rectangle((pill_x, 38, _WIDTH - 72, 78), radius=16, fill=_PILL_BG)
        draw.text((pill_x + 16, 46), language, font=meta_font, fill=_INK_PRIMARY)

        # Central headline card
        draw.rounded_rectangle(
            (72, 120, _WIDTH - 72, 430),
            radius=20,
            fill=_CARD_BG,
            outline=_CARD_BORDER,
            width=2,
        )
        headline = str(scene.get("on_screen_text") or plan.get("title") or job.get("prompt") or "")
        headline_lines = _wrap_text(
            draw, headline, title_font, _WIDTH - (520 if character_images else 240), max_lines=4
        )
        y = 175
        for line in headline_lines:
            draw.text((120, y), line, font=title_font, fill=_INK_PRIMARY)
            y += 64
        if character_images:
            with Image.open(character_images[(idx - 1) % len(character_images)].path) as source:
                figure = source.convert("RGBA")
            figure.thumbnail((280, 290))
            img.paste(figure, (_WIDTH - 260 - figure.width // 2, 426 - figure.height), figure)

        # Narration caption box
        narration = str(scene.get("narration") or job.get("prompt") or "")
        draw.rounded_rectangle((72, 470, _WIDTH - 72, 646), radius=16, fill=(20, 29, 48))
        caption_lines = _wrap_text(draw, narration, caption_font, _WIDTH - 208, max_lines=3)
        cy = 496
        for line in caption_lines:
            draw.text((104, cy), line, font=caption_font, fill=_INK_MUTED)
            cy += 40

        # Bottom progress track
        draw.rounded_rectangle((72, 672, _WIDTH - 72, 684), radius=6, fill=_PILL_BG)
        fill_x = 72 + int((_WIDTH - 144) * (idx / total))
        draw.rounded_rectangle((72, 672, fill_x, 684), radius=6, fill=_ACCENT_INDIGO)

        card_path = work_dir / f"scene_{idx}.png"
        img.save(card_path, format="PNG")
        dur = max(2.0, min(float(scene.get("duration_seconds") or 5.0), 8.0))
        rendered.append((card_path, dur))
    return rendered


def encode_scene_slideshow_mp4(
    *,
    cards: list[tuple[Path, float]],
    audio_path: Path,
    output_path: Path,
) -> Path:
    """Mux Pillow storyboard cards and voiceover/silence into a valid H.264/AAC MP4."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        log.warning("ffmpeg not found; writing fallback MP4 stub for %s", output_path)
        output_path.write_bytes(_FALLBACK_MP4_BYTES)
        return output_path

    cmd: list[str] = [ffmpeg, "-y"]
    filter_parts: list[str] = []
    for i, (card_path, dur) in enumerate(cards):
        cmd.extend(["-loop", "1", "-t", f"{dur:.2f}", "-i", str(card_path)])
        filter_parts.append(f"[{i}:v]scale={_WIDTH}:{_HEIGHT},fps=15,format=yuv420p[v{i}]")

    audio_idx = len(cards)
    total_dur = max(1.0, sum(dur for _, dur in cards))
    cmd.extend(["-i", str(audio_path)])
    concat_inputs = "".join(f"[v{i}]" for i in range(len(cards)))
    filter_parts.append(f"{concat_inputs}concat=n={len(cards)}:v=1:a=0[vout]")
    filter_parts.append(f"[{audio_idx}:a:0]apad=whole_dur={total_dur:.2f}[aout]")

    cmd.extend(
        [
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[vout]",
            "-map",
            "[aout]",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-tune",
            "stillimage",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-ac",
            "2",
            "-ar",
            "48000",
            "-movflags",
            "+faststart",
            "-shortest",
            str(output_path),
        ]
    )
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=90, check=False)
    if res.returncode != 0 or not output_path.is_file():
        raise RuntimeError(f"FFmpeg slideshow encode failed: {res.stderr[-400:]}")
    return output_path


def media_duration_seconds(path: Path) -> float:
    """Return audio/video duration in seconds via ffprobe (with WAV fallback)."""
    if not path.is_file():
        return 0.0
    ffprobe = shutil.which("ffprobe")
    if ffprobe is not None:
        probe = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if probe.returncode == 0:
            try:
                return max(0.0, float(probe.stdout.strip()))
            except ValueError:
                pass
    if path.suffix.lower() == ".wav":
        try:
            with wave.open(str(path), "rb") as wf:
                rate = wf.getframerate()
                return wf.getnframes() / float(rate) if rate > 0 else 0.0
        except Exception:
            return 0.0
    return 0.0


def scale_scenes_to_audio(
    scenes: list[dict[str, Any]], audio_duration: float
) -> list[dict[str, Any]]:
    """Return copied scenes scaled up proportionally if voiceover exceeds planned length."""
    copied = [dict(s) for s in scenes]
    total_dur = sum(max(2.0, float(s.get("duration_seconds") or 5.0)) for s in copied) or 1.0
    scale = (audio_duration / total_dur) if audio_duration > total_dur else 1.0
    for s in copied:
        base = max(2.0, float(s.get("duration_seconds") or 5.0))
        s["duration_seconds"] = round(base * scale, 2)
    return copied


def with_node22_path(env: dict[str, str]) -> dict[str, str]:
    """Ensure Node >= 22 (nvm install if present) precedes older system Node for HyperFrames."""
    updated = dict(env)
    node_bin = shutil.which("node", path=updated.get("PATH"))
    if node_bin:
        probe = subprocess.run(
            [node_bin, "-p", "process.versions.node.split('.')[0]"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if probe.returncode == 0 and probe.stdout.strip().isdigit():
            if int(probe.stdout.strip()) >= 22:
                return updated

    nvm_root = Path.home() / ".nvm" / "versions" / "node"
    if nvm_root.is_dir():
        candidates = sorted(
            (p / "bin" for p in nvm_root.glob("v2*") if (p / "bin" / "node").is_file()),
            reverse=True,
        )
        for bin_dir in candidates:
            major_str = bin_dir.parent.name.lstrip("v").split(".")[0]
            if major_str.isdigit() and int(major_str) >= 22:
                updated["PATH"] = f"{bin_dir}:{updated.get('PATH', '')}"
                return updated
    return updated


def build_openmontage_compose_payload(
    *,
    job: dict[str, Any],
    plan: dict[str, Any],
    cards: list[tuple[Path, float]],
    work_dir: Path,
    audio_path: Path,
    output_path: Path,
    render_runtime: str,
) -> dict[str, Any]:
    """Build OpenMontage `VideoCompose` (`render`) inputs with accurate timings and audio."""
    raw_scenes = plan.get("scenes") or []
    durations = [
        max(
            2.0,
            float(
                (raw_scenes[i].get("duration_seconds") if i < len(raw_scenes) else None)
                or cards[i][1]
            ),
        )
        for i in range(len(cards))
    ]
    total_dur = sum(durations) or 1.0
    audio_dur = media_duration_seconds(audio_path)
    if audio_dur > total_dur:
        scale = audio_dur / total_dur
        durations = [round(d * scale, 2) for d in durations]

    cuts: list[dict[str, Any]] = []
    assets: list[dict[str, Any]] = []
    cursor = 0.0
    for idx, (card_path, _dur) in enumerate(cards, start=1):
        dur = durations[idx - 1]
        scene = raw_scenes[idx - 1] if idx - 1 < len(raw_scenes) else {}
        in_s = round(cursor, 3)
        out_s = round(cursor + dur, 3)
        source_id = f"scene_{idx}_visual"
        assets.append(
            {
                "id": source_id,
                "type": "image",
                "path": str(card_path),
                "scene_id": f"scene_{idx}",
            }
        )
        cuts.append(
            {
                "id": f"cut_{idx}",
                "scene_id": f"scene_{idx}",
                "type": "image",
                "source": source_id,
                "in_seconds": in_s,
                "out_seconds": out_s,
                "start": in_s,
                "duration": dur,
                "text": str(scene.get("on_screen_text") or plan.get("title") or ""),
                "narration": str(scene.get("narration") or ""),
                "transition": str(scene.get("transition") or "cut"),
            }
        )
        cursor = out_s

    audio_end = round(min(audio_dur, cursor) if audio_dur > 0 else cursor, 3)
    assets.append({"id": "narration_audio", "type": "audio", "path": str(audio_path)})

    pipeline = str(job.get("pipeline") or plan.get("pipeline") or "animated-explainer")
    renderer_family = "CinematicRenderer" if pipeline == "cinematic" else "Explainer"

    return {
        "workspace_path": str(work_dir / "hyperframes"),
        "edit_decisions": {
            "version": "1.0",
            "project_id": str(job["id"]),
            "render_runtime": render_runtime,
            "renderer_family": renderer_family,
            "cuts": cuts,
            "audio": {
                "narration": {
                    "segments": [
                        {
                            "asset_id": "narration_audio",
                            "start_seconds": 0.0,
                            "end_seconds": audio_end,
                        }
                    ]
                }
            },
            "metadata": {"proposal_render_runtime": render_runtime},
        },
        "asset_manifest": {"version": "1.0", "assets": assets},
        "output_path": str(output_path),
        "audio_path": str(audio_path),
    }


def build_openmontage_atelier_payload(
    *,
    job_id: str,
    pipeline: str,
    workspace_dir: Path,
    cuts: list[dict[str, Any]],
    assets: list[dict[str, Any]],
    audio_path: Path,
    output_path: Path,
) -> dict[str, Any]:
    """Build OpenMontage `VideoCompose` payload targeting an authored HyperFrames atelier dir."""
    renderer_family = "CinematicRenderer" if pipeline == "cinematic" else "Explainer"
    return {
        "workspace_path": str(workspace_dir),
        "edit_decisions": {
            "version": "1.0",
            "project_id": job_id,
            "render_runtime": "hyperframes",
            "composition_mode": "atelier",
            "renderer_family": renderer_family,
            "cuts": cuts,
            "metadata": {"proposal_render_runtime": "hyperframes"},
        },
        "asset_manifest": {"version": "1.0", "assets": assets},
        "output_path": str(output_path),
        "audio_path": str(audio_path),
    }
