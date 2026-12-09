from __future__ import annotations

import hashlib
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Annotated
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from joserfc import jwk, jwt
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.auth import FLOW_COOKIE, SESSION_COOKIE, router
from app.config import Settings
from app.db.models import AuthSession, Identity, OIDCLoginFlow, User
from app.security.principal import RequestPrincipal, get_request_principal

ISSUER = "http://127.0.0.1:8080/realms/imggen"
CLIENT_ID = "imggen-web"


@pytest.fixture
def oidc_client() -> Iterator[tuple[TestClient, sessionmaker, dict[str, str]]]:
    from app.db.base import Base

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    tables = [User.__table__, Identity.__table__, AuthSession.__table__, OIDCLoginFlow.__table__]
    Base.metadata.create_all(engine, tables=tables)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    signing_key = jwk.generate_key("RSA", 2048, parameters={"kid": "test-key"})
    token_config = {"nonce": "", "subject": "alice-sub", "bad_nonce": ""}

    def provider(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/.well-known/openid-configuration"):
            return httpx.Response(
                200,
                json={
                    "issuer": ISSUER,
                    "authorization_endpoint": f"{ISSUER}/protocol/openid-connect/auth",
                    "token_endpoint": f"{ISSUER}/protocol/openid-connect/token",
                    "jwks_uri": f"{ISSUER}/protocol/openid-connect/certs",
                },
            )
        if request.url.path.endswith("/certs"):
            return httpx.Response(200, json={"keys": [signing_key.as_dict(private=False)]})
        if request.url.path.endswith("/token"):
            claims = {
                "iss": ISSUER,
                "sub": token_config["subject"],
                "aud": CLIENT_ID,
                "iat": int(time.time()),
                "exp": int(time.time()) + 300,
                "nonce": token_config["bad_nonce"] or token_config["nonce"],
                "name": "Alice Example",
                "preferred_username": "alice",
                "email": "alice@example.test",
                "email_verified": True,
            }
            token = jwt.encode(
                {"alg": "RS256", "kid": "test-key"},
                claims,
                signing_key,
                algorithms=["RS256"],
            )
            return httpx.Response(200, json={"id_token": token, "access_token": "not-persisted"})
        return httpx.Response(404)

    app = FastAPI()
    app.state.settings = Settings(
        _env_file=None,
        auth_mode="oidc",
        p0_database_url="postgresql+psycopg://test:test@localhost/test",
        oidc_issuer=ISSUER,
        oidc_client_id=CLIENT_ID,
        oidc_redirect_uri="http://127.0.0.1:4173/auth/callback",
        web_base_url="http://127.0.0.1:4173",
        oidc_session_ttl_seconds=3600,
    )
    app.state.db_session_factory = factory
    app.state.oidc_http = httpx.AsyncClient(transport=httpx.MockTransport(provider))
    app.include_router(router)

    @app.post("/protected")
    def protected(
        principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
    ) -> dict[str, str]:
        return {"user_id": principal.user_id}

    with TestClient(app, follow_redirects=False) as client:
        try:
            yield client, factory, token_config
        finally:
            engine.dispose()


def test_login_callback_session_csrf_logout_and_replay(oidc_client) -> None:
    client, factory, token_config = oidc_client
    login = client.get("/auth/login", params={"next": "/assets?auth=oidc"})

    assert login.status_code == 302
    assert "HttpOnly" in login.headers["set-cookie"]
    assert "SameSite=lax" in login.headers["set-cookie"]
    authorization = parse_qs(urlsplit(login.headers["location"]).query)
    assert authorization["code_challenge_method"] == ["S256"]
    assert authorization["response_type"] == ["code"]
    assert authorization["client_id"] == [CLIENT_ID]
    state = authorization["state"][0]
    with factory() as session:
        flow = session.execute(select(OIDCLoginFlow)).scalar_one()
        assert flow.state_hash == hashlib.sha256(state.encode()).hexdigest()
        assert flow.state_hash != state
        assert flow.browser_binding_hash != client.cookies.get(FLOW_COOKIE)
        token_config["nonce"] = flow.nonce

    callback = client.get("/auth/callback", params={"code": "one-time-code", "state": state})
    assert callback.status_code == 303
    assert callback.headers["location"] == "http://127.0.0.1:4173/assets?auth=oidc"
    assert "HttpOnly" in callback.headers["set-cookie"]
    assert "SameSite=lax" in callback.headers["set-cookie"]
    session_cookie = client.cookies.get(SESSION_COOKIE)
    assert session_cookie

    with factory() as session:
        auth_session = session.execute(select(AuthSession)).scalar_one()
        assert auth_session.token_hash == hashlib.sha256(session_cookie.encode()).hexdigest()
        assert auth_session.token_hash != session_cookie
        assert session.execute(select(OIDCLoginFlow)).scalars().all() == []
        assert session.execute(select(func.count()).select_from(Identity)).scalar_one() == 1
        assert session.execute(select(func.count()).select_from(User)).scalar_one() == 1

    current = client.get("/auth/session")
    assert current.status_code == 200
    assert current.json()["authenticated"] is True
    assert current.json()["user"]["display_name"] == "Alice Example"
    csrf = current.json()["csrf_token"]
    assert client.post("/protected").status_code == 403
    assert client.post("/protected", headers={"X-CSRF-Token": "wrong"}).status_code == 403
    assert (
        client.post("/protected", headers={"X-CSRF-Token": csrf})
        .json()["user_id"]
        .startswith("usr_")
    )

    logout = client.post("/auth/logout", headers={"X-CSRF-Token": csrf})
    assert logout.status_code == 204
    assert client.get("/auth/session").json() == {"authenticated": False, "user": None}
    assert client.post("/protected").status_code == 401
    replay = client.get("/auth/callback", params={"code": "replay", "state": state})
    assert replay.status_code == 400


def test_login_account_switch_requests_provider_reauthentication(oidc_client) -> None:
    client, _, _ = oidc_client

    regular_login = client.get("/auth/login")
    regular_params = parse_qs(urlsplit(regular_login.headers["location"]).query)
    assert "prompt" not in regular_params

    switch_login = client.get("/auth/login", params={"switch_account": "true"})
    switch_params = parse_qs(urlsplit(switch_login.headers["location"]).query)
    assert switch_params["prompt"] == ["login"]


@pytest.mark.parametrize(
    "next_path", ["https://evil.example/", "//evil.example/", r"/\\evil", "/ok#fragment"]
)
def test_login_rejects_external_or_ambiguous_return_paths(oidc_client, next_path: str) -> None:
    client, _, _ = oidc_client
    assert client.get("/auth/login", params={"next": next_path}).status_code == 400


def test_callback_rejects_state_without_matching_browser_binding(oidc_client) -> None:
    client, _, _ = oidc_client
    login = client.get("/auth/login")
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    other = TestClient(client.app, follow_redirects=False)
    response = other.get("/auth/callback", params={"code": "code", "state": state})
    assert response.status_code == 400
    other.close()


def test_callback_rejects_nonce_mismatch_without_creating_session(oidc_client) -> None:
    client, factory, token_config = oidc_client
    login = client.get("/auth/login")
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    with factory() as session:
        flow = session.execute(select(OIDCLoginFlow)).scalar_one()
        token_config["nonce"] = flow.nonce
    token_config["bad_nonce"] = "incorrect-nonce"

    callback = client.get("/auth/callback", params={"code": "code", "state": state})

    assert callback.status_code == 400
    assert client.get("/auth/session").json() == {"authenticated": False, "user": None}
    with factory() as session:
        assert session.execute(select(func.count()).select_from(AuthSession)).scalar_one() == 0


def test_identity_is_not_automatically_linked_by_email(oidc_client) -> None:
    client, factory, token_config = oidc_client
    with factory() as session:
        existing_user = User(display_name="Existing account")
        session.add(existing_user)
        session.flush()
        session.add(
            Identity(
                user_id=existing_user.id,
                issuer=ISSUER,
                subject="different-subject",
                email="alice@example.test",
                email_verified=True,
            )
        )
        session.commit()

    token_config["subject"] = "alice-sub"
    login = client.get("/auth/login")
    state = parse_qs(urlsplit(login.headers["location"]).query)["state"][0]
    with factory() as session:
        flow = session.execute(select(OIDCLoginFlow)).scalar_one()
        token_config["nonce"] = flow.nonce
    assert client.get("/auth/callback", params={"code": "code", "state": state}).status_code == 303
    with factory() as session:
        assert session.execute(select(func.count()).select_from(User)).scalar_one() == 2
        identities = session.execute(select(Identity)).scalars().all()
        assert len({identity.user_id for identity in identities}) == 2


def test_expired_browser_session_is_removed_and_rejected(oidc_client) -> None:
    client, factory, _ = oidc_client
    token = "expired-session-cookie"
    with factory() as session:
        user = User(display_name="Expired")
        session.add(user)
        session.flush()
        session.add(
            AuthSession(
                user_id=user.id,
                token_hash=hashlib.sha256(token.encode()).hexdigest(),
                csrf_token="expired-csrf",
                expires_at=datetime.now(UTC) - timedelta(seconds=1),
            )
        )
        session.commit()
    client.cookies.set(SESSION_COOKIE, token)

    response = client.get("/auth/session")

    assert response.json() == {"authenticated": False, "user": None}
    assert client.post("/protected", headers={"X-CSRF-Token": "expired-csrf"}).status_code == 401
    with factory() as session:
        assert session.execute(select(func.count()).select_from(AuthSession)).scalar_one() == 0
