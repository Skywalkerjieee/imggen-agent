"""Encrypted, owner-scoped LLM provider settings."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db.identity import database_user_id
from app.db.models import UserLLMSettings


@dataclass(frozen=True, slots=True)
class LLMProviderProfile:
    id: str
    name: str
    base_url: str
    model: str
    api_key: str


def _key_file_path(settings: Settings) -> Path:
    path = settings.llm_settings_key_file
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[2] / path
    return path


def _fernet(settings: Settings, *, create: bool) -> Fernet:
    configured_key = settings.llm_settings_encryption_key
    if configured_key:
        key = configured_key.encode("ascii")
    else:
        path = _key_file_path(settings)
        if create:
            path.parent.mkdir(parents=True, exist_ok=True)
            generated = Fernet.generate_key()
            try:
                descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                key = path.read_bytes().strip()
            else:
                with os.fdopen(descriptor, "wb") as key_file:
                    key_file.write(generated)
                key = generated
        else:
            try:
                key = path.read_bytes().strip()
            except FileNotFoundError:
                raise RuntimeError("LLM settings encryption key is unavailable") from None
    try:
        return Fernet(key)
    except (TypeError, ValueError):
        raise RuntimeError("LLM settings encryption key is invalid") from None


def encrypt_api_key(api_key: str, settings: Settings) -> str:
    return _fernet(settings, create=True).encrypt(api_key.encode("utf-8")).decode("ascii")


def decrypt_api_key(encrypted_api_key: str, settings: Settings) -> str:
    try:
        return _fernet(settings, create=False).decrypt(encrypted_api_key.encode("ascii")).decode(
            "utf-8"
        )
    except (InvalidToken, UnicodeDecodeError, ValueError):
        raise RuntimeError("Stored LLM API key could not be decrypted") from None


def load_user_llm_profile(
    factory: sessionmaker[Session], user_id: str | UUID, settings: Settings
) -> LLMProviderProfile | None:
    with factory() as db:
        record = db.execute(
            select(UserLLMSettings)
            .where(
                UserLLMSettings.user_id == database_user_id(str(user_id)),
                UserLLMSettings.enabled.is_(True),
            )
            .limit(1)
        ).scalar_one_or_none()
        if record is None:
            return None
        profile_id, name, base_url, model, encrypted_api_key = (
            record.id,
            record.name,
            record.base_url,
            record.model,
            record.encrypted_api_key,
        )
    if not encrypted_api_key:
        raise RuntimeError("Enabled LLM settings have no API key")
    return LLMProviderProfile(
        id=str(profile_id),
        name=name,
        base_url=base_url,
        model=model,
        api_key=decrypt_api_key(encrypted_api_key, settings),
    )


def load_user_llm_profile_by_id(
    factory: sessionmaker[Session],
    user_id: str | UUID,
    profile_id: str | UUID,
    settings: Settings,
) -> LLMProviderProfile | None:
    with factory() as db:
        record = db.execute(
            select(UserLLMSettings).where(
                UserLLMSettings.user_id == database_user_id(str(user_id)),
                UserLLMSettings.id == UUID(str(profile_id)),
            )
        ).scalar_one_or_none()
        if record is None:
            return None
        values = (record.id, record.name, record.base_url, record.model, record.encrypted_api_key)
    profile_uuid, name, base_url, model, encrypted_api_key = values
    if not encrypted_api_key:
        raise RuntimeError("LLM settings have no API key")
    return LLMProviderProfile(
        id=str(profile_uuid),
        name=name,
        base_url=base_url,
        model=model,
        api_key=decrypt_api_key(encrypted_api_key, settings),
    )


def resolve_user_llm_client(
    factory: sessionmaker[Session] | None,
    user_id: str,
    settings: Settings,
    fallback_client,
):
    if factory is None:
        return fallback_client
    profile = load_user_llm_profile(factory, user_id, settings)
    if profile is None:
        return fallback_client

    from app.llm.client import LocalLLMClient

    return LocalLLMClient(
        base_url=profile.base_url,
        api_key=profile.api_key,
        model=profile.model,
        timeout=settings.llm_timeout_seconds,
    )
