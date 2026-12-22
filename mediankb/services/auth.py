"""Users, roles, permission keys and login sessions (v0.18).

The console user system is opt-in (``MEDIANKB_AUTH_ENABLED=1``). It provides
its own RBAC layer: 7 module permission keys, built-in 系统管理员 (``*``) and
普通成员 roles, plus custom roles. Passwords are PBKDF2-SHA256 hashes; login
sessions are opaque random tokens stored hashed with an expiry.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from ..errors import ServiceError
from ..models import Role, SchemaMeta, User, UserSession, utcnow

# v0.20: action-level permission points, grouped by module (replaces the old
# coarse module keys ``agents`` / ``knowledge`` / ...; legacy values expand
# to the matching action keys so existing roles keep working).
PERMISSIONS: list[dict[str, str]] = [
    # 智能体 (10)
    {"key": "agents.view", "group": "智能体", "label": "查看智能体", "description": "查看智能体列表、详情、对话记录与会话列表"},
    {"key": "agents.create", "group": "智能体", "label": "创建智能体", "description": "新建简易 / 高级智能体"},
    {"key": "agents.edit", "group": "智能体", "label": "编辑智能体", "description": "修改名称、描述、提示词、模型、知识库等设置；管理文件夹"},
    {"key": "agents.publish", "group": "智能体", "label": "发布智能体", "description": "发布或取消发布智能体"},
    {"key": "agents.workflow", "group": "智能体", "label": "编排工作流", "description": "编辑高级智能体的工作流画布"},
    {"key": "agents.delete", "group": "智能体", "label": "删除智能体", "description": "删除智能体"},
    {"key": "agents.chat", "group": "智能体", "label": "对话调试", "description": "在控制台与智能体对话"},
    {"key": "agents.conversations", "group": "智能体", "label": "管理会话", "description": "创建、删除独立对话窗口的会话"},
    {"key": "agents.api_view", "group": "智能体", "label": "查看 API 访问", "description": "查看对外访问地址、API Key 与状态"},
    {"key": "agents.api_manage", "group": "智能体", "label": "管理 API Key", "description": "生成或撤销智能体 API Key"},
    # 知识库 (13)
    {"key": "knowledge.view", "group": "知识库", "label": "查看知识库", "description": "查看知识库、文档与分段详情"},
    {"key": "knowledge.create", "group": "知识库", "label": "创建知识库", "description": "新建知识库"},
    {"key": "knowledge.edit", "group": "知识库", "label": "编辑知识库", "description": "修改名称、描述、限额等设置"},
    {"key": "knowledge.delete", "group": "知识库", "label": "删除知识库", "description": "删除知识库"},
    {"key": "knowledge.document_upload", "group": "知识库", "label": "上传文档", "description": "上传文件或粘贴 Markdown 新建文档"},
    {"key": "knowledge.document_edit", "group": "知识库", "label": "编辑文档", "description": "修改文档名称、启用状态等"},
    {"key": "knowledge.document_delete", "group": "知识库", "label": "删除文档", "description": "删除文档"},
    {"key": "knowledge.vectorize", "group": "知识库", "label": "向量化", "description": "向量化 / 重新向量化文档"},
    {"key": "knowledge.reembed", "group": "知识库", "label": "重建向量", "description": "切换向量模型并重建知识库向量"},
    {"key": "knowledge.paragraph_edit", "group": "知识库", "label": "编辑分段", "description": "修改分段内容"},
    {"key": "knowledge.question_manage", "group": "知识库", "label": "管理问题", "description": "生成 / 编辑分段问题"},
    {"key": "knowledge.retrieval", "group": "知识库", "label": "命中测试", "description": "知识库检索测试与问答"},
    {"key": "knowledge.workflow", "group": "知识库", "label": "知识库工作流", "description": "编辑知识库工作流 / 转换为工作流型知识库"},
    # 模型配置 (4)
    {"key": "models.view", "group": "模型配置", "label": "查看模型配置", "description": "查看模型列表、类别与默认设置"},
    {"key": "models.create", "group": "模型配置", "label": "创建模型配置", "description": "新增模型配置"},
    {"key": "models.edit", "group": "模型配置", "label": "编辑模型配置", "description": "修改模型、设为当前、启用 / 停用、旧版凭据"},
    {"key": "models.delete", "group": "模型配置", "label": "删除模型配置", "description": "删除模型配置"},
    # 工具 (5)
    {"key": "tools.view", "group": "工具", "label": "查看工具", "description": "查看工具、工作流、Skills、MCP 登记"},
    {"key": "tools.create", "group": "工具", "label": "创建工具", "description": "新增各类工具与文件夹"},
    {"key": "tools.edit", "group": "工具", "label": "编辑工具", "description": "修改工具、启用 / 停用、管理文件夹"},
    {"key": "tools.delete", "group": "工具", "label": "删除工具", "description": "删除工具"},
    {"key": "tools.import", "group": "工具", "label": "导入工具", "description": "从 OpenAPI / MCP JSON / Skills ZIP 导入"},
    # 记录 (1)
    {"key": "records.view", "group": "记录", "label": "查看记录", "description": "问答记录与对话日志查看"},
    # 用户管理 (7)
    {"key": "users.view", "group": "用户管理", "label": "查看用户", "description": "查看用户列表与详情"},
    {"key": "users.create", "group": "用户管理", "label": "创建用户", "description": "新建用户"},
    {"key": "users.edit", "group": "用户管理", "label": "编辑用户", "description": "修改姓名、邮箱、手机号"},
    {"key": "users.enable", "group": "用户管理", "label": "启用 / 停用用户", "description": "启用或停用用户账号"},
    {"key": "users.assign_role", "group": "用户管理", "label": "分配角色", "description": "修改用户所属角色"},
    {"key": "users.reset_password", "group": "用户管理", "label": "重置密码", "description": "为其他用户重置登录密码"},
    {"key": "users.delete", "group": "用户管理", "label": "删除用户", "description": "删除用户"},
    # 角色与资源授权 (7)
    {"key": "roles.create", "group": "角色与授权", "label": "创建角色", "description": "新建角色"},
    {"key": "roles.edit", "group": "角色与授权", "label": "编辑角色", "description": "修改角色名称、描述、权限点"},
    {"key": "roles.delete", "group": "角色与授权", "label": "删除角色", "description": "删除角色"},
    {"key": "grants.view", "group": "角色与授权", "label": "查看资源授权", "description": "查看智能体 / 知识库的资源授权"},
    {"key": "grants.create", "group": "角色与授权", "label": "新增资源授权", "description": "新增资源授权"},
    {"key": "grants.edit", "group": "角色与授权", "label": "修改资源授权", "description": "修改资源授权的动作集合"},
    {"key": "grants.delete", "group": "角色与授权", "label": "移除资源授权", "description": "移除资源授权"},
    # 审计 (1)
    {"key": "audit.view", "group": "审计", "label": "查看审计日志", "description": "查看登录、改密与权限变更审计记录"},
]
PERMISSION_KEYS = [item["key"] for item in PERMISSIONS]


def _keys_with_prefix(prefix: str) -> list[str]:
    return [k for k in PERMISSION_KEYS if k.startswith(prefix + ".")]


# Coarse v0.20 module macros (also accepted as shorthand by the API).
LEGACY_PERMISSION_MAP: dict[str, list[str]] = {
    "agents": _keys_with_prefix("agents"),
    "knowledge": _keys_with_prefix("knowledge"),
    "models": _keys_with_prefix("models"),
    "tools": _keys_with_prefix("tools"),
    "records": _keys_with_prefix("records"),
    "users": _keys_with_prefix("users") + ["audit.view"],
    "roles": _keys_with_prefix("roles") + _keys_with_prefix("grants"),
}

# v0.20 action-level keys → atomic operations they covered (only used by the
# one-time permission-schema migration; not accepted as input after v0.21).
_V20_ACTION_EXPANSION: dict[str, list[str]] = {
    "agents.edit": ["agents.edit", "agents.publish", "agents.workflow"],
    "agents.chat": ["agents.chat", "agents.conversations"],
    "agents.api": ["agents.api_view", "agents.api_manage"],
    "knowledge.edit": ["knowledge.edit", "knowledge.reembed", "knowledge.workflow"],
    "knowledge.documents": [
        "knowledge.document_upload",
        "knowledge.document_edit",
        "knowledge.document_delete",
        "knowledge.vectorize",
    ],
    "knowledge.paragraphs": ["knowledge.paragraph_edit", "knowledge.question_manage"],
    "models.manage": ["models.create", "models.edit", "models.delete"],
    "tools.manage": ["tools.create", "tools.edit", "tools.delete", "tools.import"],
    "users.manage": ["users.create", "users.edit", "users.enable", "users.assign_role", "users.reset_password", "users.delete"],
    "roles.manage": ["roles.create", "roles.edit", "roles.delete"],
    "grants.manage": ["grants.create", "grants.edit", "grants.delete"],
}


def expand_legacy_permissions(permissions: Any) -> list[str]:
    """Expand coarse module macros / wildcard / atomic keys into the flat list."""
    wanted: set[str] = set()
    for item in permissions or []:
        if not isinstance(item, str):
            continue
        if item == "*":
            wanted.update(PERMISSION_KEYS)
        elif item in LEGACY_PERMISSION_MAP:
            wanted.update(LEGACY_PERMISSION_MAP[item])
        elif item in PERMISSION_KEYS:
            wanted.add(item)
    return [k for k in PERMISSION_KEYS if k in wanted]


def _expand_v20_permissions(permissions: Any) -> list[str]:
    """One-time v0.20 (24 action keys) / v0.18 (7 module keys) → atomic keys."""
    wanted: set[str] = set()
    for item in permissions or []:
        if not isinstance(item, str):
            continue
        if item == "*":
            wanted.update(PERMISSION_KEYS)
        elif item in LEGACY_PERMISSION_MAP:
            wanted.update(LEGACY_PERMISSION_MAP[item])
        elif item in _V20_ACTION_EXPANSION:
            wanted.update(_V20_ACTION_EXPANSION[item])
        elif item in PERMISSION_KEYS:
            wanted.add(item)
    return [k for k in PERMISSION_KEYS if k in wanted]


PERMISSION_SCHEMA_KEY = "permission_schema"
PERMISSION_SCHEMA_VERSION = "v3-atomic"


ADMIN_ROLE = "系统管理员"
MEMBER_ROLE = "普通成员"
# v0.25 (F-06): returned by permission_for_path for /api routes without a
# registered permission mapping → the middleware denies them (fail closed).
UNMAPPED_PERMISSION = "__unmapped__"
DEFAULT_MEMBER_PERMISSIONS = expand_legacy_permissions(["agents", "knowledge", "tools", "records"])
ACCESS_TOKEN_TTL = timedelta(minutes=30)
REFRESH_TOKEN_TTL = timedelta(days=14)
MIN_PASSWORD_LENGTH = 8
COMMON_PASSWORDS = {
    "12345678", "123456789", "1234567890", "password", "password1", "password123",
    "admin123", "admin1234", "qwerty123", "qwertyuiop", "11111111", "00000000",
    "abc12345", "abcd1234", "1q2w3e4r", "iloveyou", "letmein1", "welcome1",
    "p@ssw0rd", "passw0rd", "a1234567", "123qweasd",
}

LOGIN_MAX_FAILURES = 5
# v0.25 (F-04): independent of the per-account limit — 30 failures from one IP
# (any usernames) lock that IP for the same 15 minutes.
LOGIN_IP_MAX_FAILURES = 30
LOGIN_FAILURE_WINDOW = timedelta(minutes=15)
LOGIN_LOCKOUT = timedelta(minutes=15)


class LoginThrottle:
    """In-memory login failure limiter keyed by ``client_ip|username``.

    5 consecutive failures inside 15 minutes lock that key for 15 minutes.
    A successful login clears the counter. In-memory: resets on restart and is
    per-process (fine for the single-process local deployment).
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = {}
        self._blocked_until: dict[str, float] = {}

    def retry_after(self, key: str) -> int:
        now = time.monotonic()
        with self._lock:
            until = self._blocked_until.get(key)
            if until is None:
                return 0
            if until <= now:
                self._blocked_until.pop(key, None)
                return 0
            return max(1, int(until - now + 0.999))

    def record_failure(self, key: str, max_failures: int | None = None) -> int:
        limit = max_failures or LOGIN_MAX_FAILURES
        now = time.monotonic()
        window = LOGIN_FAILURE_WINDOW.total_seconds()
        with self._lock:
            recent = [t for t in self._failures.get(key, []) if now - t < window]
            recent.append(now)
            if len(recent) >= limit:
                self._blocked_until[key] = now + LOGIN_LOCKOUT.total_seconds()
                self._failures.pop(key, None)
                return int(LOGIN_LOCKOUT.total_seconds())
            self._failures[key] = recent
            return 0

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)
            self._blocked_until.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._failures.clear()
            self._blocked_until.clear()


