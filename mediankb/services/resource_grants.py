"""Resource-level ACL on top of the module permissions (v0.21).

v0.21: a grant now carries an explicit set of **action keys** (e.g.
``agents.view`` / ``agents.chat`` / ``knowledge.document_upload``) per resource
instead of the binary view/manage level. A non-administrator can perform an
action on an agent or knowledge base only when

1. their role grants that module action key, AND
2. a ``resource_grant`` for their user or role matches the resource (or the
   ``*`` wildcard) and includes that action key.

Full administrators — roles holding every permission key — bypass resource
grants and see everything. Legacy ``level`` rows are migrated to the default
action sets at startup (``migrate_legacy_grants``).
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..errors import ServiceError
from ..models import Knowledge, ResourceGrant, Role, StudioApp, User
from . import auth as auth_service

SUBJECT_TYPES = {"role": "角色", "user": "用户"}
RESOURCE_TYPES = {"agent": "智能体", "knowledge": "知识库"}
LEVELS = {"view": "查看", "manage": "管理"}

_VIEW_ACTIONS: dict[str, list[str]] = {
    "agent": ["agents.view", "agents.chat", "agents.conversations"],
    "knowledge": ["knowledge.view", "knowledge.retrieval"],
}


def resource_actions(resource_type: str) -> list[str]:
    """All atomic action keys that apply to a resource type."""
    prefix = {"agent": "agents.", "knowledge": "knowledge."}.get(resource_type)
    if prefix is None:
        raise ServiceError(422, "resource_type 只能是 agent 或 knowledge", "invalid_grant")
    return [k for k in auth_service.PERMISSION_KEYS if k.startswith(prefix)]


def default_actions(resource_type: str, level: str = "view") -> list[str]:
    """Action set implied by a legacy ``level`` value."""
    keys = resource_actions(resource_type)
    if level == "manage":
        return list(keys)
    wanted = set(_VIEW_ACTIONS.get(resource_type, []))
    return [k for k in keys if k in wanted]


def level_for_actions(resource_type: str, actions: list[str]) -> str:
    """Derive the legacy ``level`` label from an action set (for display/back-compat)."""
    full = set(default_actions(resource_type, "manage"))
    return "manage" if full <= set(actions or []) else "view"


def _clean_actions(resource_type: str, actions: Any) -> list[str]:
    allowed = resource_actions(resource_type)
    if not isinstance(actions, list):
        raise ServiceError(422, "actions 必须是动作 key 数组", "invalid_grant")
    picked = {str(a) for a in actions}
    unknown = sorted(picked - set(allowed))
    if unknown:
        raise ServiceError(422, f"动作不属于该资源类型：{unknown[0]}", "invalid_grant")
    if not picked:
        raise ServiceError(422, "至少选择一个授权动作", "invalid_grant")
    # v0.24: every non-empty grant includes the module's "view" action as a
    # baseline, so a write-only grant (e.g. [agents.edit]) still lets the
    # resource appear in lists and open in the UI.
    picked.add("agents.view" if resource_type == "agent" else "knowledge.view")
    return [k for k in allowed if k in picked]


def _row_actions(row: ResourceGrant) -> list[str]:
    if row.actions is not None:
        return list(row.actions or [])
    return default_actions(row.resource_type, row.level)


def _commit(session: Session) -> None:
    try:
        session.commit()
    except SQLAlchemyError:
        session.rollback()
        raise ServiceError(500, "保存失败，请稍后重试", "database_error")


def _subject_pairs(user_id: str | None, role_id: str | None) -> set[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    if role_id:
        pairs.add(("role", role_id))
    if user_id:
        pairs.add(("user", user_id))
    return pairs


def allowed_ids(
    session: Session,
    *,
    user_id: str | None,
    role_id: str | None,
    permissions: list[str],
    resource_type: str,
) -> set[str] | None:
    """Return resource ids on which the user has at least one granted action."""
    if auth_service.is_full_admin(permissions):
        return None
    pairs = _subject_pairs(user_id, role_id)
    if not pairs:
        return set()
    perms = set(auth_service.expand_legacy_permissions(permissions))
    rows = session.scalars(select(ResourceGrant).where(ResourceGrant.resource_type == resource_type)).all()
    allowed: set[str] = set()
    for row in rows:
        if (row.subject_type, row.subject_id) not in pairs:
            continue
        if not (set(_row_actions(row)) & perms):
            continue
        if row.resource_id == "*":
            return None
        allowed.add(row.resource_id)
    return allowed


def can_access(
    session: Session,
    *,
    user_id: str | None,
    role_id: str | None,
    permissions: list[str],
    resource_type: str,
    resource_id: str,
    permission_key: str,
) -> bool:
    """True when the role has the action key AND a matching grant contains it."""
    if auth_service.is_full_admin(permissions):
        return True
    if not auth_service.has_permission(permissions, permission_key):
        return False
    pairs = _subject_pairs(user_id, role_id)
    if not pairs:
        return False
    rows = session.scalars(
        select(ResourceGrant).where(
            ResourceGrant.resource_type == resource_type,
            ResourceGrant.resource_id.in_([resource_id, "*"]),
        )
    ).all()
    for row in rows:
        if (row.subject_type, row.subject_id) not in pairs:
            continue
        if permission_key in _row_actions(row):
            return True
    return False


def _subject_name(session: Session, row: ResourceGrant) -> str:
    if row.subject_type == "role":
        obj = session.get(Role, row.subject_id)
        return obj.name if obj is not None else row.subject_id
    obj = session.get(User, row.subject_id)
    return (obj.name or obj.username) if obj is not None else row.subject_id


def _resource_name(session: Session, row: ResourceGrant) -> str:
    if row.resource_id == "*":
        return f"全部{RESOURCE_TYPES.get(row.resource_type, row.resource_type)}"
    if row.resource_type == "agent":
        obj = session.get(StudioApp, row.resource_id)
        return obj.name if obj is not None else row.resource_id
    if row.resource_type == "knowledge":
        obj = session.get(Knowledge, row.resource_id)
        return obj.name if obj is not None else row.resource_id
    return row.resource_id


def grant_out(session: Session, row: ResourceGrant) -> dict[str, Any]:
    actions = _row_actions(row)
    return {
        "id": row.id,
        "subject_type": row.subject_type,
        "subject_id": row.subject_id,
        "subject_name": _subject_name(session, row),
        "resource_type": row.resource_type,
        "resource_id": row.resource_id,
        "resource_name": _resource_name(session, row),
        "level": level_for_actions(row.resource_type, actions),
        "actions": actions,
        "create_time": row.create_time,
        "update_time": row.update_time,
    }


def list_grants(session: Session) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(ResourceGrant).order_by(ResourceGrant.create_time.asc(), ResourceGrant.id.asc())
    ).all()
    return [grant_out(session, row) for row in rows]


def create_grant(
    session: Session,
    *,
    subject_type: str,
    subject_id: str,
    resource_type: str,
    resource_id: str,
    level: str = "view",
    actions: list[str] | None = None,
) -> dict[str, Any]:
    if subject_type not in SUBJECT_TYPES:
        raise ServiceError(422, "subject_type 只能是 role 或 user", "invalid_grant")
    if resource_type not in RESOURCE_TYPES:
        raise ServiceError(422, "resource_type 只能是 agent 或 knowledge", "invalid_grant")
    if actions is not None:
        cleaned = _clean_actions(resource_type, actions)
    else:
        if level not in LEVELS:
            raise ServiceError(422, "level 只能是 view 或 manage", "invalid_grant")
        cleaned = default_actions(resource_type, level)
    subject_model = Role if subject_type == "role" else User
    if session.get(subject_model, subject_id) is None:
        raise ServiceError(404, "授权对象不存在", "grant_subject_not_found")
    if resource_id != "*":
        model = StudioApp if resource_type == "agent" else Knowledge
        if session.get(model, resource_id) is None:
            raise ServiceError(404, "授权的资源不存在", "grant_resource_not_found")
    existing = session.scalar(
        select(ResourceGrant).where(
            ResourceGrant.subject_type == subject_type,
            ResourceGrant.subject_id == subject_id,
            ResourceGrant.resource_type == resource_type,
            ResourceGrant.resource_id == resource_id,
        )
    )
    if existing is not None:
        existing.actions = cleaned
        existing.level = level_for_actions(resource_type, cleaned)
        _commit(session)
        session.refresh(existing)
        return grant_out(session, existing)
    row = ResourceGrant(
        subject_type=subject_type,
        subject_id=subject_id,
        resource_type=resource_type,
        resource_id=resource_id,
        level=level_for_actions(resource_type, cleaned),
        actions=cleaned,
    )
    session.add(row)
    _commit(session)
    session.refresh(row)
    return grant_out(session, row)


def update_grant(
    session: Session,
    row: ResourceGrant,
    *,
    level: str | None = None,
    actions: list[str] | None = None,
) -> dict[str, Any]:
    if actions is not None:
        cleaned = _clean_actions(row.resource_type, actions)
        row.actions = cleaned
        row.level = level_for_actions(row.resource_type, cleaned)
    elif level is not None:
        if level not in LEVELS:
            raise ServiceError(422, "level 只能是 view 或 manage", "invalid_grant")
        row.actions = default_actions(row.resource_type, level)
        row.level = level_for_actions(row.resource_type, row.actions)
    else:
        raise ServiceError(422, "请提供 actions 或 level", "invalid_grant")
    _commit(session)
    session.refresh(row)
    return grant_out(session, row)


def delete_grant(session: Session, row: ResourceGrant) -> None:
    session.delete(row)
    _commit(session)


def delete_subject_grants(session: Session, *, subject_type: str, subject_id: str) -> None:
    """Remove a user's / role's grants inside the caller's transaction."""
    session.execute(
        delete(ResourceGrant).where(
            ResourceGrant.subject_type == subject_type, ResourceGrant.subject_id == subject_id
        )
    )


