"""System management routes: auth, users, roles and permission keys (v0.18)."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, Query, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import Settings
from ..errors import ServiceError
from ..models import Role, User, UserSession
from ..schemas import (
    AdminTransferIn,
    AuditLogList,
    AuthStatusOut,
    AuthUserOut,
    LoginIn,
    LoginOut,
    PasswordChangeIn,
    PermissionList,
    RefreshIn,
    RoleCreateIn,
    RoleList,
    RoleOut,
    RoleUpdateIn,
    UserCreateIn,
    UserList,
    UserOut,
    UserUpdateIn,
)
from ..services import auth as auth_service
from ..services import audit as audit_service
from ..services import resource_grants as resource_grant_service
from .deps import get_session, get_settings, require_permission

router = APIRouter(tags=["系统管理"])


def _request_user(request: Request, session: Session) -> User:
    info = getattr(request.state, "user", None)
    if not info:
        raise ServiceError(401, "请先登录", "auth_required")
    user = session.get(User, info["id"])
    if user is None or not user.enabled:
        raise ServiceError(401, "登录状态已失效，请重新登录", "auth_required")
    return user


def _is_admin(session: Session, user: User) -> bool:
    role = session.get(Role, user.role_id) if user.role_id else None
    return role is not None and auth_service.is_full_admin(role.permissions)


def _keep_one_admin(session: Session, target: User) -> None:
    others = [u for u in session.scalars(select(User)).all() if u.id != target.id and u.enabled and _is_admin(session, u)]
    if not others:
        raise ServiceError(422, "至少保留一个启用的管理员账号", "last_admin")


def _token_payload(
    request: Request,
    session: Session,
    user: User,
    session_row: UserSession,
    refresh_token: str,
) -> dict:
    settings: Settings = request.app.state.settings
    access_token, expires_in = auth_service.create_access_token(
        user.id,
        session_row.id,
        secret=request.app.state.jwt_secret,
        ttl=timedelta(minutes=settings.access_token_ttl_minutes),
    )
    return {
        "token": access_token,  # backwards-compatible alias of access_token
        "access_token": access_token,
        "token_type": "Bearer",
        "expires_in": expires_in,
        "refresh_token": refresh_token,
        "user": auth_service.user_out(user, session),
        "permissions": auth_service.permissions_for(session, user),
    }


# ------------------------------------------------------------------------ auth
@router.get("/auth/status", response_model=AuthStatusOut)
def auth_status(settings: Settings = Depends(get_settings)):
    """Public: whether the console user system is enabled."""
    return {"auth_enabled": bool(settings.auth_enabled)}


@router.post("/auth/login", response_model=LoginOut)
def auth_login(payload: LoginIn, request: Request, session: Session = Depends(get_session)):
    """Login with username + password → short-lived access JWT + refresh token."""
    ip = audit_service.client_ip(request, getattr(request.app.state, "settings", None))
    throttle_key = f"{ip}|{(payload.username or '').strip().lower()}"
    ip_key = f"global-ip|{ip}"
    for key in (throttle_key, ip_key):
        wait_seconds = auth_service.login_throttle.retry_after(key)
        if wait_seconds:
            raise ServiceError(429, f"登录失败次数过多，请 {wait_seconds} 秒后再试", "too_many_attempts")
    user = auth_service.authenticate(session, payload.username, payload.password)
    if user is None:
        locked = auth_service.login_throttle.record_failure(throttle_key)
        locked_ip = auth_service.login_throttle.record_failure(ip_key, max_failures=auth_service.LOGIN_IP_MAX_FAILURES)
        locked = locked or locked_ip
        audit_service.record(
            session,
            action="login_failed",
            username=(payload.username or "").strip(),
            summary="登录失败：用户名或密码错误，或账号已停用",
            ip=ip,
        )
        if locked:
            raise ServiceError(429, f"登录失败次数过多，请 {locked} 秒后再试", "too_many_attempts")
        raise ServiceError(401, "用户名或密码错误，或账号已停用", "invalid_credentials")
    auth_service.login_throttle.reset(throttle_key)
    auth_service.login_throttle.reset(ip_key)
    settings: Settings = request.app.state.settings
    refresh_token, row = auth_service.start_session(
        session, user, ttl=timedelta(days=settings.refresh_token_ttl_days)
    )
    result = _token_payload(request, session, user, row, refresh_token)
    audit_service.record(
        session,
        action="login",
        user_id=user.id,
        username=user.username,
        target_type="user",
        target_id=user.id,
        summary=f"用户 {user.username} 登录成功",
        ip=ip,
    )
    return result


@router.post("/auth/refresh", response_model=LoginOut)
def auth_refresh(payload: RefreshIn, request: Request, session: Session = Depends(get_session)):
    """Exchange a valid refresh token for a new access JWT + rotated refresh token."""
    rotated = auth_service.refresh_session(session, payload.refresh_token)
    if rotated is None:
        raise ServiceError(401, "登录状态已过期，请重新登录", "invalid_refresh_token")
    user, row, new_refresh = rotated
    return _token_payload(request, session, user, row, new_refresh)


@router.post("/auth/logout")
def auth_logout(request: Request, session: Session = Depends(get_session)):
    """Revoke the current login session (its access JWT stops working immediately)."""
    info = getattr(request.state, "user", None) or {}
    auth_service.end_session(session, getattr(request.state, "session_id", None))
    audit_service.record_request(
        session, request, action="logout", target_type="user", target_id=info.get("id", ""), summary="退出登录"
    )
    return {"ok": True}


@router.get("/auth/me", response_model=AuthUserOut)
def auth_me(request: Request, session: Session = Depends(get_session)):
    """Return the logged-in user and their permission keys."""
    user = _request_user(request, session)
    return {"user": auth_service.user_out(user, session), "permissions": auth_service.permissions_for(session, user)}


@router.post("/auth/change-password")
def auth_change_password(
    payload: PasswordChangeIn,
    request: Request,
    session: Session = Depends(get_session),
):
    """Change your own password; other sessions are logged out."""
    user = _request_user(request, session)
    auth_service.change_password(
        session,
        user,
        old_password=payload.old_password,
        new_password=payload.new_password,
        keep_session_id=getattr(request.state, "session_id", None),
    )
    audit_service.record_request(
        session, request, action="password_change", target_type="user", target_id=user.id, summary="修改了自己的登录密码"
    )
    return {"ok": True}


# ----------------------------------------------------------------- permissions
@router.get("/permissions", response_model=PermissionList)
def list_permissions():
    """List the permission keys a role can be granted."""
    return {"items": auth_service.PERMISSIONS}


# ----------------------------------------------------------------------- users
@router.get("/users", response_model=UserList)
def list_users(
    q: str = Query(default="", max_length=100),
    session: Session = Depends(get_session),
):
    items = auth_service.list_users(session, q)
    return {"items": items, "total": len(items)}


@router.post("/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(payload: UserCreateIn, request: Request, session: Session = Depends(get_session)):
    created = auth_service.create_user(
        session,
        username=payload.username,
        password=payload.password,
        name=payload.name,
        email=payload.email,
        phone=payload.phone,
        role_id=payload.role_id,
        enabled=payload.enabled,
    )
    audit_service.record_request(
        session,
        request,
        action="user_create",
        target_type="user",
        target_id=created["id"],
        summary=f"创建用户 {created['username']}（角色：{created.get('role_name') or '未分配'}）",
    )
    return created


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: str,
    payload: UserUpdateIn,
    request: Request,
    session: Session = Depends(get_session),
):
    target = session.get(User, user_id)
    if target is None:
        raise ServiceError(404, "用户不存在", "user_not_found")
    me = _request_user(request, session)
    data = payload.model_dump(exclude_unset=True)
    settings = getattr(request.app.state, "settings", None)
    if (
        settings is not None
        and getattr(settings, "auth_enabled", False)
        and not getattr(request.state, "admin_token", False)
    ):
        # PATCH /users mixes several atomic operations → decide by payload diff.
        checks: list[str] = []
        if data.get("password"):
            checks.append("users.reset_password")
        if data.get("enabled") is not None and bool(data["enabled"]) != bool(target.enabled):
            checks.append("users.enable")
        if data.get("role_id") is not None and data["role_id"] != target.role_id:
            checks.append("users.assign_role")
        for field in ("name", "email", "phone"):
            if data.get(field) is not None and str(data[field]).strip() != str(getattr(target, field) or "").strip():
                checks.append("users.edit")
                break
        if not checks:
            checks.append("users.edit")
        for key in checks:
            require_permission(request, session, key)
    is_self = target.id == me.id
    keep_session_id = None
    if is_self and data.get("password"):
        old_password = str(data.get("old_password") or "")
        if not old_password:
            raise ServiceError(422, "修改自己的密码需要验证原密码", "old_password_required")
        if not auth_service.verify_password(old_password, target.password_hash):
            raise ServiceError(422, "原密码不正确", "invalid_old_password")
        keep_session_id = getattr(request.state, "session_id", None)
    data.pop("old_password", None)
    if "role_id" in data and data["role_id"] is not None and data["role_id"] != target.role_id:
        new_role = session.get(Role, data["role_id"])
        cur_role = session.get(Role, target.role_id) if target.role_id else None
        if auth_service.is_system_admin_role(new_role) or auth_service.is_system_admin_role(cur_role):
            raise ServiceError(422, "系统管理员角色的任免请使用「更换管理员」", "system_role_protected")
    if target.id == me.id and data.get("enabled") is False:
        raise ServiceError(422, "不能停用当前登录的账号", "cannot_disable_self")
    if _is_admin(session, target) and (data.get("enabled") is False or ("role_id" in data and data["role_id"] != target.role_id)):
        _keep_one_admin(session, target)
    result = auth_service.update_user(session, target, data, keep_session_id=keep_session_id)
    fields = sorted(k for k in data if k != "password")
    audit_service.record_request(
        session,
        request,
        action="user_update",
        target_type="user",
        target_id=target.id,
        summary=f"修改用户 {target.username}" + ("（含重置密码）" if data.get("password") else ""),
        detail={"fields": fields, "password_reset": bool(data.get("password"))},
    )
    return result


@router.delete("/users/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(user_id: str, request: Request, session: Session = Depends(get_session)):
    target = session.get(User, user_id)
    if target is None:
        raise ServiceError(404, "用户不存在", "user_not_found")
    me = _request_user(request, session)
    if target.id == me.id:
        raise ServiceError(422, "不能删除当前登录的账号", "cannot_delete_self")
    if _is_admin(session, target):
        _keep_one_admin(session, target)
    target_name = target.username
    target_id = target.id
    resource_grant_service.delete_subject_grants(session, subject_type="user", subject_id=target.id)
    auth_service.delete_user(session, target)
    audit_service.record_request(
        session, request, action="user_delete", target_type="user", target_id=target_id, summary=f"删除用户 {target_name}"
    )
    return None


# ----------------------------------------------------------------------- roles
@router.get("/roles", response_model=RoleList)
def list_roles(session: Session = Depends(get_session)):
    items = auth_service.list_roles(session)
    return {"items": items, "total": len(items)}


@router.post("/roles", response_model=RoleOut, status_code=status.HTTP_201_CREATED)
def create_role(payload: RoleCreateIn, request: Request, session: Session = Depends(get_session)):
    created = auth_service.create_role(
        session, name=payload.name, description=payload.description, permissions=payload.permissions
    )
    audit_service.record_request(
        session,
        request,
        action="role_create",
        target_type="role",
        target_id=created["id"],
        summary=f"创建角色 {created['name']}（权限：{'、'.join(created.get('permissions') or []) or '无'}）",
    )
    return created


@router.patch("/roles/{role_id}", response_model=RoleOut)
def update_role(
    role_id: str,
    payload: RoleUpdateIn,
    request: Request,
    session: Session = Depends(get_session),
):
    role = session.get(Role, role_id)
    if role is None:
        raise ServiceError(404, "角色不存在", "role_not_found")
    data = payload.model_dump(exclude_unset=True)
    role_name = role.name
    before_perms = list(role.permissions or [])
    before_desc = role.description or ""
    result = auth_service.update_role(session, role, data)
    audit_service.record_request(
        session,
        request,
        action="role_update",
        target_type="role",
        target_id=result["id"],
        summary=f"修改角色 {role_name}" + (f" → {result['name']}" if result["name"] != role_name else ""),
        detail={
            "fields": sorted(data.keys()),
            "before": {"name": role_name, "description": before_desc, "permissions": before_perms},
            "after": {
                "name": result["name"],
                "description": result.get("description", ""),
                "permissions": result.get("permissions", []),
            },
        },
    )
    return result


@router.delete("/roles/{role_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_role(role_id: str, request: Request, session: Session = Depends(get_session)):
    role = session.get(Role, role_id)
    if role is None:
        raise ServiceError(404, "角色不存在", "role_not_found")
    role_name = role.name
    resource_grant_service.delete_subject_grants(session, subject_type="role", subject_id=role.id)
    auth_service.delete_role(session, role)
    audit_service.record_request(
        session, request, action="role_delete", target_type="role", target_id=role_id, summary=f"删除角色 {role_name}"
    )
    return None


# ------------------------------------------------------------------ audit logs
@router.get("/audit-logs", response_model=AuditLogList)
def list_audit_logs(
    limit: int = Query(default=100, ge=1, le=500),
    action: str = Query(default="", max_length=48),
    session: Session = Depends(get_session),
):
    items = audit_service.list_logs(session, limit=limit, action=action)
    return {"items": items, "total": len(items)}


# --------------------------------------------------------- system admin transfer
@router.post("/system-admin/transfer")
def transfer_system_admin(
    payload: AdminTransferIn,
    request: Request,
    session: Session = Depends(get_session),
):
    """Replace the 系统管理员 holder; requires the current admin's password."""
    me = _request_user(request, session)
    throttle_key = f"transfer|{me.id}"
    wait_seconds = auth_service.transfer_throttle.retry_after(throttle_key)
    if wait_seconds:
        raise ServiceError(429, f"密码错误次数过多，请 {wait_seconds} 秒后再试", "too_many_attempts")
    try:
        target = auth_service.transfer_system_admin(
            session, actor=me, target_user_id=payload.user_id, password=payload.password
        )
    except ServiceError as exc:
        if exc.code == "invalid_password":
            locked = auth_service.transfer_throttle.record_failure(throttle_key)
            audit_service.record_request(
                session,
                request,
                action="admin_transfer_failed",
                target_type="user",
                target_id=payload.user_id,
                summary="更换系统管理员失败：密码不正确",
            )
            if locked:
                raise ServiceError(429, f"密码错误次数过多，请 {locked} 秒后再试", "too_many_attempts") from exc
        raise
    auth_service.transfer_throttle.reset(throttle_key)
    audit_service.record_request(
        session,
        request,
        action="admin_transfer",
        target_type="user",
        target_id=target.id,
        summary=f"系统管理员由 {me.username} 更换为 {target.username}",
    )
    return {"ok": True, "user": auth_service.user_out(target, session)}