login_throttle = LoginThrottle()
# Separate limiter for password confirmation on 更换管理员 (keyed by actor id).
transfer_throttle = LoginThrottle()


def reset_login_throttle() -> None:
    login_throttle.clear()
    transfer_throttle.clear()
PBKDF2_ITERATIONS = 200_000


# ------------------------------------------------------------------ passwords
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, iterations, salt_hex, digest_hex = stored.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(iterations)
        )
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def validate_password_strength(password: str) -> None:
    """Password policy for new / changed passwords (bootstrap admin is exempt)."""
    value = password or ""
    if len(value) < MIN_PASSWORD_LENGTH:
        raise ServiceError(422, f"密码至少 {MIN_PASSWORD_LENGTH} 位", "invalid_password")
    if len(value) > 128:
        raise ServiceError(422, "密码不能超过 128 位", "invalid_password")
    classes = sum(
        (
            any(ch.isalpha() for ch in value),
            any(ch.isdigit() for ch in value),
            any(not ch.isalnum() for ch in value),
        )
    )
    if classes < 2:
        raise ServiceError(422, "密码需包含字母、数字、符号中的至少两种", "weak_password")
    if value.lower() in COMMON_PASSWORDS:
        raise ServiceError(422, "密码过于常见，请换一个更复杂的密码", "weak_password")


