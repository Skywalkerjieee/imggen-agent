import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select

from app.config import Settings
from app.db.models import AuthSession, User

LOCAL_USER_ID = "local-user"
_bearer = HTTPBearer(auto_error=False)


@dataclass(frozen=True, slots=True)
class RequestPrincipal:
    user_id: str
    roles: frozenset[str] = frozenset()
    auth_mode: str = "disabled"


def get_request_principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)] = None,
) -> RequestPrincipal:
    settings: Settings = request.app.state.settings
    if settings.auth_mode == "disabled":
        return RequestPrincipal(user_id=settings.local_user_id or LOCAL_USER_ID)

    if settings.auth_mode == "oidc":
        token = request.cookies.get("imggen_session")
        if not token:
            raise HTTPException(status_code=401, detail="Authentication required")
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        factory = request.app.state.db_session_factory
        with factory() as session:
            record = session.execute(
                select(AuthSession, User)
                .join(User, User.id == AuthSession.user_id)
                .where(AuthSession.token_hash == token_hash)
            ).one_or_none()
            if record is None:
                raise HTTPException(status_code=401, detail="Authentication required")
            auth_session, user = record
            expires_at = auth_session.expires_at
            if expires_at.tzinfo is None:
                expires_at = expires_at.replace(tzinfo=UTC)
            if user.status != "active" or expires_at <= datetime.now(UTC):
                raise HTTPException(status_code=401, detail="Authentication required")

            if request.method.upper() not in {"GET", "HEAD", "OPTIONS"}:
                supplied = request.headers.get("x-csrf-token", "")
                if not supplied or not hmac.compare_digest(supplied, auth_session.csrf_token):
                    raise HTTPException(status_code=403, detail="CSRF validation failed")
            user_id = f"usr_{user.id.hex}"
        return RequestPrincipal(user_id=user_id, roles=frozenset({"user"}), auth_mode="oidc")

    if credentials is None or credentials.scheme.casefold() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user_id = settings.api_key_users.get(credentials.credentials)
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return RequestPrincipal(user_id=user_id, auth_mode="api_key")
