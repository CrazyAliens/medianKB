"""Shared FastAPI dependencies.

Routes are plain ``def`` functions, so FastAPI runs them (and these
dependencies) in a thread pool; blocking SQLite and embedding calls never run
on the event loop.
"""

from __future__ import annotations

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy.orm import Session

from ..config import Settings
from ..core.embeddings import Embedder
from ..core.providers import LLMClient
from ..errors import ServiceError
from ..services import auth as auth_service
from ..services import model_configs as model_config_service
from ..services import resource_grants as resource_grant_service


def _check_workspace(workspace_id: str) -> str:
    """Single-workspace deployment: any non-blank workspace id is accepted."""
    value = (workspace_id or "").strip()
    if not value:
        raise ServiceError(404, "工作空间不存在", "workspace_not_found")
    return value


def get_session(request: Request) -> Iterator[Session]:
    session: Session = request.app.state.session_factory()
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def acl_filter_ids(request: Request, session: Session, resource_type: str):
    """Allowed agent/knowledge ids for the current request, or None = unrestricted."""
    settings = getattr(request.app.state, "settings", None)
    if settings is None or not getattr(settings, "auth_enabled", False):
        return None
    if getattr(request.state, "admin_token", False):
        return None
    info = getattr(request.state, "user", None) or {}
    permissions = getattr(request.state, "permissions", []) or []
    return resource_grant_service.allowed_ids(
        session,
        user_id=info.get("id"),
        role_id=info.get("role_id"),
        permissions=permissions,
        resource_type=resource_type,
    )


def require_permission(
    request: Request,
    session: Session,
    key: str,
    *,
    resource_type: str | None = None,
    resource_id: str | None = None,
) -> None:
    """Handler-level check for payload-dependent routes (PATCH app / user).

    The middleware returns ``None`` for these routes so the handler can require
    the exact atomic action(s) implied by the payload (e.g. publishing vs
    editing an agent, or resetting a password vs editing a user's name).
    """
    settings = getattr(request.app.state, "settings", None)
    if settings is None or not getattr(settings, "auth_enabled", False):
        return
    if getattr(request.state, "admin_token", False):
        return
    permissions = getattr(request.state, "permissions", []) or []
    if not auth_service.has_permission(permissions, key):
        raise ServiceError(403, "没有权限执行此操作，请联系管理员为角色授予对应权限", "permission_denied")
    if resource_type and resource_id is not None:
        info = getattr(request.state, "user", None) or {}
        if not resource_grant_service.can_access(
            session,
            user_id=info.get("id"),
            role_id=info.get("role_id"),
            permissions=permissions,
            resource_type=resource_type,
            resource_id=resource_id,
            permission_key=key,
        ):
            raise ServiceError(403, "没有访问该资源的权限，请联系管理员在「资源授权」中授予", "resource_forbidden")


def runtime_cache(request: Request) -> dict:
    cache = getattr(request.app.state, "runtime_cache", None)
    if cache is None:
        cache = {}
        request.app.state.runtime_cache = cache
    return cache


def get_embedder(request: Request) -> Embedder:
    """Default DB embedding config when one is active, else the env-built one."""
    state = request.app.state
    with state.session_factory() as session:
        row = model_config_service.active_config(session, "embedding")
        if row is None:
            return state.embedder
        key = ("embedding", row.id, row.update_time.isoformat())
        cache = runtime_cache(request)
        if key not in cache:
            for stale in [k for k in cache if k[0] == "embedding"]:
                cache.pop(stale, None)
            cache[key] = model_config_service.runtime_embedder(
                state.settings, row, getattr(state, "credential_key_path", None)
            )
        return cache[key]


def resolve_kb_embedder(request: Request, session: Session, knowledge, default_embedder: Embedder) -> Embedder:
    """Resolve the embedder bound to one knowledge base.

    The KB-specific ``meta.embedding_config_id`` wins; without it the active
    DB default (already resolved by :func:`get_embedder`) is used. Every KB
    operation that embeds text or queries vectors must go through this helper
    so a non-default per-KB model never falls back to the global one.
    """
    if knowledge is None:
        return default_embedder
    config_id = ((knowledge.meta or {}).get("embedding_config_id") or "").strip()
    if not config_id:
        return default_embedder
    row = model_config_service.get_config(session, config_id)
    if row.category != "embedding":
        raise ServiceError(422, "知识库绑定的配置不是向量模型", "model_config_category_mismatch")
    if not row.enabled:
        raise ServiceError(422, f"模型「{row.name}」已停用，请先在「模型配置」中启用", "model_config_disabled")
    return model_config_service.runtime_embedder(
        request.app.state.settings, row, getattr(request.app.state, "credential_key_path", None)
    )


def get_llm(request: Request) -> LLMClient | None:
    """Default DB LLM config when one is active, else the env-built one."""
    state = request.app.state
    with state.session_factory() as session:
        row = model_config_service.active_config(session, "llm")
        if row is None:
            return state.llm
        key = ("llm", row.id, row.update_time.isoformat())
        cache = runtime_cache(request)
        llm = cache.get(key)
        if llm is None:
            for stale in [k for k in cache if k[0] == "llm"]:
                cache.pop(stale, None)
            llm = model_config_service.runtime_llm(
                state.settings, row, getattr(state, "credential_key_path", None)
            )
            if llm is None:
                return state.llm
            cache[key] = llm
        return llm
