"""Process-level configuration, read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .core.providers import PROVIDERS, embed_backend_for, multimodal_embed_path

PACKAGE_DIR = Path(__file__).resolve().parent
PROJECT_DIR = PACKAGE_DIR.parent
VERSION = "0.25.0"
APP_NAME = "medianKB"


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value is None:
        return default
    value = value.strip()
    return value or default


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be a number, got {raw!r}") from exc


def _env_bool(name: str, default: bool = False) -> bool:
    raw = _env(name)
    if raw is None:
        return default
    return raw.lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """Everything the service needs. Secrets stay in environment variables."""

    db_path: Path = PROJECT_DIR / "data" / "mediankb.db"
    embedder_kind: str = "hash"
    embed_provider: str | None = None
    embedding_model: str | None = None
    embed_base_url: str | None = None
    embed_api_key_env: str | None = None
    hash_dim: int = 512
    openai_base_url: str = "https://api.openai.com/v1"
    openai_api_key_env: str = "OPENAI_API_KEY"
    embed_timeout: float = 60.0
    llm_provider: str | None = None
    llm_base_url: str | None = None
    llm_model: str | None = None
    llm_api_key_env: str | None = None
    llm_timeout: float = 60.0
    max_upload_mb: float = 20.0
    max_chars: int = 360
    min_chars: int = 4
    rrf_k: int = 60
    bm25_k1: float = 1.5
    bm25_b: float = 0.75
    candidate_factor: int = 10
    candidate_cap: int = 500
    context_max_chars: int = 3000
    context_max_chunks: int = 5
    default_top_k: int = 5
    max_top_k: int = 50
    seed_demo: bool = False
    sample_docs_dir: Path = PACKAGE_DIR / "sample_docs"
    cors_origins: tuple[str, ...] = ()
    # Optional admin token. When set, every /api endpoint except /api/health
    # and /api/meta requires ``X-Admin-Token`` or ``Authorization: Bearer``.
    admin_token: str | None = None
    # Console user system (login + users + roles/permissions). Off by default
    # for the single-user local mode; turn on with MEDIANKB_AUTH_ENABLED=1.
    auth_enabled: bool = False
    # Password for the bootstrap ``admin`` account on the very first start.
    admin_password: str = "admin123"
    # v0.19: JWT access tokens + rotating refresh tokens. Set MEDIANKB_JWT_SECRET
    # in production; when empty a stable random secret is kept next to the DB.
    jwt_secret: str | None = None
    access_token_ttl_minutes: int = 30
    refresh_token_ttl_days: int = 14
    # v0.25 (F-04): only these proxy IPs may supply X-Forwarded-For / X-Real-IP.
    # Defaults to loopback (same convention as uvicorn --forwarded-allow-ips).
    trusted_proxies: tuple[str, ...] = ("127.0.0.1", "::1")
    # v0.25 (F-11): /docs, /redoc, /openapi.json. None → only when auth is disabled.
    expose_docs: bool | None = None

    def __post_init__(self) -> None:
        if self.embedder_kind not in {"hash", "openai"}:
            raise ValueError("MEDIANKB_EMBEDDER must be one of: hash, openai")
        if self.embed_provider is not None and self.embed_provider not in PROVIDERS:
            raise ValueError(f"unknown embedding provider: {self.embed_provider}")
        if self.embed_provider and PROVIDERS[self.embed_provider].embed_style == "none":
            raise ValueError(f"provider {self.embed_provider} does not provide an embedding model")
        if self.hash_dim < 16:
            raise ValueError("MEDIANKB_HASH_DIM must be at least 16")
        if self.max_upload_mb <= 0:
            raise ValueError("MEDIANKB_MAX_UPLOAD_MB must be positive")
        if self.llm_timeout <= 0 or self.embed_timeout <= 0:
            raise ValueError("timeouts must be positive")
        if self.access_token_ttl_minutes <= 0 or self.refresh_token_ttl_days <= 0:
            raise ValueError("token TTLs must be positive")
        if self.max_chars < 32:
            raise ValueError("MEDIANKB_MAX_CHARS must be at least 32")
        if self.min_chars < 1:
            raise ValueError("MEDIANKB_MIN_CHARS must be positive")
        if self.rrf_k < 0 or self.candidate_factor < 1 or self.candidate_cap < 1:
            raise ValueError("MEDIANKB_RRF_K and MEDIANKB_CANDIDATE_FACTOR must be non-negative")
        if self.context_max_chars < 1 or self.context_max_chunks < 1:
            raise ValueError("MEDIANKB_CONTEXT_MAX_CHARS and MEDIANKB_CONTEXT_MAX_CHUNKS must be positive")
        if self.llm_provider is not None and self.llm_provider not in PROVIDERS:
            raise ValueError(f"unknown LLM provider: {self.llm_provider}")
        if self.llm_provider and PROVIDERS[self.llm_provider].chat_style == "none":
            raise ValueError(f"provider {self.llm_provider} does not provide a chat model")
        if self.llm_base_url and not self.llm_model:
            raise ValueError("MEDIANKB_LLM_BASE_URL and MEDIANKB_LLM_MODEL must be set together")
        if self.llm_model and not self.llm_base_url and not (
            self.llm_provider and PROVIDERS[self.llm_provider].default_base_url
        ):
            raise ValueError("MEDIANKB_LLM_BASE_URL and MEDIANKB_LLM_MODEL must be set together")

    # ------------------------------------------------------------- resolution
    def _embed_backend(self) -> str:
        """Canonical create_embedder kind after provider defaults are folded in."""
        if self.embed_provider:
            info = PROVIDERS[self.embed_provider]
            model = self.embedding_model or info.default_embedding_model
            return embed_backend_for(self.embed_provider, model)
        return self.embedder_kind

    @property
    def resolved_embedder(self) -> dict:
        """Effective embedder parameters; explicit values win over registry defaults."""
        backend = self._embed_backend()
        if self.embed_provider:
            info = PROVIDERS[self.embed_provider]
            base = self.embed_base_url or info.default_base_url
            model = self.embedding_model or info.default_embedding_model
            api_env = self.embed_api_key_env or info.api_key_env
            multimodal_path = (
                multimodal_embed_path(self.embed_provider) if backend == "openai_multimodal" else "/embeddings"
            )
        else:
            base = self.openai_base_url
            model = self.embedding_model
            api_env = self.embed_api_key_env or self.openai_api_key_env
            multimodal_path = "/embeddings"
        return {
            "kind": backend,
            "model": model,
            "base_url": base,
            "api_key_env": api_env,
            "timeout": self.embed_timeout,
            "multimodal_path": multimodal_path,
        }

    @property
    def llm_key_env(self) -> str | None:
        if self.llm_api_key_env:
            return self.llm_api_key_env
        if self.llm_provider:
            return PROVIDERS[self.llm_provider].api_key_env
        return "MEDIANKB_LLM_API_KEY"

    @property
    def resolved_llm(self) -> dict | None:
        """Effective chat parameters, or None when no chat model is configured."""
        if self.llm_provider:
            info = PROVIDERS[self.llm_provider]
            if info.chat_style == "none":
                return None
            model = self.llm_model or info.default_model
            base = self.llm_base_url or info.default_base_url
            if not model or not base:
                return None
            return {
                "provider": self.llm_provider,
                "style": info.chat_style,
                "model": model,
                "base_url": base,
                "api_key_env": self.llm_key_env,
                "timeout": self.llm_timeout,
            }
        if self.llm_base_url and self.llm_model:
            return {
                "provider": "openai",
                "style": "openai",
                "model": self.llm_model,
                "base_url": self.llm_base_url,
                "api_key_env": self.llm_key_env,
                "timeout": self.llm_timeout,
            }
        return None

    @property
    def llm_configured(self) -> bool:
        return self.resolved_llm is not None

    @classmethod
    def from_env(cls) -> "Settings":
        origins = tuple(
            origin.strip()
            for origin in (_env("MEDIANKB_CORS_ORIGINS", "") or "").split(",")
            if origin.strip()
        )
        auth_on = _env_bool("MEDIANKB_AUTH_ENABLED", False)
        return cls(
            db_path=Path(_env("MEDIANKB_DB_PATH", str(PROJECT_DIR / "data" / "mediankb.db")) or "data/mediankb.db"),
            embedder_kind=_env("MEDIANKB_EMBEDDER", "hash") or "hash",
            embed_provider=_env("MEDIANKB_EMBED_PROVIDER"),
            embedding_model=_env("MEDIANKB_EMBEDDING_MODEL"),
            embed_base_url=_env("MEDIANKB_EMBED_BASE_URL"),
            embed_api_key_env=_env("MEDIANKB_EMBED_API_KEY_ENV"),
            hash_dim=_env_int("MEDIANKB_HASH_DIM", 512),
            openai_base_url=_env("MEDIANKB_OPENAI_BASE_URL", "https://api.openai.com/v1")
            or "https://api.openai.com/v1",
            openai_api_key_env=_env("MEDIANKB_OPENAI_API_KEY_ENV", "OPENAI_API_KEY") or "OPENAI_API_KEY",
            embed_timeout=_env_float("MEDIANKB_EMBED_TIMEOUT", 60.0),
            llm_provider=_env("MEDIANKB_LLM_PROVIDER"),
            llm_base_url=_env("MEDIANKB_LLM_BASE_URL"),
            llm_model=_env("MEDIANKB_LLM_MODEL"),
            llm_api_key_env=_env("MEDIANKB_LLM_API_KEY_ENV"),
            llm_timeout=_env_float("MEDIANKB_LLM_TIMEOUT", 60.0),
            max_upload_mb=_env_float("MEDIANKB_MAX_UPLOAD_MB", 20.0),
            max_chars=_env_int("MEDIANKB_MAX_CHARS", 360),
            min_chars=_env_int("MEDIANKB_MIN_CHARS", 4),
            rrf_k=_env_int("MEDIANKB_RRF_K", 60),
            bm25_k1=_env_float("MEDIANKB_BM25_K1", 1.5),
            bm25_b=_env_float("MEDIANKB_BM25_B", 0.75),
            candidate_factor=_env_int("MEDIANKB_CANDIDATE_FACTOR", 10),
            candidate_cap=_env_int("MEDIANKB_CANDIDATE_CAP", 500),
            context_max_chars=_env_int("MEDIANKB_CONTEXT_MAX_CHARS", 3000),
            context_max_chunks=_env_int("MEDIANKB_CONTEXT_MAX_CHUNKS", 5),
            default_top_k=_env_int("MEDIANKB_DEFAULT_TOP_K", 5),
            max_top_k=_env_int("MEDIANKB_MAX_TOP_K", 50),
            seed_demo=_env_bool("MEDIANKB_SEED_DEMO", False),
            sample_docs_dir=Path(_env("MEDIANKB_SAMPLE_DOCS_DIR", str(PACKAGE_DIR / "sample_docs")) or ""),
            cors_origins=origins,
            admin_token=(_env("MEDIANKB_ADMIN_TOKEN") or "").strip() or None,
            auth_enabled=auth_on,
            admin_password=_env("MEDIANKB_ADMIN_PASSWORD", "admin123") or "admin123",
            jwt_secret=(_env("MEDIANKB_JWT_SECRET") or "").strip() or None,
            access_token_ttl_minutes=_env_int("MEDIANKB_ACCESS_TOKEN_TTL_MINUTES", 30),
            refresh_token_ttl_days=_env_int("MEDIANKB_REFRESH_TOKEN_TTL_DAYS", 14),
            trusted_proxies=tuple(
                item.strip()
                for item in (_env("MEDIANKB_TRUSTED_PROXIES", "127.0.0.1,::1") or "").split(",")
                if item.strip()
            ),
            expose_docs=_env_bool("MEDIANKB_EXPOSE_DOCS", not auth_on),
        )
