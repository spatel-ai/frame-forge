"""One local worker process: renders one story segment with the real Standard renderer.

It calls the production `openmontage_worker.runner.render_youtube_job` in "standard" mode, so the
page rules, the workspace, OpenMontage's `VideoCompose`, `hyperframes check`, `hyperframes render`
and the final self-review are the real ones. Only three things are replaced, in memory:

1. the Claude call returns the segment's fixed page (no paid call);
2. the voice step returns the segment's fixed audio (the Mithi model is only in the worker image);
3. OpenMontage's Python path (the runner only looks for the Linux one, `.venv/bin/python`).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from openmontage_worker import atelier, runner  # noqa: E402
from openmontage_worker.config import WorkerSettings  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--segment", type=int, required=True)
    ap.add_argument("--attempt", type=int, required=True)
    ap.add_argument("--input", type=Path, required=True)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--openmontage", type=Path, required=True)
    ap.add_argument("--openmontage-python", type=Path, required=True)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    events = args.work.parent / "events.jsonl"

    def event(name: str, **more: Any) -> None:
        line = {
            "time": time.time(),
            "segment": args.segment,
            "attempt": args.attempt,
            "pid": os.getpid(),
            "event": name,
            **more,
        }
        with events.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line) + "\n")

    page = (args.input / "page.html").read_text(encoding="utf-8")

    def fixed_page(**_: Any) -> tuple[str, float]:
        return page, 0.0

    def fixed_voice(*, work_dir: Path, **_: Any) -> tuple[Path, float]:
        return Path(shutil.copy2(args.input / "voiceover.wav", work_dir / "voiceover.wav")), 0.0

    atelier.call_claude_sync = fixed_page
    runner.prepare_voiceover_sync = fixed_voice
    runner._openmontage_python = lambda repo_dir: str(args.openmontage_python)

    plan = json.loads((args.input / "plan.json").read_text(encoding="utf-8"))
    job = {
        "id": f"poc-segment-{args.segment}",
        "prompt": plan["title"],
        "language": "English",
        "pipeline": "animated-explainer",
        "tier": "standard",
        "mode": "standard",
        "target_duration_seconds": sum(s["duration_seconds"] for s in plan["scenes"]),
        "plan_json": plan,
    }
    settings = WorkerSettings(
        data_dir=args.work,
        openmontage_repo_dir=args.openmontage,
        worker_mode="openmontage",
        render_runtime="hyperframes",
        fal_key="",
        claude_mode_setting="cli",
        # The runner refuses to start without a Claude program; the call itself is replaced above.
        claude_cli_path=sys.executable,
    )
    event("worker_started")
    try:
        outcome = runner.render_youtube_job(
            job, args.work, settings, progress=lambda text: event("progress", step=text)
        )
    except Exception as exc:
        logging.exception("segment %d failed", args.segment)
        event("worker_failed", error=str(exc)[:500])
        return 1
    event("worker_finished", output=outcome.output_path.name, cost_usd=outcome.actual_cost_usd)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
