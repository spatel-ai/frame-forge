"""YouTube's Claude runs on the Claude subscription only (owner, 2026-12-23; D-104).

Claude Code picks its credential from the environment, and an API key or a cloud-provider switch
wins over the subscription token (https://code.claude.com/docs/en/authentication.md). One key
left in the server's .env would quietly bill an API account for every video. So every Claude
call the worker makes gets an environment without these variables, and Claude can only use
CLAUDE_CODE_OAUTH_TOKEN (`claude setup-token`) or a `claude login` on the machine. Without
either, the call fails clearly ("Not logged in") and the job fails; nothing falls back to an API.
Talking-head scripts (backend/app/scripts) are not affected.
"""

from __future__ import annotations

from collections.abc import Mapping

# Every variable that makes Claude Code use something other than the subscription.
PAID_CLAUDE_ENV_KEYS = (
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
)


def claude_credential_note(env: Mapping[str, str]) -> str:
    """One log line naming the credential YouTube's Claude uses. Never contains a value."""
    if env.get("CLAUDE_CODE_OAUTH_TOKEN"):
        note = "Claude: subscription token (CLAUDE_CODE_OAUTH_TOKEN)"
    else:
        note = "Claude: this machine's `claude login` (no CLAUDE_CODE_OAUTH_TOKEN set)"
    ignored = [k for k in PAID_CLAUDE_ENV_KEYS if env.get(k)]
    if ignored:
        note += "; " + ", ".join(ignored) + " set but ignored, YouTube never uses an API account"
    return note
