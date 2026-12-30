"""Run one Claude prompt through Claude Code's non-interactive CLI (`claude -p`).

Worker copy of backend/app/scripts/claude_cli.py (the worker imports nothing from
backend/app). Keep the two files in step. Replaces the direct Anthropic Messages API call.
Verified against Claude Code 2.1.345 (`claude --help`, 2026-12-17) and https://code.claude.com/docs/en/headless.md:

- The prompt goes in on stdin and the system prompt through `--system-prompt-file`, so long or
  multi-line text never passes through a command line (Windows length and quoting limits).
- `--output-format stream-json --verbose --include-partial-messages` prints one JSON event per
  line while Claude works (shown live in the terminal, D-091), ending with the result object:
  `result`, `is_error`, `total_cost_usd`, `usage` (token counts) and `modelUsage`. A failed run
  exits non-zero and/or sets `is_error`.
- Every call is autonomous (D-091): AUTONOMOUS_PREAMBLE leads the system prompt, and
  `--permission-prompts none` denies anything that would wait for an approval.
- `--tools ""`, `--max-turns 1`, `--setting-sources ""`, `--strict-mcp-config` and an empty
  working directory keep the call a plain completion: no tools, no repository CLAUDE.md, hooks,
  skills or MCP servers.
- Authentication is whatever Claude Code supports, read from the inherited environment
  (precedence per https://code.claude.com/docs/en/authentication.md): Bedrock/Vertex,
  ANTHROPIC_AUTH_TOKEN, ANTHROPIC_API_KEY, apiKeyHelper, CLAUDE_CODE_OAUTH_TOKEN
  (`claude setup-token`), then a `claude auth login` credential. `--bare` is not used because it
  would accept only ANTHROPIC_API_KEY.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import tempfile
import threading
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .live_process import run_live

log = logging.getLogger("openmontage_worker")

_MAX_STDERR_LOG = 300
_PROGRESS_EVERY_SECONDS = 3.0
_THINKING_EVERY_SECONDS = 10.0

# While the first model's usage limit is reached, the second one does its calls (owner, D-116).
# Every call asks the first model again (a refusal takes seconds and is free), so it takes over
# by itself after its reset.
LIMIT_FALLBACK = {"claude-fable-5-2": "claude-opus-5-6"}

# Set by a caller whose work can be cancelled: a running call is stopped once the event is set.
STOP_CALLS: ContextVar[threading.Event | None] = ContextVar("stop_claude_calls", default=None)

# Leads every system prompt (D-091). Frameforge runs Claude unattended: nobody can answer.
AUTONOMOUS_PREAMBLE = """OPERATING MODE: AUTONOMOUS, NON-INTERACTIVE.
You are one step of an automated Frameforge video pipeline. No human reads your reply before the
next step runs, and nobody can answer questions or approve anything.
- Never ask questions, request confirmation, offer choices, or wait for approval.
- When something is missing, ambiguous or has several valid options, choose the most appropriate
  recommended option yourself (the safest, most conventional choice that fits the brief) and
  continue. Do not mention that you made a choice unless the output format has a field for it.
- Complete the whole task in this single response: no partial work, no placeholders, no "TODO",
  no "let me know", no follow-up offers.
- Output exactly the format the task specifies and nothing else.
- If the request would require unsafe or disallowed content, produce the closest safe version
  that still satisfies the format instead of refusing in prose.
"""


class ClaudeCliError(Exception):
    """The CLI could not produce a result. The message is safe to log; it never holds prompts."""


class ClaudeLimitError(ClaudeCliError):
    """The login's usage limit is reached (D-114). Trying again before `resets_at` is useless."""

    def __init__(self, message: str, resets_at: datetime) -> None:
        super().__init__(message)
        self.resets_at = resets_at


@dataclass(frozen=True)
class ClaudeCliResult:
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    cache_creation_input_tokens: int
    cache_read_input_tokens: int
    cost_usd: float


def resolve_claude_cli(configured: str) -> str | None:
    """Return an executable path for `configured` (a name on PATH or a path), else None.

    `shutil.which` honours PATHEXT on Windows, so `claude` finds `claude.exe` or an npm
    `claude.cmd` shim there, and the native binary on macOS and Linux.
    """
    value = configured.strip() or "claude"
    found = shutil.which(value)
    if found:
        return found
    path = Path(value).expanduser()
    if path.is_file() and os.access(path, os.X_OK):
        return str(path)
    return None


