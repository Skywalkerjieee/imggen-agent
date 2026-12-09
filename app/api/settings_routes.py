"""Owner-scoped settings for user-provided OpenAI-compatible LLM providers."""

from __future__ import annotations

from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool, model_validator
from sqlalchemy import select

from app.db.identity import ensure_database_user
from app.db.models import UserLLMSettings
from app.db.repositories import transaction
from app.llm.client import LocalLLMClient
from app.llm.user_settings import (
    encrypt_api_key,
    load_user_llm_profile,
    load_user_llm_profile_by_id,
)
from app.security.principal import RequestPrincipal, get_request_principal

router = APIRouter(prefix="/api/settings", tags=["settings"])


class LLMSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    enabled: StrictBool = False
    base_url: str = Field(min_length=1, max_length=2048)
    model: str = Field(min_length=1, max_length=200)
    api_key: SecretStr | None = Field(default=None, max_length=2048)

    @model_validator(mode="after")
    def normalize_and_validate(self) -> LLMSettingsUpdate:
        self.name = self.name.strip()
        self.base_url = self.base_url.strip().rstrip("/")
        self.model = self.model.strip()
        parsed = urlsplit(self.base_url)
        if (
            not self.name
            or parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or parsed.path.rstrip("/").endswith("/chat/completions")
        ):
            raise ValueError("name and an absolute HTTP(S) API base URL are required")
        if not self.model:
            raise ValueError("model must not be blank")
        return self


class LLMSettingsActivation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool


def _factory(request: Request):
    factory = getattr(request.app.state, "db_session_factory", None)
    if factory is None:
        raise HTTPException(
            status_code=503,
            detail="LLM settings require P0_DATABASE_URL and an upgraded database",
        )
    return factory


def _profile_payload(record: UserLLMSettings) -> dict:
    return {
        "id": str(record.id),
        "name": record.name,
        "enabled": bool(record.enabled),
        "base_url": record.base_url,
        "model": record.model,
        "api_key_configured": bool(record.encrypted_api_key),
    }


def _settings_payload(records: list[UserLLMSettings], request: Request) -> dict:
    settings = request.app.state.settings
    profiles = [_profile_payload(record) for record in records]
    active = next((profile for profile in profiles if profile["enabled"]), None)
    return {
        "profiles": profiles,
        "enabled": active is not None,
        "custom_configured": bool(profiles),
        "base_url": active["base_url"] if active else settings.llm_base_url,
        "model": active["model"] if active else settings.llm_model,
        "api_key_configured": bool(active and active["api_key_configured"]),
        "default_llm_enabled": settings.llm_enabled,
    }


def _owned_profiles(db, user_id: UUID) -> list[UserLLMSettings]:
    return list(
        db.execute(
            select(UserLLMSettings)
            .where(UserLLMSettings.user_id == user_id)
            .order_by(UserLLMSettings.created_at, UserLLMSettings.id)
        ).scalars()
    )


def _owned_profile(db, user_id: UUID, profile_id: UUID) -> UserLLMSettings:
    record = db.execute(
        select(UserLLMSettings).where(
            UserLLMSettings.user_id == user_id,
            UserLLMSettings.id == profile_id,
        )
    ).scalar_one_or_none()
    if record is None:
        raise HTTPException(status_code=404, detail="未找到该 LLM 配置")
    return record


@router.get("/llm")
def get_llm_settings(
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
) -> dict:
    with transaction(_factory(request)) as db:
        user_id = ensure_database_user(db, principal.user_id)
        return _settings_payload(_owned_profiles(db, user_id), request)


@router.post("/llm/profiles")
def create_llm_profile(
    body: LLMSettingsUpdate,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
) -> dict:
    api_key = body.api_key.get_secret_value().strip() if body.api_key else ""
    if not api_key:
        raise HTTPException(status_code=422, detail="新建 LLM 配置时请填写 API Key")
    settings = request.app.state.settings
    with transaction(_factory(request)) as db:
        user_id = ensure_database_user(db, principal.user_id)
        records = _owned_profiles(db, user_id)
        if body.enabled:
            for record in records:
                record.enabled = False
            db.flush()
        db.add(
            UserLLMSettings(
                user_id=user_id,
                name=body.name,
                enabled=body.enabled,
                base_url=body.base_url,
                model=body.model,
                encrypted_api_key=encrypt_api_key(api_key, settings),
            )
        )
        db.flush()
        return _settings_payload(_owned_profiles(db, user_id), request)


