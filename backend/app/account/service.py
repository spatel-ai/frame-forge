"""Reading and saving the account credit (D-085). Only the caller's own row is touched."""

from sqlalchemy import Engine, select, update

from ..auth.models import User

NAME_MAX = 40
TAGLINE_MAX = 60


def get_credit(engine: Engine, user_id: str) -> dict[str, str | None]:
    with engine.connect() as conn:
        row = conn.execute(
            select(User.credit_name, User.credit_phone, User.credit_tagline).where(
                User.id == user_id
            )
        ).one()
    return {"name": row.credit_name, "phone": row.credit_phone, "tagline": row.credit_tagline}


def save_credit(
    engine: Engine, user_id: str, name: str | None, phone: str | None, tagline: str | None
) -> dict[str, str | None]:
    if name is None:  # no credit: phone and tagline mean nothing alone
        phone = tagline = None
    with engine.begin() as conn:
        conn.execute(
            update(User)
            .where(User.id == user_id)
            .values(credit_name=name, credit_phone=phone, credit_tagline=tagline)
        )
    return {"name": name, "phone": phone, "tagline": tagline}