def build_claude_args(cli: str, *, model: str, system_prompt_file: Path) -> list[str]:
    return [
        cli,
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--include-partial-messages",
        "--permission-prompts",
        "none",
        "--model",
        model,
        "--system-prompt-file",
        str(system_prompt_file),
        "--tools",
        "",
        "--max-turns",
        "1",
        "--no-session-persistence",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--setting-sources",
        "",
    ]


def _parse_result(stdout: str) -> dict[str, Any] | None:
    """Return the `type: result` object: the last stream-json line (or a single JSON document)."""
    text = stdout.strip()
    candidates = [text] + [line for line in reversed(text.splitlines()) if line.startswith("{")]
    for candidate in candidates:
        try:
            data = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(data, dict) and ("result" in data or data.get("type") == "result"):
            return data
    return None


def _limit_reset(stdout: str) -> datetime | None:
    """When the limit that refused this call resets, or None when no limit refused it. The CLI
    prints a `rate_limit_event` with status "rejected" and `resetsAt` in Unix seconds (seen live
    with Claude Code 2.1.296 on 2026-12-30)."""
    for line in reversed(stdout.splitlines()):
        if '"rate_limit_event"' not in line:
            continue
        try:
            info = json.loads(line)["rate_limit_info"]
            if info["status"] != "rejected":
                return None
            return datetime.fromtimestamp(info["resetsAt"], timezone.utc)
        except (ValueError, KeyError, TypeError, OverflowError, OSError):
            continue
    return None


def _model_from(data: dict[str, Any], requested: str) -> str:
    """The model that answered. Raises if the CLI answered with a different model than requested
    (seen live on 2026-12-17: `--model claude-opus-4-1` was answered by claude-opus-5-5)."""
    usage = data.get("modelUsage")
    if not isinstance(usage, dict) or not usage:
        return requested
    answered = [str(name) for name in usage]
    for name in answered:
        if name == requested or name.startswith(requested + "["):
            return name
    raise ClaudeCliError(
        f"Claude CLI answered with {', '.join(answered)} instead of the required {requested}"
    )


@dataclass
class _Progress:
    """Turns stream-json events into short terminal lines; never logs prompt or answer text."""

    label: str
    chars: int = 0
    last_report: float = field(default_factory=time.monotonic)
    started: float = field(default_factory=time.monotonic)

    def __call__(self, line: str) -> None:
        if not line.startswith("{"):
            return
        try:
            event = json.loads(line)
        except ValueError:
            return
        kind = event.get("type")
        if kind == "system" and event.get("subtype") == "init":
            log.info(
                "%s | started: model=%s, Claude Code %s",
                self.label,
                event.get("model"),
                event.get("claude_code_version"),
            )
        elif kind == "stream_event":
            inner = event.get("event") or {}
            delta = inner.get("delta") or {} if isinstance(inner, dict) else {}
            text = delta.get("text") if isinstance(delta, dict) else None
            now = time.monotonic()
            if isinstance(text, str):
                self.chars += len(text)
                if now - self.last_report >= _PROGRESS_EVERY_SECONDS:
                    log.info("%s | writing... %d characters so far", self.label, self.chars)
                    self.last_report = now
            elif self.chars == 0 and now - self.last_report >= _THINKING_EVERY_SECONDS:
                # Before the first answer text Opus may think for minutes; events still arrive,
                # so the quiet-process heartbeat never fires. Show that it is working.
                log.info("%s | thinking... %.0fs since start", self.label, now - self.started)
                self.last_report = now
        elif kind == "assistant" and (event.get("error") or event.get("is_api_error_message")):
            log.warning(
                "%s | API error: %s", self.label, event.get("api_error") or event.get("error")
            )


def fallback_after_limit(model: str, label: str) -> str | None:
    """The model that does a call `model` refused because of its usage limit, if there is one."""
    fallback = LIMIT_FALLBACK.get(model)
    if fallback:
        log.warning("%s | %s reached its usage limit; %s does this call", label, model, fallback)
    return fallback


def run_claude_print(
    *,
    cli: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    timeout_seconds: float,
    extra_env: dict[str, str] | None = None,
    drop_env: tuple[str, ...] = (),
    label: str = "claude",
) -> ClaudeCliResult:
    """Run `claude -p` and return its text and usage. Blocking; call it from a thread.

    `drop_env` names variables removed from the CLI's environment (the YouTube worker removes
    every paid credential, D-104). Progress (start, characters written, heartbeat, finish,
    warnings, errors) is logged live. A model at its usage limit is replaced for this call
    (LIMIT_FALLBACK); ClaudeLimitError means that no model could answer.
    """

    def run(name: str) -> ClaudeCliResult:
        return _run_print(
            cli=cli,
            model=name,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            timeout_seconds=timeout_seconds,
            extra_env=extra_env,
            drop_env=drop_env,
            label=label,
        )

    try:
        return run(model)
    except ClaudeLimitError as first:
        fallback = fallback_after_limit(model, label)
        if fallback is None:
            raise
        try:
            return run(fallback)
        except ClaudeLimitError as second:
            # Work can go on as soon as either model answers again.
            raise ClaudeLimitError(str(second), min(first.resets_at, second.resets_at)) from first


