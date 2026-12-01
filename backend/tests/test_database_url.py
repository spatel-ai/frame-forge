"""DATABASE_URL from a host such as Render is pointed at the psycopg 3 driver (R-26)."""

import pytest

from app.core.config import Settings


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("postgresql://u:p@h:5432/db", "postgresql+psycopg://u:p@h:5432/db"),
        ("postgres://u:p@h/db", "postgresql+psycopg://u:p@h/db"),
        ("postgresql+psycopg://u:p@h/db", "postgresql+psycopg://u:p@h/db"),
    ],
)
def test_database_url_uses_psycopg(monkeypatch: pytest.MonkeyPatch, given: str, expected: str):
    """R-26: a hosted database URL works without hand-editing its scheme."""
    monkeypatch.setenv("DATABASE_URL", given)
    assert Settings().database_url == expected
