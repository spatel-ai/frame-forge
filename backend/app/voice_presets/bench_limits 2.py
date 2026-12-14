"""Benchmark speech synthesis latency, concurrency, and rate limits (US-048 AC 1)."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from app.core.config import Settings
from app.providers import Provider, ProviderError, build_provider

DEFAULT_SEQUENTIAL_COUNT = 20
DEFAULT_PARALLEL_COUNT = 5
DEFAULT_LANGUAGE = "English"
DEFAULT_PRESET_VOICE = "Kore"
DEFAULT_TEXT = "Hello! This is a quick voice limit check for Frameforge."


@dataclass(frozen=True)
class CallSample:
    phase: str
    index: int
    ok: bool
    latency_ms: float
    rate_limited: bool = False
    error: str | None = None


@dataclass(frozen=True)
class PhaseSummary:
    phase: str
    requests: int
    succeeded: int
    failed: int
    rate_limited: int
    total_wall_ms: float
    min_ms: float
    avg_ms: float
    p50_ms: float
    p95_ms: float
    max_ms: float
    errors: tuple[str, ...]


@dataclass(frozen=True)
class VoiceBenchmarkReport:
    provider: str
    route: str
    language: str
    preset_voice: str
    sequential: PhaseSummary
    parallel: PhaseSummary
    samples: tuple[CallSample, ...]


def _percentile(sorted_values: list[float], fraction: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return round(sorted_values[0], 2)
    pos = (len(sorted_values) - 1) * fraction
    low = math.floor(pos)
    high = math.ceil(pos)
    if low == high:
        return round(sorted_values[low], 2)
    weight = pos - low
    return round(sorted_values[low] * (1.0 - weight) + sorted_values[high] * weight, 2)


def _is_rate_limit_error(message: str) -> bool:
    lowered = message.lower()
    return "429" in lowered or "rate limit" in lowered or "too many requests" in lowered


def _summarize_phase(phase: str, wall_ms: float, samples: list[CallSample]) -> PhaseSummary:
    latencies = sorted(sample.latency_ms for sample in samples)
    succeeded = sum(1 for sample in samples if sample.ok)
    failed = len(samples) - succeeded
    rate_limited = sum(1 for sample in samples if sample.rate_limited)
    errors = tuple(sample.error for sample in samples if sample.error is not None)
    avg = round(sum(latencies) / len(latencies), 2) if latencies else 0.0
    return PhaseSummary(
        phase=phase,
        requests=len(samples),
        succeeded=succeeded,
        failed=failed,
        rate_limited=rate_limited,
        total_wall_ms=round(wall_ms, 2),
        min_ms=round(latencies[0], 2) if latencies else 0.0,
        avg_ms=avg,
        p50_ms=_percentile(latencies, 0.50),
        p95_ms=_percentile(latencies, 0.95),
        max_ms=round(latencies[-1], 2) if latencies else 0.0,
        errors=errors,
    )


async def _run_one(
    provider: Provider,
    *,
    phase: str,
    index: int,
    text: str,
    language: str,
    preset_voice: str | None,
) -> CallSample:
    started = time.perf_counter()
    try:
        await provider.synthesize_speech(text, language, preset_voice=preset_voice)
    except ProviderError as exc:
        elapsed = (time.perf_counter() - started) * 1000.0
        msg = str(exc)
        return CallSample(
            phase=phase,
            index=index,
            ok=False,
            latency_ms=round(elapsed, 2),
            rate_limited=_is_rate_limit_error(msg),
            error=msg,
        )
    except Exception as exc:
        elapsed = (time.perf_counter() - started) * 1000.0
        msg = f"{type(exc).__name__}: {exc}"
        return CallSample(
            phase=phase,
            index=index,
            ok=False,
            latency_ms=round(elapsed, 2),
            rate_limited=_is_rate_limit_error(msg),
            error=msg,
        )
    elapsed = (time.perf_counter() - started) * 1000.0
    return CallSample(phase=phase, index=index, ok=True, latency_ms=round(elapsed, 2))


async def run_voice_benchmark(
    provider: Provider,
    *,
    sequential_count: int = DEFAULT_SEQUENTIAL_COUNT,
    parallel_count: int = DEFAULT_PARALLEL_COUNT,
    language: str = DEFAULT_LANGUAGE,
    preset_voice: str | None = DEFAULT_PRESET_VOICE,
    text: str = DEFAULT_TEXT,
    route_label: str | None = None,
) -> VoiceBenchmarkReport:
    """Execute sequential and parallel synthesize_speech calls and collect metrics."""
    seq_samples: list[CallSample] = []
    seq_start = time.perf_counter()
    for idx in range(1, sequential_count + 1):
        seq_samples.append(
            await _run_one(
                provider,
                phase="sequential",
                index=idx,
                text=text,
                language=language,
                preset_voice=preset_voice,
            )
        )
    seq_wall = (time.perf_counter() - seq_start) * 1000.0

    par_start = time.perf_counter()
    par_samples = list(
        await asyncio.gather(
            *(
                _run_one(
                    provider,
                    phase="parallel",
                    index=idx,
                    text=text,
                    language=language,
                    preset_voice=preset_voice,
                )
                for idx in range(1, parallel_count + 1)
            )
        )
    )
    par_wall = (time.perf_counter() - par_start) * 1000.0

    resolved_route = route_label or (
        "fal-ai/gemini-3.1-flash-tts" if provider.name == "fal" else provider.name
    )
    return VoiceBenchmarkReport(
        provider=provider.name,
        route=resolved_route,
        language=language,
        preset_voice=preset_voice or "default",
        sequential=_summarize_phase("sequential", seq_wall, seq_samples),
        parallel=_summarize_phase("parallel", par_wall, par_samples),
        samples=tuple([*seq_samples, *par_samples]),
    )


def format_report_markdown(report: VoiceBenchmarkReport) -> str:
    """Format benchmark measurements as Markdown for docs and owner review."""
    mode_tag = "MOCK-VERIFIED" if report.provider == "mock" else "VERIFIED"
    lines = [
        "# Gemini Voice Limits Benchmark Run",
        "",
        f"- **Status:** `{mode_tag}`",
        f"- **Provider / Route:** `{report.provider}` (`{report.route}`)",
        f"- **Language / Voice:** `{report.language}` / `{report.preset_voice}`",
        "",
        (
            "| Phase | Requests | Succeeded | Failed | 429 Rate Limits | "
            "Min (ms) | Avg (ms) | P50 (ms) | P95 (ms) | Max (ms) | Wall (ms) |"
        ),
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for phase in (report.sequential, report.parallel):
        lines.append(
            f"| {phase.phase} | {phase.requests} | {phase.succeeded} | {phase.failed} | "
            f"{phase.rate_limited} | {phase.min_ms:.2f} | {phase.avg_ms:.2f} | "
            f"{phase.p50_ms:.2f} | {phase.p95_ms:.2f} | {phase.max_ms:.2f} | "
            f"{phase.total_wall_ms:.2f} |"
        )
    lines.append("")
    all_errors = [*report.sequential.errors, *report.parallel.errors]
    if all_errors:
        lines.append("## Errors Observed")
        for err in all_errors:
            lines.append(f"- `{err}`")
    else:
        lines.append("No errors or rate limits observed in this run.")
    lines.append("")
    return "\n".join(lines)


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m app.voice_presets.bench_limits",
        description="Run 20 sequential + 5 parallel speech synthesis requests and log limits.",
    )
    parser.add_argument("--sequential", type=int, default=DEFAULT_SEQUENTIAL_COUNT)
    parser.add_argument("--parallel", type=int, default=DEFAULT_PARALLEL_COUNT)
    parser.add_argument("--language", default=DEFAULT_LANGUAGE)
    parser.add_argument("--voice", default=DEFAULT_PRESET_VOICE)
    parser.add_argument(
        "--confirm-paid-run",
        action="store_true",
        help="Required (Gate C, D-021) when running against a paid provider.",
    )
    parser.add_argument("--report-md", default="", help="Optional Markdown report path.")
    parser.add_argument("--json", action="store_true", help="Output JSON summary.")
    return parser.parse_args(argv)


def main(
    argv: Sequence[str] | None = None,
    *,
    settings: Settings | None = None,
    provider: Provider | None = None,
) -> int:
    """CLI entrypoint for US-048 voice limits benchmarking."""
    args = _parse_args(argv)
    resolved_settings = settings or Settings()
    resolved_provider = provider or build_provider(resolved_settings)

    if resolved_provider.name != "mock" and not args.confirm_paid_run:
        total = args.sequential + args.parallel
        print(
            f"Refusing {total} paid call(s) against {resolved_provider.name} without "
            "--confirm-paid-run (Gate C, D-021).",
            file=sys.stderr,
        )
        return 2

    report = asyncio.run(
        run_voice_benchmark(
            resolved_provider,
            sequential_count=args.sequential,
            parallel_count=args.parallel,
            language=args.language,
            preset_voice=args.voice,
        )
    )
    if args.report_md:
        out_path = Path(args.report_md)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(format_report_markdown(report), encoding="utf-8")

    if args.json:
        print(json.dumps(asdict(report), indent=2))
    else:
        print(format_report_markdown(report))
    return 0 if (report.sequential.failed + report.parallel.failed) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