def _run_print(
    *,
    cli: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    timeout_seconds: float,
    extra_env: dict[str, str] | None,
    drop_env: tuple[str, ...],
    label: str,
) -> ClaudeCliResult:
    """One call of one model."""
    env = {k: v for k, v in os.environ.items() if k not in drop_env}
    if extra_env:
        env.update({k: v for k, v in extra_env.items() if v and k not in drop_env})
    log.info("%s | calling Claude (%s, prompt %d characters)", label, model, len(user_prompt))
    with tempfile.TemporaryDirectory(prefix="ff-claude-") as tmp:
        workdir = Path(tmp)
        system_file = workdir / "system-prompt.txt"
        system_file.write_text(AUTONOMOUS_PREAMBLE + "\n" + system_prompt, encoding="utf-8")
        args = build_claude_args(cli, model=model, system_prompt_file=system_file)
        try:
            proc = run_live(
                args,
                label=label,
                logger=log,
                timeout_seconds=timeout_seconds,
                cwd=workdir,
                env=env,
                input_text=user_prompt,
                on_stdout_line=_Progress(label),
                stop=STOP_CALLS.get(),
            )
        except FileNotFoundError as exc:
            log.error("%s | Claude CLI not found at %r", label, cli)
            raise ClaudeCliError(f"Claude CLI not found at {cli!r}") from exc
        except subprocess.TimeoutExpired as exc:
            raise ClaudeCliError(f"Claude CLI timed out after {timeout_seconds:g}s") from exc

    data = _parse_result(proc.stdout or "")
    if data is None:
        stderr = (proc.stderr or "").strip()[:_MAX_STDERR_LOG]
        log.error("%s | exited %d without a result", label, proc.returncode)
        raise ClaudeCliError(
            f"Claude CLI exited {proc.returncode} without a JSON result (stderr: {stderr!r})"
        )
    if proc.returncode != 0 or data.get("is_error"):
        reason = data.get("api_error") or data.get("terminal_reason") or data.get("subtype")
        # `result` holds the CLI's own error text (for example "Not logged in"), never our prompt.
        detail = str(data.get("result") or "")[:_MAX_STDERR_LOG]
        log.error("%s | failed (exit %d, %s): %s", label, proc.returncode, reason, detail)
        message = f"Claude CLI failed (exit {proc.returncode}, reason {reason!s}): {detail}"
        resets_at = _limit_reset(proc.stdout or "")
        if resets_at is not None:
            raise ClaudeLimitError(message, resets_at)
        raise ClaudeCliError(message)

    raw_usage = data.get("usage")
    usage: dict[str, Any] = raw_usage if isinstance(raw_usage, dict) else {}
    try:
        answered_model = _model_from(data, model)
    except ClaudeCliError as exc:
        log.error("%s | %s", label, exc)
        raise
    result = ClaudeCliResult(
        text=str(data.get("result") or "").strip(),
        model=answered_model,
        input_tokens=int(usage.get("input_tokens") or 0),
        output_tokens=int(usage.get("output_tokens") or 0),
        cache_creation_input_tokens=int(usage.get("cache_creation_input_tokens") or 0),
        cache_read_input_tokens=int(usage.get("cache_read_input_tokens") or 0),
        cost_usd=float(data.get("total_cost_usd") or 0.0),
    )
    log.info(
        "%s | finished in %.1fs: model=%s, %d output tokens, %d characters, $%.4f",
        label,
        proc.seconds,
        result.model,
        result.output_tokens,
        len(result.text),
        result.cost_usd,
    )
    return result


def flatten_system_blocks(system_blocks: list[dict[str, Any]]) -> str:
    return "\n\n".join(
        str(block.get("text", "")) for block in system_blocks if isinstance(block, dict)
    ).strip()


def flatten_messages(messages: list[dict[str, str]]) -> str:
    """One user turn is sent as-is; a longer history is written out as a transcript."""
    if len(messages) == 1:
        return messages[0].get("content", "")
    return "\n\n".join(
        f"{m.get('role', 'user').capitalize()}: {m.get('content', '')}" for m in messages
    )