def delete_resource_grants(session: Session, *, resource_type: str, resource_id: str) -> None:
    """Remove grants pointing at a deleted resource inside the caller's transaction."""
    session.execute(
        delete(ResourceGrant).where(
            ResourceGrant.resource_type == resource_type, ResourceGrant.resource_id == resource_id
        )
    )


def resource_options(session: Session, resource_type: str) -> list[dict[str, str]]:
    if resource_type == "agent":
        rows = session.scalars(select(StudioApp).order_by(StudioApp.name.asc())).all()
    elif resource_type == "knowledge":
        rows = session.scalars(select(Knowledge).order_by(Knowledge.name.asc())).all()
    else:
        raise ServiceError(422, "resource_type 只能是 agent 或 knowledge", "invalid_grant")
    return [{"id": row.id, "name": row.name} for row in rows]


def ensure_default_grants(session: Session) -> None:
    """First-run seed: built-in 普通成员 keeps access to all agents / knowledge.

    Only runs when the grants table is empty, so an administrator can freely
    replace or delete these defaults later without them coming back on restart.
    """
    existing = session.scalar(select(func.count()).select_from(ResourceGrant)) or 0
    if existing:
        return
    role = session.scalar(select(Role).where(Role.name == auth_service.MEMBER_ROLE))
    if role is None:
        return
    rows = []
    for resource_type in ("agent", "knowledge"):
        rows.append(
            ResourceGrant(
                subject_type="role",
                subject_id=role.id,
                resource_type=resource_type,
                resource_id="*",
                level="manage",
                actions=default_actions(resource_type, "manage"),
            )
        )
    session.add_all(rows)
    _commit(session)


def migrate_legacy_grants(session: Session) -> int:
    """v0.20 level-based grants → v0.21 default action sets (idempotent)."""
    rows = session.scalars(select(ResourceGrant).where(ResourceGrant.actions.is_(None))).all()
    changed = 0
    for row in rows:
        if row.resource_type not in RESOURCE_TYPES:
            continue
        row.actions = default_actions(row.resource_type, row.level)
        row.level = level_for_actions(row.resource_type, row.actions)
        changed += 1
    if changed:
        _commit(session)
    return changed
