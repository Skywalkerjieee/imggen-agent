"""OIDC Authorization Code + PKCE endpoints for the same-origin BFF."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from urllib.parse import urlencode, urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from joserfc import jwk, jwt
from joserfc.errors import JoseError
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import AuthSession, Identity, OIDCLoginFlow, User
from app.security.principal import RequestPrincipal, get_request_principal

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["authentication"])
FLOW_COOKIE = "imggen_oidc_flow"
SESSION_COOKIE = "imggen_session"
FLOW_TTL_SECONDS = 600


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _safe_return_to(value: str) -> str:
    parsed = urlsplit(value)
    if (
        not value.startswith("/")
        or value.startswith("//")
        or "\\" in value
        or parsed.scheme
        or parsed.netloc
        or parsed.fragment
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise HTTPException(status_code=400, detail="Invalid return path")
    return value


def _same_origin_endpoint(value: Any, issuer: str) -> str:
    if not isinstance(value, str):
        raise TypeError("Invalid OIDC endpoint")
    endpoint = urlsplit(value)
    trusted = urlsplit(issuer)
    if (
        endpoint.scheme not in {"http", "https"}
        or endpoint.scheme != trusted.scheme
        or endpoint.hostname != trusted.hostname
        or endpoint.port != trusted.port
        or not endpoint.path.startswith("/")
        or endpoint.username
        or endpoint.password
        or endpoint.fragment
    ):
        raise ValueError("Invalid OIDC endpoint")
    return value


async def _discovery(request: Request) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    issuer = settings.oidc_issuer.rstrip("/")
    try:
        response = await request.app.state.oidc_http.get(
            f"{issuer}/.well-known/openid-configuration"
        )
        response.raise_for_status()
        data = response.json()
        discovered_issuer = data.get("issuer") if isinstance(data, dict) else None
        if not isinstance(discovered_issuer, str) or discovered_issuer.rstrip("/") != issuer:
            raise ValueError("Issuer mismatch")
        for field in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            data[field] = _same_origin_endpoint(data.get(field), issuer)
        return data
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        logger.warning("OIDC provider metadata is unavailable or invalid")
        raise HTTPException(status_code=503, detail="Login provider is unavailable") from None


def _cookie_options(settings: Settings, *, max_age: int) -> dict[str, Any]:
    return {
        "httponly": True,
        "secure": settings.oidc_cookie_secure,
        "samesite": "lax",
        "path": "/",
        "max_age": max_age,
    }


def _clear_cookie(response: Response, key: str, settings: Settings) -> None:
    response.delete_cookie(
        key,
        path="/",
        secure=settings.oidc_cookie_secure,
        httponly=True,
        samesite="lax",
    )


@router.get("/login")
async def login(
    request: Request,
    next: str = Query(default="/"),
    switch_account: bool = Query(default=False),
) -> Response:
    settings: Settings = request.app.state.settings
    return_to = _safe_return_to(next)
    provider = await _discovery(request)
    state = secrets.token_urlsafe(32)
    nonce = secrets.token_urlsafe(32)
    browser_binding = secrets.token_urlsafe(32)
    code_verifier = secrets.token_urlsafe(48)
    now = datetime.now(UTC)
    with request.app.state.db_session_factory() as session:
        session.execute(delete(OIDCLoginFlow).where(OIDCLoginFlow.expires_at <= now))
        session.add(
            OIDCLoginFlow(
                state_hash=_sha256(state),
                browser_binding_hash=_sha256(browser_binding),
                nonce=nonce,
                code_verifier=code_verifier,
                return_to=return_to,
                expires_at=now + timedelta(seconds=FLOW_TTL_SECONDS),
            )
        )
        session.commit()

    code_challenge = base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode()).digest())
    encoded_challenge = code_challenge.rstrip(b"=").decode("ascii")
    authorization_params = {
        "client_id": settings.oidc_client_id,
        "redirect_uri": settings.oidc_redirect_uri,
        "response_type": "code",
        "scope": "openid profile email",
        "state": state,
        "nonce": nonce,
        "code_challenge": encoded_challenge,
        "code_challenge_method": "S256",
    }
    if switch_account:
        authorization_params["prompt"] = "login"
    query = urlencode(authorization_params)
    response = RedirectResponse(f"{provider['authorization_endpoint']}?{query}", status_code=302)
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(
        FLOW_COOKIE, browser_binding, **_cookie_options(settings, max_age=FLOW_TTL_SECONDS)
    )
    return response


def _validate_id_token(
    raw_token: str,
    jwks: Any,
    *,
    issuer: str,
    client_id: str,
    nonce: str,
) -> dict[str, Any]:
    if not isinstance(jwks, dict) or not isinstance(jwks.get("keys"), list):
        raise TypeError("Invalid signing keys")
    header_part = raw_token.split(".", 1)[0]
    header = json.loads(base64.urlsafe_b64decode(header_part + "=" * (-len(header_part) % 4)))
    if (
        not isinstance(header, dict)
        or header.get("alg") != "RS256"
        or not isinstance(header.get("kid"), str)
    ):
        raise ValueError("Invalid signing algorithm")
    matching = [
        key
        for key in jwks["keys"]
        if isinstance(key, dict) and key.get("kid") == header["kid"] and key.get("kty") == "RSA"
    ]
    if len(matching) != 1:
        raise ValueError("Signing key was not found")
    token = jwt.decode(
        raw_token,
        jwk.KeySet.import_key_set({"keys": matching}),
        algorithms=["RS256"],
    )
    claims = token.claims
    now = datetime.now(UTC).timestamp()
    exp = claims.get("exp")
    issued_at = claims.get("iat")
    not_before = claims.get("nbf")
    audience = claims.get("aud")
    audiences = [audience] if isinstance(audience, str) else audience
    if (
        claims.get("iss") != issuer
        or not isinstance(claims.get("sub"), str)
        or not claims["sub"]
        or not isinstance(audiences, list)
        or client_id not in audiences
        or ((len(audiences) > 1 or "azp" in claims) and claims.get("azp") != client_id)
        or not isinstance(exp, (int, float))
        or exp <= now
        or not isinstance(issued_at, (int, float))
        or issued_at > now + 60
        or (
            not_before is not None
            and (not isinstance(not_before, (int, float)) or not_before > now)
        )
        or not isinstance(claims.get("nonce"), str)
        or not hmac.compare_digest(claims["nonce"], nonce)
    ):
        raise ValueError("Invalid ID token claims")
    return claims


def _identity_user(session: Session, issuer: str, claims: dict[str, Any]) -> User:
    subject = claims["sub"]
    identity = session.execute(
        select(Identity).where(Identity.issuer == issuer, Identity.subject == subject)
    ).scalar_one_or_none()
    email = claims.get("email") if isinstance(claims.get("email"), str) else None
    email_verified = claims.get("email_verified") is True
    display_name = next(
        (
            claims[key]
            for key in ("name", "preferred_username")
            if isinstance(claims.get(key), str) and claims[key].strip()
        ),
        email.split("@", 1)[0] if email else "User",
    )
    if identity is None:
        user = User(display_name=display_name)
        session.add(user)
        session.flush()
        identity = Identity(
            user_id=user.id,
            issuer=issuer,
            subject=subject,
            email=email,
            email_verified=email_verified,
        )
        session.add(identity)
        try:
            session.flush()
        except IntegrityError:
            session.rollback()
            identity = session.execute(
                select(Identity).where(Identity.issuer == issuer, Identity.subject == subject)
            ).scalar_one_or_none()
            if identity is None:
                raise HTTPException(
                    status_code=503, detail="Login could not be completed"
                ) from None
            user = session.get(User, identity.user_id)
            if user is None:
                raise HTTPException(
                    status_code=503, detail="Login could not be completed"
                ) from None
    else:
        user = session.get(User, identity.user_id)
        if user is None:
            raise HTTPException(status_code=403, detail="Account is unavailable")
        identity.email = email
        identity.email_verified = email_verified
        user.display_name = display_name
    if user.status != "active":
        raise HTTPException(status_code=403, detail="Account is unavailable")
    return user


@router.get("/callback")
async def callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
) -> Response:
    settings: Settings = request.app.state.settings
    binding = request.cookies.get(FLOW_COOKIE)
    now = datetime.now(UTC)
    flow_data: dict[str, str] | None = None
    if state and binding:
        with request.app.state.db_session_factory() as session:
            flow = (
                session.execute(
                    delete(OIDCLoginFlow)
                    .where(
                        OIDCLoginFlow.state_hash == _sha256(state),
                        OIDCLoginFlow.browser_binding_hash == _sha256(binding),
                        OIDCLoginFlow.expires_at > now,
                    )
                    .returning(
                        OIDCLoginFlow.nonce,
                        OIDCLoginFlow.code_verifier,
                        OIDCLoginFlow.return_to,
                    )
                )
                .mappings()
                .one_or_none()
            )
            if flow is not None:
                flow_data = dict(flow)
                session.commit()

    if flow_data is None or not code or error:
        response = Response("Login could not be completed.", status_code=400)
        _clear_cookie(response, FLOW_COOKIE, settings)
        return response

    try:
        provider = await _discovery(request)
        token_response = await request.app.state.oidc_http.post(
            provider["token_endpoint"],
            data={
                "grant_type": "authorization_code",
                "client_id": settings.oidc_client_id,
                "code": code,
                "redirect_uri": settings.oidc_redirect_uri,
                "code_verifier": flow_data["code_verifier"],
            },
            headers={"Accept": "application/json"},
        )
        token_response.raise_for_status()
        token_payload = token_response.json()
        raw_id_token = token_payload.get("id_token") if isinstance(token_payload, dict) else None
        if not isinstance(raw_id_token, str):
            raise TypeError("Missing ID token")
        keys_response = await request.app.state.oidc_http.get(provider["jwks_uri"])
        keys_response.raise_for_status()
        claims = _validate_id_token(
            raw_id_token,
            keys_response.json(),
            issuer=settings.oidc_issuer.rstrip("/"),
            client_id=settings.oidc_client_id,
            nonce=flow_data["nonce"],
        )
    except (
        httpx.HTTPError,
        JoseError,
        ValueError,
        TypeError,
        KeyError,
        json.JSONDecodeError,
        UnicodeDecodeError,
        binascii.Error,
    ) as exc:
        logger.warning("OIDC callback validation failed: %s", type(exc).__name__)
        response = Response("Login could not be completed.", status_code=400)
        _clear_cookie(response, FLOW_COOKIE, settings)
        return response

    session_token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(32)
    with request.app.state.db_session_factory() as session:
        user = _identity_user(session, settings.oidc_issuer.rstrip("/"), claims)
        session.add(
            AuthSession(
                user_id=user.id,
                token_hash=_sha256(session_token),
                csrf_token=csrf_token,
                expires_at=datetime.now(UTC) + timedelta(seconds=settings.oidc_session_ttl_seconds),
            )
        )
        session.commit()

    response = RedirectResponse(
        f"{settings.web_base_url.rstrip('/')}{flow_data['return_to']}", status_code=303
    )
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(
        SESSION_COOKIE,
        session_token,
        **_cookie_options(settings, max_age=settings.oidc_session_ttl_seconds),
    )
    _clear_cookie(response, FLOW_COOKIE, settings)
    return response


@router.get("/session")
def current_session(request: Request, response: Response) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return {"authenticated": False, "user": None}
    with request.app.state.db_session_factory() as session:
        record = session.execute(
            select(AuthSession, User)
            .join(User, User.id == AuthSession.user_id)
            .where(AuthSession.token_hash == _sha256(token))
        ).one_or_none()
        if record is None:
            return {"authenticated": False, "user": None}
        auth_session, user = record
        expires_at = auth_session.expires_at.replace(tzinfo=auth_session.expires_at.tzinfo or UTC)
        if user.status != "active" or expires_at <= datetime.now(UTC):
            session.delete(auth_session)
            session.commit()
            _clear_cookie(response, SESSION_COOKIE, request.app.state.settings)
            return {"authenticated": False, "user": None}
        identity = (
            session.execute(select(Identity).where(Identity.user_id == user.id)).scalars().first()
        )
        return {
            "authenticated": True,
            "user": {
                "id": f"usr_{user.id.hex}",
                "display_name": user.display_name or "User",
                "email": identity.email if identity and identity.email else "",
                "roles": ["user"],
            },
            "csrf_token": auth_session.csrf_token,
        }


@router.post("/logout", status_code=204)
def logout(
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
) -> Response:
    del principal
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        with request.app.state.db_session_factory() as session:
            session.execute(delete(AuthSession).where(AuthSession.token_hash == _sha256(token)))
            session.commit()
    response = Response(status_code=204)
    _clear_cookie(response, SESSION_COOKIE, request.app.state.settings)
    return response
