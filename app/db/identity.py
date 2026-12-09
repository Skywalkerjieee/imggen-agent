"""Stable mapping from authenticated provider IDs to internal database users."""

from uuid import NAMESPACE_URL, UUID, uuid5

from app.db.models import User


class AccountUnavailableError(ValueError):
    """Authenticated account exists but is disabled for product access."""


def database_user_id(external_user_id: str) -> UUID:
    raw = external_user_id
    if raw.startswith("usr_"):
        try:
            return UUID(hex=raw[4:])
        except ValueError:
            pass
    try:
        return UUID(raw)
    except ValueError:
        return uuid5(NAMESPACE_URL, f"imggen-agent:product-user:{raw}")


def ensure_database_user(db, external_user_id: str) -> UUID:
    user_id = database_user_id(external_user_id)
    user = db.get(User, user_id)
    if user is None:
        db.add(User(id=user_id, display_name=external_user_id[:160]))
        db.flush()
    elif user.status != "active":
        raise AccountUnavailableError("Account is unavailable")
    return user_id
