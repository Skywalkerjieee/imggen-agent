from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# 以消息计，约六轮分类、十二轮规划。经验初值，调整后重跑多轮评测。
CLASSIFIER_HISTORY_LIMIT = 12
PLANNER_HISTORY_LIMIT = 24


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "imggen-agent"
    environment: str = "development"
    log_level: str = "INFO"
    dry_run: bool = True
    llm_enabled: bool = False
    classifier_history_limit: int = Field(default=CLASSIFIER_HISTORY_LIMIT, ge=1)
    planner_history_limit: int = Field(default=PLANNER_HISTORY_LIMIT, ge=1)

    auth_mode: Literal["disabled", "api_key", "oidc"] = "disabled"
    local_user_id: str = "local-user"
    api_key_users: dict[str, str] = Field(default_factory=dict, repr=False)
    oidc_issuer: str = "http://127.0.0.1:8080/realms/imggen"
    oidc_client_id: str = "imggen-web"
    oidc_redirect_uri: str = "http://127.0.0.1:4173/auth/callback"
    web_base_url: str = "http://127.0.0.1:4173"
    oidc_cookie_secure: bool = False
    oidc_session_ttl_seconds: int = Field(default=28_800, ge=300, le=2_592_000)

    llm_base_url: str = "http://127.0.0.1:11434/v1"
    llm_api_key: str = "local"
    llm_model: str = "qwen3:8b"
    llm_timeout_seconds: float = Field(default=300, gt=0)
    llm_settings_encryption_key: str | None = Field(default=None, repr=False)
    llm_settings_key_file: Path = Path('data/llm_settings.key')

    image_analysis_enabled: bool = False
    image_analysis_base_url: str = "http://127.0.0.1:11434"
    image_analysis_model: str = "qwen2.5vl:7b"
    image_analysis_timeout_seconds: float = Field(default=240, gt=0)
    image_analysis_num_ctx: int = Field(default=16_384, ge=4096)

    comfyui_base_url: str = "http://127.0.0.1:8188"
    comfyui_client_timeout_seconds: float = Field(default=300, gt=0)
    comfyui_workflow_dir: Path = Path("workflows")

    memory_backend: str = "in_memory"
    qdrant_url: str = "http://127.0.0.1:6333"
    qdrant_collection: str = "imggen_agent_memory"
    embedding_base_url: str = "http://127.0.0.1:11434"
    embedding_model: str = "nomic-embed-text"
    embedding_timeout_seconds: float = Field(default=120, gt=0)
    embedding_dimension: int = Field(default=768, gt=0)

    knowledge_backend: Literal["in_memory", "qdrant"] = "in_memory"
    knowledge_base_dir: Path = Path("knowledge_base")
    knowledge_qdrant_collection: str = "imggen_agent_knowledge"
    knowledge_chunk_size: int = Field(default=900, gt=0)
    knowledge_chunk_overlap: int = Field(default=120, ge=0)
    knowledge_retrieval_limit: int = Field(default=4, gt=0)
    knowledge_lexical_score_threshold: float = Field(default=0.2, ge=0, le=1)
    knowledge_qdrant_score_threshold: float = Field(default=0.35, ge=-1, le=1)

    checkpoint_backend: Literal["sqlite", "memory", "postgres"] = "sqlite"
    checkpoint_db_path: Path = Path("data/agent_checkpoints.sqlite")

    # P0 PostgreSQL is optional; existing local runtime does not connect unless configured.
    p0_database_url: str | None = None
    p0_redis_url: str | None = Field(default=None, repr=False)

    # P0 object storage is optional; the existing filesystem asset store remains the default.
    object_store_backend: Literal["filesystem", "s3"] = "filesystem"
    object_store_endpoint_url: str | None = None
    object_store_bucket: str = "imggen-assets"
    object_store_region: str = "us-east-1"
    object_store_access_key_id: str | None = Field(default=None, repr=False)
    object_store_secret_access_key: str | None = Field(default=None, repr=False)
    object_store_force_path_style: bool = True

    asset_root_dir: Path = Path("data/assets")
    asset_max_bytes: int = Field(default=20 * 1024 * 1024, gt=0)
    asset_retention_days: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def validate_auth_settings(self) -> "Settings":
        if not self.local_user_id.strip():
            raise ValueError("LOCAL_USER_ID must not be blank")
        if self.auth_mode == "api_key":
            if not self.api_key_users:
                raise ValueError("API_KEY_USERS must map at least one API key to a user")
            if any(
                not key.strip() or not user_id.strip()
                for key, user_id in self.api_key_users.items()
            ):
                raise ValueError("API_KEY_USERS must not contain blank keys or user IDs")
        if self.auth_mode == "oidc":
            if not self.p0_database_url:
                raise ValueError("P0_DATABASE_URL is required when AUTH_MODE=oidc")
            if not self.oidc_client_id.strip():
                raise ValueError("OIDC_CLIENT_ID must not be blank")
            issuer = urlsplit(self.oidc_issuer)
            redirect = urlsplit(self.oidc_redirect_uri)
            web = urlsplit(self.web_base_url)
            if any(not part.scheme or not part.netloc for part in (issuer, redirect, web)):
                raise ValueError("OIDC issuer, redirect URI, and web base URL must be absolute")
            if any(part.scheme not in {"http", "https"} for part in (issuer, redirect, web)):
                raise ValueError("OIDC URLs must use HTTP or HTTPS")
            if issuer.query or issuer.fragment or redirect.query or redirect.fragment:
                raise ValueError("OIDC issuer and redirect URI must not include query or fragment")
            if redirect.path != "/auth/callback":
                raise ValueError("OIDC_REDIRECT_URI path must be /auth/callback")
            if (redirect.scheme, redirect.netloc) != (web.scheme, web.netloc):
                raise ValueError("OIDC redirect URI and WEB_BASE_URL must have the same origin")
            local_hosts = {"localhost", "127.0.0.1", "::1"}
            local_http = all(
                part.scheme == "http" and part.hostname in local_hosts
                for part in (issuer, redirect, web)
            )
            if not local_http and any(part.scheme != "https" for part in (issuer, redirect, web)):
                raise ValueError("Non-local OIDC URLs must use HTTPS")
            if not local_http and not self.oidc_cookie_secure:
                raise ValueError(
                    "OIDC_COOKIE_SECURE must be enabled outside local HTTP development"
                )
        if self.checkpoint_backend == "postgres" and not self.p0_database_url:
            raise ValueError("P0_DATABASE_URL is required when CHECKPOINT_BACKEND=postgres")
        if self.p0_redis_url:
            redis_url = urlsplit(self.p0_redis_url)
            if redis_url.scheme not in {"redis", "rediss"} or not redis_url.netloc:
                raise ValueError("P0_REDIS_URL must be an absolute redis:// or rediss:// URL")
        if self.object_store_backend == "s3":
            if not self.object_store_bucket.strip():
                raise ValueError("OBJECT_STORE_BUCKET must not be blank")
            if not self.object_store_endpoint_url:
                raise ValueError(
                    "OBJECT_STORE_ENDPOINT_URL is required when OBJECT_STORE_BACKEND=s3"
                )
            endpoint = urlsplit(self.object_store_endpoint_url)
            if endpoint.scheme not in {"http", "https"} or not endpoint.netloc:
                raise ValueError("OBJECT_STORE_ENDPOINT_URL must be an absolute HTTP(S) URL")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
