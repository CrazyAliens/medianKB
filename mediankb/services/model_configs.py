"""Model configuration: one row per (category, provider, model, URL, key).

Nine Dify-style categories are stored; only ``llm`` and ``embedding`` take part
in medianKB's runtime today. The default enabled config of each runtime
category overrides the environment-based LLM / embedder, so saving a config in
the console takes effect on the next request without restarting the service.

API keys are encrypted with the same helper as provider credentials and are
never returned in plaintext.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..config import Settings
from ..core.embeddings import create_embedder
from ..core.url_safety import UnsafeUrlError, check_outbound_url
from ..core.providers import (
    MODEL_CATEGORIES,
    PROVIDERS,
    RUNTIME_CATEGORIES,
    create_llm,
    embed_backend_for,
    multimodal_embed_path,
)
from ..errors import ServiceError
from ..models import ModelConfig
from ..schemas import ModelConfigIn, ModelConfigUpdate
from .credentials import _secret, decrypt, encrypt, mask_key

BUILTIN_EMBED_PROVIDERS = frozenset({"hash"})


# ------------------------------------------------------------------ validation
def _provider_or_error(provider: str):
    info = PROVIDERS.get(provider)
    if info is None:
        raise ServiceError(422, f"未知的模型厂商：{provider}", "provider_invalid")
    return info


def _validate_url(url: str) -> None:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ServiceError(422, "API URL 必须是 http:// 或 https:// 开头的完整地址", "invalid_api_url")
    try:
        check_outbound_url(url, label="API URL")
    except UnsafeUrlError as exc:
        raise ServiceError(422, str(exc), "unsafe_api_url") from exc


def _validate_category(provider: str, category: str, model_name: str) -> None:
    info = _provider_or_error(provider)
    if category == "llm" and info.chat_style == "none":
        raise ServiceError(422, f"厂商 {provider} 不支持大语言模型", "provider_capability_mismatch")
    if category == "embedding" and info.embed_style == "none":
        raise ServiceError(422, f"厂商 {provider} 不支持向量模型", "provider_capability_mismatch")


def _resolve_api_url(provider: str, api_url: str | None) -> str:
    info = _provider_or_error(provider)
    url = (api_url or "").strip()
    if not url and provider not in BUILTIN_EMBED_PROVIDERS:
        url = (info.default_base_url or "").strip()
    if provider in BUILTIN_EMBED_PROVIDERS:
        if url:
            _validate_url(url)
        return url
    if not url:
        raise ServiceError(422, f"厂商 {provider} 需要显式填写 API URL", "api_url_required")
    _validate_url(url)
    return url.rstrip("/")


# ------------------------------------------------------------------- view model
def to_dict(row: ModelConfig) -> dict[str, Any]:
    info = PROVIDERS.get(row.provider)
    runtime = row.category in RUNTIME_CATEGORIES
    return {
        "id": row.id,
        "name": row.name,
        "category": row.category,
        "category_label": MODEL_CATEGORIES.get(row.category, row.category),
        "provider": row.provider,
        "provider_name": info.name if info else row.provider,
        "model_name": row.model_name,
        "api_url": row.api_url or "",
        "api_key_set": row.api_key_cipher is not None,
        "api_key_hint": row.api_key_hint or "",
        "enabled": bool(row.enabled),
        "is_default": bool(row.is_default),
        "is_active": bool(runtime and row.enabled and row.is_default),
        "runtime": runtime,
        "create_time": row.create_time,
        "update_time": row.update_time,
    }


# ------------------------------------------------------------------------ CRUD
def get_config(session: Session, config_id: str) -> ModelConfig:
    row = session.get(ModelConfig, config_id)
    if row is None:
        raise ServiceError(404, f"模型配置不存在：{config_id}", "model_config_not_found")
    return row


def list_configs(session: Session, category: str | None = None) -> list[ModelConfig]:
    stmt = select(ModelConfig)
    if category:
        if category not in MODEL_CATEGORIES:
            raise ServiceError(422, f"不支持的模型类型：{category}", "invalid_model_category")
        stmt = stmt.where(ModelConfig.category == category)
    rows = list(session.scalars(stmt).all())
    order = {key: index for index, key in enumerate(MODEL_CATEGORIES)}
    rows.sort(key=lambda row: (order.get(row.category, 99), -row.update_time.timestamp()))
    return rows


def _has_default(session: Session, category: str) -> bool:
    return bool(
        session.scalar(
            select(ModelConfig.id)
            .where(ModelConfig.category == category, ModelConfig.is_default.is_(True))
            .limit(1)
        )
    )


def _clear_other_defaults(session: Session, category: str, keep_id: str) -> None:
    session.execute(
        update(ModelConfig)
        .where(ModelConfig.category == category, ModelConfig.id != keep_id, ModelConfig.is_default.is_(True))
        .values(is_default=False)
    )


def _commit(session: Session) -> None:
    try:
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        raise ServiceError(500, "模型配置保存失败，请稍后重试", "database_error") from exc


def create_config(session: Session, payload: ModelConfigIn, *, key_path: Path | None = None) -> ModelConfig:
    _validate_category(payload.provider, payload.category, payload.model_name)
    api_url = _resolve_api_url(payload.provider, payload.api_url)
    info = PROVIDERS[payload.provider]
    key = (payload.api_key or "").strip()
    make_default = bool(payload.is_default)
    if payload.enabled and not make_default and not _has_default(session, payload.category):
        make_default = True
    row = ModelConfig(
        name=(payload.name or "").strip() or f"{info.name} · {payload.model_name}"[:150],
        category=payload.category,
        provider=payload.provider,
        model_name=payload.model_name,
        api_url=api_url,
        api_key_cipher=encrypt(key, _secret(key_path)) if key else None,
        api_key_hint=mask_key(key) if key else "",
        enabled=payload.enabled,
        is_default=make_default,
        meta={},
    )
    session.add(row)
    try:
        session.flush()
        if make_default:
            _clear_other_defaults(session, row.category, row.id)
    except SQLAlchemyError as exc:
        session.rollback()
        raise ServiceError(500, "模型配置保存失败，请稍后重试", "database_error") from exc
    _commit(session)
    session.refresh(row)
    return row


def update_config(
    session: Session, row: ModelConfig, payload: ModelConfigUpdate, *, key_path: Path | None = None
) -> ModelConfig:
    data = payload.model_dump(exclude_unset=True)
    clear_key = bool(data.pop("clear_api_key", False))
    api_key = data.pop("api_key", None)

    new_provider = data.get("provider", row.provider)
    new_category = data.get("category", row.category)
    new_model = data.get("model_name", row.model_name)
    if any(field in data for field in ("provider", "category", "model_name")):
        _validate_category(new_provider, new_category, new_model)
    if "api_url" in data:
        resolved = _resolve_api_url(new_provider, data["api_url"])
        data["api_url"] = resolved
    elif "provider" in data and data["provider"] != row.provider:
        # Provider changed without explicit URL: re-derive from the new vendor.
        data["api_url"] = _resolve_api_url(new_provider, None)

    for field, value in data.items():
        if field == "name" and not str(value).strip():
            raise ServiceError(422, "显示名称不能为空", "invalid_model_name")
        setattr(row, field, value)

    if isinstance(api_key, str) and api_key.strip():
        key = api_key.strip()
        row.api_key_cipher = encrypt(key, _secret(key_path))
        row.api_key_hint = mask_key(key)
    elif clear_key:
        row.api_key_cipher = None
        row.api_key_hint = ""

    try:
        session.flush()
        if row.is_default:
            _clear_other_defaults(session, row.category, row.id)
    except SQLAlchemyError as exc:
        session.rollback()
        raise ServiceError(500, "模型配置保存失败，请稍后重试", "database_error") from exc
    _commit(session)
    session.refresh(row)
    return row


def delete_config(session: Session, row: ModelConfig) -> None:
    from .agents import detach_agent_references

    detach_agent_references(session, model_config_id=row.id)
    session.delete(row)
    _commit(session)


def active_config(session: Session, category: str) -> ModelConfig | None:
    """The enabled default config of a runtime category, if any."""
    return session.scalar(
        select(ModelConfig)
        .where(
            ModelConfig.category == category,
            ModelConfig.enabled.is_(True),
            ModelConfig.is_default.is_(True),
        )
        .order_by(ModelConfig.update_time.desc())
        .limit(1)
    )


# --------------------------------------------------------------------- runtime
def _decrypt_key(row: ModelConfig, key_path: Path | None = None) -> str:
    if row.api_key_cipher is None:
        return ""
    try:
        return decrypt(row.api_key_cipher, _secret(key_path))
    except ValueError as exc:
        raise ServiceError(500, f"模型「{row.name}」的 API Key 无法解密，请重新保存该配置", "model_config_key_unreadable") from exc


def runtime_llm(settings: Settings, row: ModelConfig, key_path: Path | None = None):
    """Build a chat client from a model config (None when not executable)."""
    info = _provider_or_error(row.provider)
    if info.chat_style == "none":
        return None
    key = _decrypt_key(row, key_path)
    return create_llm(
        row.provider,
        model=row.model_name,
        base_url=row.api_url or info.default_base_url,
        api_key_env="__model_config__",
        timeout=settings.llm_timeout,
        key_resolver=lambda _env: key,
    )


def runtime_embedder(settings: Settings, row: ModelConfig, key_path: Path | None = None):
    """Build an embedder from a model config (None when not executable)."""
    info = _provider_or_error(row.provider)
    model = row.model_name or info.default_embedding_model or ""
    kind = embed_backend_for(row.provider, model)
    if kind == "none":
        return None
    key = _decrypt_key(row, key_path)
    try:
        return create_embedder(
            kind,
            model=model,
            base_url=row.api_url or info.default_base_url,
            dim=settings.hash_dim,
            api_key_env="__model_config__",
            timeout=settings.embed_timeout,
            batch_size=8,
            key_resolver=lambda _env: key,
            multimodal_path=multimodal_embed_path(row.provider),
        )
    except ValueError as exc:
        raise ServiceError(422, f"模型「{row.name}」无法初始化：{exc}", "model_config_invalid") from exc
