"""M5.7 ledger kinds `clone_charge` and `clone_return` (T-591; D-079; backend rules 1, 2, 9).
Repeat cases: the same reference writes once; another amount or a return with no charge is a
conflict. Free: database only."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from app.wallet import ledger


@pytest.fixture
def engine(database_url):
    engine = create_engine(database_url, poolclass=NullPool)
    yield engine
    engine.dispose()


def test_clone_charge_and_return_count_once(engine, seed_user, database_url):
    user = seed_user(database_url)
    with engine.begin() as conn:
        ledger.grant(conn, user, 500, "g1", None)
    with engine.begin() as conn:
        first = ledger.clone_charge(conn, user, "v1", 150)
        again = ledger.clone_charge(conn, user, "v1", 150)
    assert first == again
    assert (first.kind, first.credits, first.ref_type, first.ref_id) == (
        "clone_charge",
        -150,
        "cloned_voice",
        "v1",
    )
    assert first.job_id is None
    with engine.begin() as conn, pytest.raises(ledger.LedgerConflict):
        ledger.clone_charge(conn, user, "v1", 100)
    with engine.begin() as conn:
        back = ledger.clone_return(conn, user, "v1")
        assert ledger.clone_return(conn, user, "v1") == back
    assert back.credits == 150
    assert ledger.get_wallet(engine, user).available_credits == 500
    with engine.connect() as conn:
        assert ledger.invariant_holds(conn, user)


def test_clone_return_without_a_charge_and_short_wallet(engine, seed_user, database_url):
    user = seed_user(database_url)
    with engine.begin() as conn, pytest.raises(ledger.LedgerConflict):
        ledger.clone_return(conn, user, "nope")
    with engine.begin() as conn, pytest.raises(ledger.InsufficientCredits):
        ledger.clone_charge(conn, user, "v2", 150)
    assert ledger.get_wallet(engine, user).balance_credits == 0
