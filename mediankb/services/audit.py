"""Security audit trail helpers (v0.19)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..models import AuditLog, utcnow

ACTION_LABELS = {
    "login": "登录成功",
    "login_failed": "登录失败",
    "logout": "退出登录",
    "password_change": "修改密码",
    "user_create": "创建用户",
    "user_update": "修改用户",
    "user_delete": "删除用户",
    "role_create": "创建角色",
    "role_update": "修改角色",
    "role_delete": "删除角色",
    "grant_create": "新增资源授权",
    "grant_update": "修改资源授权",
    "grant_delete": "移除资源授权",
    "admin_transfer": "更换系统管理员",
    "admin_transfer_failed": "更换系统管理员失败",
    "access_denied": "越权尝试被拒",
}

# v0.25 (F-10): audit rows older than this are pruned at startup.
AUDIT_RETENTION_DAYS = 90


def client_ip(request, settings=None) -> str:
    """Client IP for audit / login throttling.

    X-Forwarded-For / X-Real-IP are honoured only when the TCP peer is a
    configured trusted proxy (``settings.trusted_proxies``, default loopback).
    Otherwise the peer address is used, so header spoofing cannot bypass the
    login throttle.
    """
    try:
        host = (request.client.host if request is not None and request.client else "") or ""
        if settings is None and request is not None:
            settings = getattr(getattr(request, "app", None), "state", None)
            settings = getattr(settings, "settings", None) if settings is not None else None
        proxies = tuple(getattr(settings, "trusted_proxies", ()) or ()) if settings is not None else ()
        if host and host in proxies:
            forwarded = (request.headers.get("x-forwarded-for") or "").strip()
            if forwarded:
                host = forwarded.split(",")[0].strip()
            else:
                real = (request.headers.get("x-real-ip") or "").strip()
                if real:
                    host = real
        return host[:64]
    except Exception:  # pragma: no cover - defensive
        return ""


def record(
    session: Session,
    *,
    action: str,
    username: str = "",
    user_id: str | None = None,
    target_type: str = "",
    target_id: str = "",
    summary: str = "",
    ip: str = "",
    detail: dict[str, Any] | None = None,
) -> None:
    """Append an audit row. Never lets an audit failure break the business call."""
    session.add(
        AuditLog(
            action=(action or "")[:48],
            username=(username or "")[:64],
            user_id=user_id,
            target_type=(target_type or "")[:24],
            target_id=(target_id or "")[:36],
            summary=(summary or "")[:500],
            ip=(ip or "")[:64],
            detail=detail,
        )
    )
    try:
        session.commit()
    except SQLAlchemyError:  # pragma: no cover - defensive
        session.rollback()


def record_request(
    session: Session,
    request,
    *,
    action: str,
    target_type: str = "",
    target_id: str = "",
    summary: str = "",
    detail: dict[str, Any] | None = None,
    username: str | None = None,
    user_id: str | None = None,
) -> None:
    """Append an audit row for the signed-in user of ``request``."""
    info = getattr(getattr(request, "state", None), "user", None) or {}
    req_settings = getattr(getattr(getattr(request, "app", None), "state", None), "settings", None)
    record(
        session,
        action=action,
        username=(info.get("username") or "") if username is None else username,
        user_id=(info.get("id") if user_id is None else user_id),
        target_type=target_type,
        target_id=target_id,
        summary=summary,
        ip=client_ip(request, req_settings),
        detail=detail,
    )


def prune_old_logs(session: Session, *, days: int = AUDIT_RETENTION_DAYS) -> int:
    """Delete audit rows older than ``days``; returns how many were removed (F-10)."""
    cutoff = utcnow() - timedelta(days=max(1, int(days)))
    rows = session.scalars(select(AuditLog).where(AuditLog.create_time < cutoff)).all()
    for row in rows:
        session.delete(row)
    if rows:
        session.commit()
    return len(rows)


def serialize(row: AuditLog) -> dict[str, Any]:
    return {
        "id": row.id,
        "user_id": row.user_id,
        "username": row.username or "",
        "action": row.action,
        "target_type": row.target_type or "",
        "target_id": row.target_id or "",
        "summary": row.summary or "",
        "ip": row.ip or "",
        "detail": row.detail,
        "create_time": row.create_time,
    }


def list_logs(session: Session, *, limit: int = 100, action: str = "") -> list[dict[str, Any]]:
    query = select(AuditLog).order_by(AuditLog.create_time.desc(), AuditLog.id.desc()).limit(limit)
    if action:
        query = (
            select(AuditLog)
            .where(AuditLog.action == action)
            .order_by(AuditLog.create_time.desc(), AuditLog.id.desc())
            .limit(limit)
        )
    rows = session.scalars(query).all()
    return [serialize(row) for row in rows]