@router.put("/llm/profiles/{profile_id}")
def update_llm_profile(
    profile_id: UUID,
    body: LLMSettingsUpdate,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
) -> dict:
    settings = request.app.state.settings
    api_key = body.api_key.get_secret_value().strip() if body.api_key else ""
    with transaction(_factory(request)) as db:
        user_id = ensure_database_user(db, principal.user_id)
        record = _owned_profile(db, user_id, profile_id)
        if body.enabled and not (api_key or record.encrypted_api_key):
            raise HTTPException(status_code=422, detail="启用此配置前请填写 API Key")
        if body.enabled:
            for other in _owned_profiles(db, user_id):
                if other.id != record.id:
                    other.enabled = False
            db.flush()
        record.name = body.name
        record.enabled = body.enabled
        record.base_url = body.base_url
        record.model = body.model
        if api_key:
            record.encrypted_api_key = encrypt_api_key(api_key, settings)
        db.flush()
        return _settings_payload(_owned_profiles(db, user_id), request)


@router.patch("/llm/profiles/{profile_id}/activation")
def set_llm_profile_activation(
    profile_id: UUID,
    body: LLMSettingsActivation,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
) -> dict:
    with transaction(_factory(request)) as db:
        user_id = ensure_database_user(db, principal.user_id)
        record = _owned_profile(db, user_id, profile_id)
        if body.enabled:
            for other in _owned_profiles(db, user_id):
                if other.id != record.id:
                    other.enabled = False
            db.flush()
            record.enabled = True
        else:
            record.enabled = False
        db.flush()
        return _settings_payload(_owned_profiles(db, user_id), request)


@router.delete("/llm/profiles/{profile_id}", status_code=204)
def delete_llm_profile(
    profile_id: UUID,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
) -> Response:
    with transaction(_factory(request)) as db:
        user_id = ensure_database_user(db, principal.user_id)
        db.delete(_owned_profile(db, user_id, profile_id))
    return Response(status_code=204)


@router.delete("/llm", status_code=204)
def reset_llm_settings(
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
) -> Response:
    with transaction(_factory(request)) as db:
        user_id = ensure_database_user(db, principal.user_id)
        for record in _owned_profiles(db, user_id):
            db.delete(record)
    return Response(status_code=204)


async def _test_profile(profile, request: Request) -> dict:
    client = LocalLLMClient(
        base_url=profile.base_url,
        api_key=profile.api_key,
        model=profile.model,
        timeout=min(request.app.state.settings.llm_timeout_seconds, 60),
    )
    try:
        result = await client.chat(
            [{"role": "user", "content": "Reply with OK."}],
            temperature=0,
            max_tokens=8,
        )
        choices = result.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ValueError("Provider response did not contain a completion")
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"上游 LLM 请求失败（HTTP {exc.response.status_code}）",
        ) from None
    except (httpx.TimeoutException, httpx.ConnectError):
        raise HTTPException(status_code=502, detail="无法连接上游 LLM，请检查 URL 和网络") from None
    except (httpx.HTTPError, TypeError, ValueError):
        raise HTTPException(status_code=502, detail="上游 LLM 返回无效响应") from None
    return {"ok": True, "profile_id": profile.id, "model": profile.model}


@router.post("/llm/profiles/{profile_id}/test")
async def test_llm_profile(
    profile_id: UUID,
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
) -> dict:
    profile = load_user_llm_profile_by_id(
        _factory(request), principal.user_id, profile_id, request.app.state.settings
    )
    if profile is None:
        raise HTTPException(status_code=404, detail="未找到该 LLM 配置")
    return await _test_profile(profile, request)


@router.post("/llm/test")
async def test_llm_settings(
    request: Request,
    principal: Annotated[RequestPrincipal, Depends(get_request_principal)],
) -> dict:
    profile = load_user_llm_profile(_factory(request), principal.user_id, request.app.state.settings)
    if profile is None:
        raise HTTPException(status_code=409, detail="请先启用一个自定义 LLM 配置")
    return await _test_profile(profile, request)
