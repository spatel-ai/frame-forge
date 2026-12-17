"""Development-only helper to prepare a local test account for voice cloning.

Verifies the account's email (`users.email_verified_at`) and grants credits
idempotently through `WalletStore.grant` (recording a proper `grant` ledger
entry). Refuses to run unless `AVATAR_ENV=development`.

Usage (from `backend/`):
    python scripts/prepare_test_account.py
    python scripts/prepare_test_account.py --email user@example.com --credits 1000
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import create_engine, select, update
from sqlalchemy.pool import NullPool

_BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

from app.auth.models import User  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.wallet.ledger import LedgerConflict, WalletStore  # noqa: E402

DEFAULT_DEV_CREDITS = 1000
DEFAULT_REF_PREFIX = "dev-voice-cloning-setup"


def _resolve_user(engine, email: str | None) -> dict:
    with engine.connect() as conn:
        if email is not None:
            normalized = email.strip().lower()
            row = conn.execute(
                select(User.id, User.email, User.email_verified_at).where(User.email == normalized)
            ).first()
            if row is None:
                raise SystemExit(f"No user found with email {normalized!r}.")
            return dict(row._mapping)

        rows = conn.execute(select(User.id, User.email, User.email_verified_at)).all()
        if not rows:
            raise SystemExit("No users found in the database. Register an account first.")
        if len(rows) > 1:
            emails = ", ".join(r.email for r in rows)
            raise SystemExit(f"Multiple users found ({emails}); pass --email to select one.")
        return dict(rows[0]._mapping)


def main(argv: list[str] | None = None) -> int:
    settings = Settings()
    if settings.environment != "development":
        print(
            f"Refusing to run outside development (AVATAR_ENV={settings.environment!r}).",
            file=sys.stderr,
        )
        return 2

    parser = argparse.ArgumentParser(
        description="Verify a local dev test account's email and grant voice-cloning credits."
    )
    parser.add_argument(
        "--email",
        default=None,
        help="Account email (optional when only one user exists in the local database).",
    )
    parser.add_argument(
        "--credits",
        type=int,
        default=DEFAULT_DEV_CREDITS,
        help=(
            f"Credits to grant once (default: {DEFAULT_DEV_CREDITS}; "
            f"clone cost is {settings.clone_price_credits})."
        ),
    )
    args = parser.parse_args(argv)

    if args.credits <= 0:
        print("Credits must be a positive integer.", file=sys.stderr)
        return 2

    engine = create_engine(settings.database_url, poolclass=NullPool)
    try:
        user = _resolve_user(engine, args.email)
        user_id: str = user["id"]

        verified_now = False
        if user["email_verified_at"] is None:
            now = datetime.now(timezone.utc)
            with engine.begin() as conn:
                conn.execute(
                    update(User)
                    .where(User.id == user_id, User.email_verified_at.is_(None))
                    .values(email_verified_at=now)
                )
            verified_now = True

        wallet_store = WalletStore(engine)
        before = wallet_store.get_wallet(user_id)
        shortfall = args.credits - before.available_credits
        ref_id = f"{DEFAULT_REF_PREFIX}:{user_id}"
        grant_status = f"already_at_or_above_target ({before.available_credits})"
        if shortfall > 0:
            if before.balance_credits > 0:
                ref_id = (
                    f"{DEFAULT_REF_PREFIX}:topup:{user_id}:"
                    f"{before.balance_credits}-to-{before.balance_credits + shortfall}"
                )
            try:
                entry = wallet_store.grant(
                    user_id,
                    shortfall,
                    ref_id=ref_id,
                    created_by="dev_script:prepare_test_account",
                )
                if entry.balance_after != before.balance_credits:
                    grant_status = f"granted +{shortfall}"
                else:
                    grant_status = "already_granted"
            except LedgerConflict:
                grant_status = "already_granted (different amount previously recorded)"

        after = wallet_store.get_wallet(user_id)
        refreshed = _resolve_user(engine, user["email"])

        print(f"Account: {refreshed['email']} (id={user_id})")
        print(
            f"Email verified: {refreshed['email_verified_at'] is not None} "
            f"(verified_at={refreshed['email_verified_at']}, updated={verified_now})"
        )
        print(
            f"Wallet: balance={after.balance_credits}, reserved={after.reserved_credits}, "
            f"available={after.available_credits} ({grant_status}, ref_id={ref_id})"
        )
        print(
            f"Requirements: clone={settings.clone_price_credits} credits "
            f"(max {settings.max_cloned_voices}), tts_voice={settings.voice_price_credits} credits"
        )
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