# -------------------------------------------------------------------- bootstrap
def ensure_bootstrap(session: Session, *, admin_password: str = "admin123") -> None:
    """Create default roles / the first admin account on a fresh database.

    Roles are fully customisable afterwards (renamed, re-permissioned, deleted),
    so this only seeds defaults when the tables are empty. Legacy ``*`` wildcard
    permissions are migrated to the explicit key list.
    """
    changed = False
    roles = session.scalars(select(Role)).all()
    marker = session.get(SchemaMeta, PERMISSION_SCHEMA_KEY)
    if marker is None:
        # One-time permission-schema migration (v0.18 module keys / v0.20
        # action keys → v0.21 atomic operations). The marker stops re-expansion:
        # after this, ``agents.edit`` etc. mean exactly that atomic action.
        if roles:
            for role in roles:
                migrated = _expand_v20_permissions(role.permissions or [])
                if migrated != list(role.permissions or []):
                    role.permissions = migrated
        session.add(SchemaMeta(key=PERMISSION_SCHEMA_KEY, value=PERMISSION_SCHEMA_VERSION))
        session.flush()
        changed = True
    # v0.24: migrate the protected-role marker from the legacy name/full-perm heuristic.
    if roles and not any(r.is_system_admin for r in roles):
        named = next((r for r in roles if r.name == ADMIN_ROLE), None)
        if named is None:
            named = next((r for r in roles if r.builtin and is_full_admin(r.permissions)), None)
        if named is not None:
            named.is_system_admin = True
            changed = True
    admin = next((r for r in roles if is_full_admin(r.permissions)), None)
    if not roles:
        admin = Role(
            name=ADMIN_ROLE, description="拥有全部权限", permissions=list(PERMISSION_KEYS),
            builtin=True, is_system_admin=True,
        )
        member = Role(
            name=MEMBER_ROLE,
            description="可使用智能体、知识库、工具并查看记录",
            permissions=list(DEFAULT_MEMBER_PERMISSIONS),
            builtin=True,
        )
        session.add_all([admin, member])
        session.flush()
        changed = True
    elif admin is None:
        admin = Role(
            name=ADMIN_ROLE, description="拥有全部权限", permissions=list(PERMISSION_KEYS),
            builtin=True, is_system_admin=True,
        )
        session.add(admin)
        session.flush()
        changed = True
    if session.scalar(select(User).limit(1)) is None:
        session.add(
            User(
                username="admin",
                name="系统管理员",
                password_hash=hash_password(admin_password),
                enabled=True,
                role_id=admin.id,
                source="system",
                must_change_password=(admin_password == "admin123"),
            )
        )
        changed = True
    # The 系统管理员 role may be held by at most ONE account. Legacy data may
    # contain several holders → keep the earliest enabled one, demote the rest.
    session.flush()
    sys_role = session.scalar(select(Role).where(Role.name == ADMIN_ROLE)) or admin
    holders = [u for u in session.scalars(select(User)).all() if u.role_id == sys_role.id]
    if len(holders) > 1:
        keep = sorted(holders, key=lambda u: (not bool(u.enabled), u.create_time, u.id))[0]
        fallback = default_member_role(session)
        for holder in holders:
            if holder.id != keep.id:
                holder.role_id = fallback.id if fallback is not None else None
        changed = True
    elif not holders:
        # self-heal: no account holds the system-admin role (legacy/manual data) →
        # promote the earliest enabled user so the console is not locked out.
        all_users = session.scalars(select(User).order_by(User.create_time.asc(), User.id.asc())).all()
        candidate = next((u for u in all_users if u.enabled), None)
        if candidate is not None:
            candidate.role_id = sys_role.id
            changed = True
    if changed:
        _commit(session)


