"""Staff command for cloned voices whose outcome is unknown (M5.7, T-591; D-079).

    uv run python -m app.my_voices.staff list
    uv run python -m app.my_voices.staff refund <id>
    uv run python -m app.my_voices.staff mark-ready <id> --voice-id <provider voice id>
    uv run python -m app.my_voices.staff mark-failed <id>

- `list`: voices at `needs_review` (and any still `cloning`), oldest first.
- `refund`: a `needs_review` or `failed` voice becomes `failed` and its 150 credits are returned
  (`clone_return`), in one transaction. Once only: a second refund writes nothing (exit 1).
- `mark-ready`: a `needs_review` voice becomes `ready` with the provider's voice id (found in the
  provider's dashboard). It has no preview clip. A refunded voice is `failed`, so it is refused.
- `mark-failed`: a `needs_review` voice becomes `failed`; the charge is kept (refund separately
  if the customer should get it back).

It never calls the provider. Exit 0 done, 1 nothing changed (already done), 2 refused."""

import argparse
import sys
from collections.abc import Sequence

from sqlalchemy import Engine, create_engine, select
from sqlalchemy.pool import NullPool

from ..core.config import Settings
from ..wallet import ledger
from ..wallet.models import LedgerEntry
from .models import CLONING, FAILED, NEEDS_REVIEW, READY
from .service import finish, voices

_entries = LedgerEntry.__table__

REFUNDED = (
    "We could not confirm this voice was made. The {price} credits were returned. "
    "Please make the voice again."
)
FAILED_BY_STAFF = "We could not make this voice. Contact support about the credits."


def _refunded(engine: Engine, voice_id: str) -> bool:
    with engine.connect() as conn:
        return (
            conn.execute(
                select(_entries.c.id).where(
                    _entries.c.kind == "clone_return",
                    _entries.c.ref_type == ledger.CLONED_VOICE,
                    _entries.c.ref_id == voice_id,
                )
            ).first()
            is not None
        )


def _status(engine: Engine, voice_id: str) -> str | None:
    with engine.connect() as conn:
        return conn.execute(select(voices.c.status).where(voices.c.id == voice_id)).scalar()


def list_review(engine: Engine) -> list[dict]:
    with engine.connect() as conn:
        rows = conn.execute(
            select(voices)
            .where(voices.c.status.in_((NEEDS_REVIEW, CLONING)))
            .order_by(voices.c.created_at)
        ).all()
    return [dict(r._mapping) for r in rows]


def refund(engine: Engine, voice_id: str, price: int) -> tuple[int, str]:
    status = _status(engine, voice_id)
    if status is None:
        return 2, "No voice with that id."
    if _refunded(engine, voice_id):
        return 1, "Already refunded; nothing written."
    if status not in (NEEDS_REVIEW, FAILED):
        return 2, f"Refused: the voice is {status}; only needs_review or failed can be refunded."
    # Compare-and-set from the status just read, with the return in the same transaction. The
    # ledger's UNIQUE (kind, ref) keeps a racing second refund from paying twice.
    if not finish(
        engine,
        voice_id,
        FAILED,
        from_status=status,
        refund=True,
        idempotency_key=None,
        failure_reason=REFUNDED.format(price=price),
    ):
        return 1, "The voice changed meanwhile; nothing written. Run the command again."
    return 0, f"Refunded {price} credits; the voice is now failed."


def mark_ready(engine: Engine, voice_id: str, provider_voice_id: str) -> tuple[int, str]:
    if not provider_voice_id.strip():
        return 2, "Refused: --voice-id is empty."
    if not finish(
        engine,
        voice_id,
        READY,
        from_status=NEEDS_REVIEW,
        provider_voice_id=provider_voice_id.strip(),
        failure_reason=None,
    ):
        return 2, "Refused: only a needs_review voice can be marked ready."
    return 0, "The voice is now ready."


def mark_failed(engine: Engine, voice_id: str) -> tuple[int, str]:
    if not finish(
        engine,
        voice_id,
        FAILED,
        from_status=NEEDS_REVIEW,
        idempotency_key=None,
        failure_reason=FAILED_BY_STAFF,
    ):
        return 2, "Refused: only a needs_review voice can be marked failed."
    return 0, "The voice is now failed; the charge is kept."


def main(argv: Sequence[str] | None = None, *, settings: Settings | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.my_voices.staff")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="voices needing review")
    for name in ("refund", "mark-failed"):
        sub.add_parser(name).add_argument("voice_id")
    ready = sub.add_parser("mark-ready")
    ready.add_argument("voice_id")
    ready.add_argument("--voice-id", dest="provider_voice_id", required=True)
    args = parser.parse_args(argv)
    settings = settings or Settings()
    engine = create_engine(settings.database_url, poolclass=NullPool)
    try:
        if args.command == "list":
            found = list_review(engine)
            for v in found:
                state = "refunded" if _refunded(engine, v["id"]) else "charged"
                print(
                    f"{v['id']}  {v['status']}  user={v['user_id']}  "
                    f"req_id={v.get('provider_request_id') or '-'}  "
                    f"voice_id={v['provider_voice_id'] or '-'}  "
                    f"preview_tries={v.get('preview_recovery_attempts', 0)}  {state}  "
                    f"created={v['created_at'].isoformat(timespec='seconds')}"
                )
            print(f"{len(found)} voice(s) need review.")
            return 0
        if args.command == "refund":
            code, message = refund(engine, args.voice_id, settings.clone_price_credits)
        elif args.command == "mark-ready":
            code, message = mark_ready(engine, args.voice_id, args.provider_voice_id)
        else:
            code, message = mark_failed(engine, args.voice_id)
    finally:
        engine.dispose()
    print(message, file=sys.stderr if code else sys.stdout)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