def _commit(session: Session) -> None:
    try:
        session.commit()
    except IntegrityError as exc:
        session.rollback()
        raise ServiceError(409, "数据冲突：请检查名称或用户名是否重复", "duplicate_entry") from exc
    except SQLAlchemyError as exc:
        session.rollback()
        raise ServiceError(500, "保存失败，请稍后重试", "database_error") from exc


# ------------------------------------------------------- JWT access + refresh
JWT_ALGORITHM = "HS256"
JWT_ISSUER = "mediankb"
# v0.25 (F-12): explicit audience claim, validated on decode.
JWT_AUDIENCE = "mediankb"


def _ts(dt: datetime) -> int:
    """Naive-UTC datetime → unix seconds."""
    return int(dt.replace(tzinfo=timezone.utc).timestamp())


def create_access_token(
    user_id: str,
    session_id: str,
    *,
    secret: str,
    ttl: timedelta,
    now: datetime | None = None,
) -> tuple[str, int]:
    """Sign a short-lived HS256 access JWT; returns ``(token, expires_in seconds)``.

    ``sid`` is the refresh-session family id: the middleware checks that the
    session still exists (logout / password reset revoke access tokens at once).
    """
    issued = now or utcnow()
    expires_in = int(ttl.total_seconds())
    payload = {
        "sub": user_id,
        "sid": session_id,
        "type": "access",
        "iss": JWT_ISSUER,
        "aud": JWT_AUDIENCE,
        "iat": _ts(issued),
        "exp": _ts(issued) + expires_in,
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(payload, secret, algorithm=JWT_ALGORITHM), expires_in


def decode_access_token(token: str, *, secret: str) -> dict[str, Any] | None:
    if not token:
        return None
    try:
        payload = jwt.decode(
            token,
            secret,
            algorithms=[JWT_ALGORITHM],
            issuer=JWT_ISSUER,
            audience=JWT_AUDIENCE,
            options={"require": ["exp", "iat", "aud", "sub", "sid"]},
        )
    except jwt.PyJWTError:
        return None
    if payload.get("type") != "access":
        return None
    return payload


def _refresh_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


_dummy_hash: str | None = None


def _dummy_password_hash() -> str:
    """A hash of a random high-entropy string, verified for unknown/disabled users
    so that login timing does not reveal whether a username exists (F-07)."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = hash_password("mediankb-timing-equaliser-not-a-password")
    return _dummy_hash


def authenticate(session: Session, username: str, password: str) -> User | None:
    user = session.scalar(select(User).where(User.username == (username or "").strip()))
    if user is None:
        verify_password(password or "", _dummy_password_hash())
        return None
    if not user.enabled:
        verify_password(password or "", _dummy_password_hash())
        return None
    if not verify_password(password, user.password_hash):
        return None
    return user


def start_session(
    session: Session, user: User, *, ttl: timedelta = REFRESH_TOKEN_TTL
) -> tuple[str, UserSession]:
    """Create a refresh-token family; returns ``(raw refresh token, session row)``.

    Only sha256(refresh_token) is persisted. The row id is the stable ``sid``
    embedded in access JWTs.
    """
    refresh_token = secrets.token_urlsafe(48)
    now = utcnow()
    # Opportunistic cleanup of expired sessions.
    for stale in session.scalars(select(UserSession).where(UserSession.expires_at < now)).all():
        session.delete(stale)
    row = UserSession(user_id=user.id, refresh_hash=_refresh_hash(refresh_token), expires_at=now + ttl)
    session.add(row)
    user.last_login_time = now
    _commit(session)
    session.refresh(row)
    return refresh_token, row


def user_for_access_token(
    session: Session, token: str, *, secret: str
) -> tuple[User, UserSession] | None:
    """Verify a JWT access token + that its refresh session family is alive."""
    payload = decode_access_token(token, secret=secret)
    if payload is None:
        return None
    row = session.get(UserSession, str(payload.get("sid") or ""))
    if row is None:
        return None
    if row.user_id != str(payload.get("sub") or ""):
        return None
    if row.expires_at < utcnow():
        session.delete(row)
        session.commit()
        return None
    user = session.get(User, row.user_id)
    if user is None or not user.enabled:
        return None
    return user, row


def refresh_session(
    session: Session, refresh_token: str
) -> tuple[User, UserSession, str] | None:
    """Validate + rotate a refresh token. Returns ``(user, row, new_refresh)``.

    The old refresh token stops working immediately (hash is replaced).
    """
    if not refresh_token:
        return None
    row = session.scalar(select(UserSession).where(UserSession.refresh_hash == _refresh_hash(refresh_token)))
    if row is None:
        return None
    if row.expires_at < utcnow():
        session.delete(row)
        session.commit()
        return None
    user = session.get(User, row.user_id)
    if user is None or not user.enabled:
        return None
    new_token = secrets.token_urlsafe(48)
    row.refresh_hash = _refresh_hash(new_token)
    _commit(session)
    session.refresh(row)
    return user, row, new_token


def end_session(session: Session, session_id: str | None) -> None:
    if not session_id:
        return
    row = session.get(UserSession, session_id)
    if row is not None:
        session.delete(row)
        _commit(session)


def end_session_by_refresh(session: Session, refresh_token: str) -> None:
    if not refresh_token:
        return
    row = session.scalar(select(UserSession).where(UserSession.refresh_hash == _refresh_hash(refresh_token)))
    if row is not None:
        session.delete(row)
        _commit(session)


# ------------------------------------------------------------------ serializers
def permissions_for(session: Session, user: User) -> list[str]:
    if not user.role_id:
        return []
    role = session.get(Role, user.role_id)
    return list(role.permissions or []) if role is not None else []


def has_permission(permissions: list[str], key: str | None) -> bool:
    if not key:
        return True
    if "*" in (permissions or []):
        return True
    return key in expand_legacy_permissions(permissions)


def is_full_admin(permissions: list[str] | None) -> bool:
    """A role is an administrator role when it grants every permission key."""
    perms = set(permissions or [])
    if "*" in perms:
        return True
    return set(PERMISSION_KEYS) <= set(expand_legacy_permissions(perms))


def is_system_admin_role(role: Role | None) -> bool:
    """True only for the explicitly flagged protected 系统管理员 role (v0.24).

    Not based on ``name`` / full-permission heuristics: a normal built-in role
    (e.g. 普通成员) that happens to be granted every permission stays editable.
    """
    return bool(role is not None and role.is_system_admin)


def user_out(user: User, session: Session) -> dict[str, Any]:
    role = session.get(Role, user.role_id) if user.role_id else None
    return {
        "id": user.id,
        "username": user.username,
        "name": user.name or user.username,
        "email": user.email or "",
        "phone": user.phone or "",
        "enabled": bool(user.enabled),
        "role_id": user.role_id,
        "role_name": role.name if role is not None else "",
        "source": user.source or "system",
        "must_change_password": bool(getattr(user, "must_change_password", False)),
        "last_login_time": user.last_login_time,
        "create_time": user.create_time,
        "update_time": user.update_time,
    }


def role_out(role: Role, user_count: int = 0) -> dict[str, Any]:
    return {
        "id": role.id,
        "name": role.name,
        "description": role.description or "",
        "permissions": list(role.permissions or []),
        "builtin": bool(role.builtin),
        "user_count": user_count,
        "create_time": role.create_time,
        "update_time": role.update_time,
    }


# ---------------------------------------------------------------------- users
def _clean_permissions(raw: Any) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ServiceError(422, "permissions 必须是数组", "invalid_permissions")
    out: list[str] = []
    for item in raw:
        if item == "*":
            raise ServiceError(422, "通配权限只属于内置管理员角色", "invalid_permissions")
        if item in LEGACY_PERMISSION_MAP:
            # Backwards compatibility: a coarse module key expands to its actions.
            for key in LEGACY_PERMISSION_MAP[item]:
                if key not in out:
                    out.append(key)
            continue
        if item not in PERMISSION_KEYS:
            raise ServiceError(422, f"未知权限：{item}", "invalid_permissions")
        if item not in out:
            out.append(item)
    return [k for k in PERMISSION_KEYS if k in out]


def list_users(session: Session, query: str = "") -> list[dict[str, Any]]:
    q = (query or "").strip().lower()
    rows = session.scalars(select(User).order_by(User.create_time.asc(), User.id.asc())).all()
    if q:
        rows = [
            u for u in rows
            if q in (u.username or "").lower() or q in (u.name or "").lower() or q in (u.email or "").lower()
        ]
    return [user_out(u, session) for u in rows]


def _get_role(session: Session, role_id: str | None) -> Role | None:
    if not role_id:
        return None
    role = session.get(Role, role_id)
    if role is None:
        raise ServiceError(404, "角色不存在", "role_not_found")
    return role


def default_member_role(session: Session) -> Role | None:
    """Default role for new users: 普通成员, else the first non-admin role."""
    role = session.scalar(select(Role).where(Role.name == MEMBER_ROLE))
    if role is not None:
        return role
    for candidate in session.scalars(select(Role).order_by(Role.create_time.asc())).all():
        if not is_full_admin(candidate.permissions):
            return candidate
    return None


def create_user(
    session: Session,
    *,
    username: str,
    password: str,
    name: str = "",
    email: str = "",
    phone: str = "",
    role_id: str | None = None,
    enabled: bool = True,
) -> dict[str, Any]:
    username = (username or "").strip()
    if not username:
        raise ServiceError(422, "请填写用户名", "invalid_username")
    if session.scalar(select(User).where(User.username == username)) is not None:
        raise ServiceError(409, f"用户名已存在：{username}", "username_taken")
    validate_password_strength(password)
    role = _get_role(session, role_id) if role_id else default_member_role(session)
    if is_system_admin_role(role):
        raise ServiceError(422, "系统管理员只能通过「更换管理员」产生，不能直接创建", "system_role_protected")
    row = User(
        username=username,
        name=(name or "").strip() or username,
        password_hash=hash_password(password),
        email=(email or "").strip(),
        phone=(phone or "").strip(),
        enabled=bool(enabled),
        role_id=role.id if role is not None else None,
        source="system",
    )
    session.add(row)
    _commit(session)
    session.refresh(row)
    return user_out(row, session)


def update_user(
    session: Session, user: User, data: dict[str, Any], *, keep_session_id: str | None = None
) -> dict[str, Any]:
    if "name" in data and data["name"] is not None:
        user.name = str(data["name"]).strip() or user.username
    if "email" in data and data["email"] is not None:
        user.email = str(data["email"]).strip()
    if "phone" in data and data["phone"] is not None:
        user.phone = str(data["phone"]).strip()
    if "enabled" in data and data["enabled"] is not None:
        user.enabled = bool(data["enabled"])
    if "role_id" in data and data["role_id"] is not None:
        role = _get_role(session, data["role_id"])
        if role is not None and role.id != user.role_id:
            current_role = session.get(Role, user.role_id) if user.role_id else None
            if is_system_admin_role(role) or is_system_admin_role(current_role):
                raise ServiceError(422, "系统管理员角色的任免请使用「更换管理员」", "system_role_protected")
        user.role_id = role.id if role is not None else None
    if data.get("password"):
        validate_password_strength(data["password"])
        if verify_password(data["password"], user.password_hash):
            raise ServiceError(422, "新密码不能与原密码相同", "same_password")
        user.password_hash = hash_password(data["password"])
        user.must_change_password = keep_session_id is None
        # Reset other sessions; a self password change keeps the current session.
        for sess in session.scalars(select(UserSession).where(UserSession.user_id == user.id)).all():
            if sess.id != keep_session_id:
                session.delete(sess)
    _commit(session)
    session.refresh(user)
    return user_out(user, session)


def delete_user(session: Session, user: User) -> None:
    if is_system_admin_role(session.get(Role, user.role_id) if user.role_id else None):
        raise ServiceError(422, "系统管理员账号不可删除，请使用「更换管理员」", "system_role_protected")
    session.delete(user)
    _commit(session)


def transfer_system_admin(
    session: Session, *, actor: User, target_user_id: str, password: str
) -> User:
    """Replace the 系统管理员 holder with another enabled user.

    Only the holder of the protected 系统管理员 role may call this, and the
    actor's own password must be re-entered. The target becomes the only
    系统管理员; previous holders fall back to the member role. This is the
    *only* way to grant / revoke the protected system-admin role.
    """
    actor_role = session.get(Role, actor.role_id) if actor.role_id else None
    if not is_system_admin_role(actor_role):
        raise ServiceError(403, "只有系统管理员可以更换系统管理员", "system_admin_required")
    if not verify_password(password or "", actor.password_hash):
        raise ServiceError(422, "密码不正确", "invalid_password")
    target = session.get(User, target_user_id)
    if target is None:
        raise ServiceError(404, "用户不存在", "user_not_found")
    if not target.enabled:
        raise ServiceError(422, "目标用户已停用，请先启用后再更换", "target_disabled")
    admin_role = session.scalar(select(Role).where(Role.name == ADMIN_ROLE))
    if admin_role is None or not is_full_admin(admin_role.permissions):
        raise ServiceError(500, "系统管理员角色不存在或权限异常", "system_role_missing")
    if target.role_id == admin_role.id:
        raise ServiceError(422, "该用户已经是系统管理员", "already_system_admin")
    fallback = default_member_role(session)
    for user in session.scalars(select(User)).all():
        if user.role_id == admin_role.id and user.id != target.id:
            user.role_id = fallback.id if fallback is not None else None
            if user.name == ADMIN_ROLE:
                # display name "系统管理员" belonged to the role; demoted → show username
                user.name = user.username
    target.role_id = admin_role.id
    _commit(session)
    session.refresh(target)
    return target


def change_password(session: Session, user: User, *, old_password: str, new_password: str, keep_session_id: str | None = None) -> None:
    if not verify_password(old_password or "", user.password_hash):
        raise ServiceError(422, "原密码不正确", "invalid_old_password")
    validate_password_strength(new_password)
    if verify_password(new_password, user.password_hash):
        raise ServiceError(422, "新密码不能与原密码相同", "same_password")
    user.password_hash = hash_password(new_password)
    user.must_change_password = False
    for row in session.scalars(select(UserSession).where(UserSession.user_id == user.id)).all():
        if row.id != keep_session_id:
            session.delete(row)
    _commit(session)


# ---------------------------------------------------------------------- roles
def list_roles(session: Session) -> list[dict[str, Any]]:
    roles = session.scalars(select(Role).order_by(Role.create_time.asc(), Role.id.asc())).all()
    counts = dict(
        session.execute(
            select(User.role_id, func.count()).where(User.role_id.is_not(None)).group_by(User.role_id)
        ).all()
    )
    return [role_out(r, int(counts.get(r.id, 0))) for r in roles]


def create_role(session: Session, *, name: str, description: str = "", permissions: list[str] | None = None) -> dict[str, Any]:
    name = (name or "").strip()
    if not name:
        raise ServiceError(422, "请填写角色名称", "invalid_role_name")
    if session.scalar(select(Role).where(Role.name == name)) is not None:
        raise ServiceError(409, f"角色名已存在：{name}", "role_name_taken")
    row = Role(name=name, description=(description or "").strip(), permissions=_clean_permissions(permissions), builtin=False)
    session.add(row)
    _commit(session)
    session.refresh(row)
    return role_out(row, 0)


def update_role(session: Session, role: Role, data: dict[str, Any]) -> dict[str, Any]:
    if is_system_admin_role(role):
        raise ServiceError(422, "系统管理员角色受保护，不可编辑，只能更换系统管理员", "system_role_immutable")
    was_admin = is_full_admin(role.permissions)
    if "name" in data and data["name"] is not None:
        name = str(data["name"]).strip()
        if not name:
            raise ServiceError(422, "请填写角色名称", "invalid_role_name")
        duplicate = session.scalar(select(Role).where(Role.name == name, Role.id != role.id))
        if duplicate is not None:
            raise ServiceError(409, f"角色名已存在：{name}", "role_name_taken")
        role.name = name
    if "description" in data and data["description"] is not None:
        role.description = str(data["description"]).strip()
    if "permissions" in data and data["permissions"] is not None:
        role.permissions = _clean_permissions(data["permissions"])
    if was_admin and not is_full_admin(role.permissions):
        others = [
            r for r in session.scalars(select(Role)).all()
            if r.id != role.id and is_full_admin(r.permissions)
        ]
        if not others:
            session.rollback()
            raise ServiceError(422, "至少保留一个拥有全部权限的管理员角色", "last_admin_role")
    _commit(session)
    session.refresh(role)
    count = session.scalar(select(func.count()).select_from(User).where(User.role_id == role.id)) or 0
    return role_out(role, int(count))


def delete_role(session: Session, role: Role) -> None:
    if is_system_admin_role(role):
        raise ServiceError(422, "系统管理员角色受保护，不可删除，只能更换系统管理员", "system_role_immutable")
    count = session.scalar(select(func.count()).select_from(User).where(User.role_id == role.id)) or 0
    if count:
        raise ServiceError(409, "该角色下仍有用户，请先调整用户角色", "role_in_use")
    if is_full_admin(role.permissions):
        others = [
            r for r in session.scalars(select(Role)).all()
            if r.id != role.id and is_full_admin(r.permissions)
        ]
        if not others:
            raise ServiceError(422, "至少保留一个拥有全部权限的管理员角色", "last_admin_role")
    session.delete(role)
    _commit(session)


# ------------------------------------------------------------------ route map
def permission_for_path(method: str, path: str) -> str | None:
    """Map a /api path + HTTP method to the atomic permission key it needs.

    v0.21: atomic operation permissions (agents.publish, knowledge.document_upload,
    users.reset_password, ...). A few payload-dependent routes (PATCH /apps/{id},
    PATCH /users/{id}) return None here; their handlers call
    ``require_permission()`` for the exact action keys the payload implies.
    """
    p = path[len("/api"):] if path.startswith("/api") else path
    m = (method or "GET").upper()
    read = m in ("GET", "HEAD", "OPTIONS")

    if p in ("/meta", "/health"):
        return None
    if p.startswith("/auth/") or p == "/permissions":
        return None
    if p.startswith("/open/") or p.startswith("/providers"):
        return None

    # ------------------------------------------------------------------ agents
    if p == "/apps":
        return "agents.view" if read else "agents.create"
    if p.startswith("/apps/"):
        rest = p[len("/apps/"):]
        app_id, _, tail = rest.partition("/")
        if not app_id:
            return "agents.view"
        if tail == "":
            if read:
                return "agents.view"
            if m == "DELETE":
                return "agents.delete"
            return None  # PATCH: handler decides agents.edit / agents.publish
        if tail == "chat":
            return "agents.chat"
        if tail == "chat/records":
            return "agents.view"
        if tail == "conversations" or tail.startswith("conversations/"):
            if read:
                return "agents.view"
            return "agents.conversations"
        if tail == "workflow":
            return "agents.view" if read else "agents.workflow"
        if tail == "api-access":
            return "agents.api_view"
        if tail == "api-key":
            return "agents.api_manage"
        return "agents.view" if read else "agents.edit"
    if p == "/app-folders" or p.startswith("/app-folders/"):
        return "agents.view" if read else "agents.edit"

    # --------------------------------------------------------------- knowledge
    if p.startswith("/workspace/"):
        if "/chat/record" in p:
            return "records.view"
        parts = p.split("/")
        if len(parts) >= 4 and parts[3] == "knowledge":
            if len(parts) == 4 or (len(parts) == 5 and not parts[4]):
                return "knowledge.view" if read else "knowledge.create"
            tail = "/".join(parts[5:])
            if tail == "":
                if read:
                    return "knowledge.view"
                if m == "DELETE":
                    return "knowledge.delete"
                return "knowledge.edit"
            if tail in ("hit_test", "chat"):
                return "knowledge.retrieval"
            if tail == "reembed":
                return "knowledge.reembed"
            if tail in ("workflow", "convert-workflow"):
                return "knowledge.view" if read else "knowledge.workflow"
            if tail == "generate-questions":
                return "knowledge.question_manage"
            if tail in ("document", "document/upload"):
                return "knowledge.view" if read else "knowledge.document_upload"
            if tail == "documents/vectorize":
                return "knowledge.vectorize"
            if tail.startswith("document/"):
                if "/paragraph" in tail:
                    return "knowledge.view" if read else "knowledge.paragraph_edit"
                if read:
                    return "knowledge.view"
                if m == "DELETE":
                    return "knowledge.document_delete"
                return "knowledge.document_edit"
            return "knowledge.view" if read else "knowledge.edit"
        return "knowledge.view"

    # ------------------------------------------------------------------ models
    if p.startswith("/model-categories"):
        return "models.view"
    if p.startswith("/model-configs"):
        if p == "/model-configs":
            if read:
                return "models.view"
            return "models.create"
        if read:
            return "models.view"
        return "models.delete" if m == "DELETE" else "models.edit"
    if p.startswith("/credentials"):
        return "models.view" if read else "models.edit"

    # ------------------------------------------------------------------- tools
    if p.startswith("/tools/import"):
        return "tools.import"
    if p == "/tools":
        if read:
            return "tools.view"
        return "tools.create"
    if p.startswith("/tools/"):
        if read:
            return "tools.view"
        return "tools.delete" if m == "DELETE" else "tools.edit"
    if p == "/tool-folders" or p.startswith("/tool-folders/"):
        return "tools.view" if read else "tools.edit"
    if p.startswith("/tool-"):
        return "tools.view"

    # ------------------------------------------------------------------- users
    if p == "/users":
        if read:
            return "users.view"
        return "users.create"
    if p.startswith("/users/"):
        if m == "DELETE":
            return "users.delete"
        if m in ("PATCH", "PUT"):
            return None  # handler decides edit / enable / assign_role / reset_password
        return "users.view"

    # ------------------------------------------------------------------- roles
    if p == "/roles":
        if read:
            return None  # role list readable by any signed-in user (pickers)
        return "roles.create"
    if p.startswith("/roles/"):
        return "roles.delete" if m == "DELETE" else "roles.edit"

    # ---------------------------------------------------------- resource grants
    if p == "/resource-grants":
        if read:
            return "grants.view"
        return "grants.create"
    if p.startswith("/resource-grants/options"):
        return "grants.view"
    if p.startswith("/resource-grants/"):
        if read:
            return "grants.view"
        return "grants.delete" if m == "DELETE" else "grants.edit"

    # --------------------------------------------------------------- audit logs
    if p.startswith("/audit-logs"):
        return "audit.view"

    # -------------------------------------------------------- system admin transfer
    if p.startswith("/system-admin/"):
        return "roles.edit"

    # v0.25 (F-06): unknown /api routes are denied by default (fail closed).
    return UNMAPPED_PERMISSION


def resource_scope_for_path(method: str, path: str) -> tuple[str, str] | None:
    """Return ``(resource_type, resource_id)`` for resource-scoped routes.

    The exact action is the atomic permission key from ``permission_for_path``;
    the middleware requires a resource grant that contains that same key.
    """
    p = path[len("/api"):] if path.startswith("/api") else path
    if p.startswith("/apps/"):
        rest = p[len("/apps/"):]
        app_id, _, _tail = rest.partition("/")
        return ("agent", app_id) if app_id else None
    if p.startswith("/workspace/"):
        parts = p.split("/")
        if len(parts) >= 5 and parts[3] == "knowledge" and parts[4]:
            return ("knowledge", parts[4])
    return None
