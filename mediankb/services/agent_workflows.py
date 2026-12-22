"""Advanced-agent workflow definitions: validation and persistence.

Advanced agents (``app_type == "agent"``) carry a MaxKB-style workflow canvas
(nodes / edges / viewport) in the ``agent_workflow`` table. As with workflow
knowledge bases, this is an authored plan only; the execution engine is not
part of the runtime yet.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from ..errors import ServiceError
from ..models import AgentWorkflow, StudioApp, utcnow

MAX_NODES = 100
MAX_EDGES = 200
DEFAULT_MODEL_CATEGORIES = frozenset(
    {"llm", "tts", "asr", "vision", "image_generation", "text_to_video", "image_to_video", "rerank"}
)


def _require_advanced(app: StudioApp) -> None:
    if app.app_type != "agent":
        raise ServiceError(422, "只有高级智能体支持工作流画布", "agent_not_advanced")


def _validate_definition(definition: Any) -> dict[str, Any]:
    if not isinstance(definition, dict):
        raise ServiceError(422, "工作流定义必须是对象", "invalid_agent_workflow")
    nodes = definition.get("nodes")
    edges = definition.get("edges", [])
    if not isinstance(nodes, list) or not isinstance(edges, list):
        raise ServiceError(422, "nodes 与 edges 必须是列表", "invalid_agent_workflow")
    if len(nodes) > MAX_NODES or len(edges) > MAX_EDGES:
        raise ServiceError(422, "节点或连线数量超出上限（100 / 200）", "invalid_agent_workflow")
    node_ids: set[str] = set()
    has_start = False
    clean_nodes: list[dict[str, Any]] = []
    for node in nodes:
        if not isinstance(node, dict) or not isinstance(node.get("id"), str) or not node["id"].strip():
            raise ServiceError(422, "节点缺少合法 id", "invalid_agent_workflow")
        node_id = node["id"].strip()
        if node_id in node_ids:
            raise ServiceError(422, f"节点 id 重复：{node_id}", "invalid_agent_workflow")
        node_ids.add(node_id)
        node_type = str(node.get("type") or "custom").strip() or "custom"
        if node_type == "start":
            has_start = True
        position = node.get("position")
        if (
            not isinstance(position, dict)
            or not isinstance(position.get("x"), (int, float))
            or not isinstance(position.get("y"), (int, float))
        ):
            raise ServiceError(422, f"节点 {node_id} 缺少合法坐标", "invalid_agent_workflow")
        data = node.get("data")
        if data is not None and not isinstance(data, dict):
            raise ServiceError(422, f"节点 {node_id} 的 data 必须是对象", "invalid_agent_workflow")
        clean_nodes.append(
            {
                "id": node_id,
                "type": node_type,
                "position": {"x": float(position["x"]), "y": float(position["y"])},
                "data": dict(data) if isinstance(data, dict) else {},
                "collapsed": bool(node.get("collapsed", False)),
            }
        )
    if not has_start:
        raise ServiceError(422, "工作流缺少开始节点", "invalid_agent_workflow")
    clean_edges: list[dict[str, Any]] = []
    edge_ids: set[str] = set()
    for edge in edges:
        if not isinstance(edge, dict):
            raise ServiceError(422, "连线必须是对象", "invalid_agent_workflow")
        source, target = edge.get("source"), edge.get("target")
        if not isinstance(source, str) or not isinstance(target, str) or source not in node_ids or target not in node_ids:
            raise ServiceError(422, "连线引用了不存在的节点", "invalid_agent_workflow")
        if source == target:
            raise ServiceError(422, "连线不能连接节点自身", "invalid_agent_workflow")
        edge_id = str(edge.get("id") or f"edge-{len(clean_edges) + 1}").strip()
        if edge_id in edge_ids:
            raise ServiceError(422, f"连线 id 重复：{edge_id}", "invalid_agent_workflow")
        edge_ids.add(edge_id)
        clean_edges.append({"id": edge_id, "source": source, "target": target})
    viewport = definition.get("viewport")
    clean_viewport: dict[str, float] | None = None
    if isinstance(viewport, dict):
        try:
            clean_viewport = {
                "x": float(viewport.get("x", 0)),
                "y": float(viewport.get("y", 0)),
                "zoom": float(viewport.get("zoom", 1)),
            }
        except (TypeError, ValueError):
            clean_viewport = None
    defaults_raw = definition.get("default_models")
    clean_defaults: dict[str, str] = {}
    if defaults_raw is not None:
        if not isinstance(defaults_raw, dict):
            raise ServiceError(422, "default_models 必须是对象", "invalid_agent_workflow")
        for key, value in defaults_raw.items():
            if key not in DEFAULT_MODEL_CATEGORIES:
                raise ServiceError(422, f"不支持的默认模型类型：{key}", "invalid_agent_workflow")
            if not isinstance(value, str):
                raise ServiceError(422, "default_models 的值必须是模型配置 ID 字符串", "invalid_agent_workflow")
            value = value.strip()
            if len(value) > 64:
                raise ServiceError(422, "模型配置 ID 过长", "invalid_agent_workflow")
            if value:
                clean_defaults[key] = value
    return {
        "nodes": clean_nodes,
        "edges": clean_edges,
        "viewport": clean_viewport,
        "default_models": clean_defaults,
    }


def get_workflow(session: Session, app: StudioApp) -> dict[str, Any]:
    _require_advanced(app)
    row = session.get(AgentWorkflow, app.id)
    return {
        "app_id": app.id,
        "definition": row.definition if row is not None else None,
        "update_time": row.update_time if row is not None else None,
    }


def save_workflow(session: Session, app: StudioApp, definition: Any) -> dict[str, Any]:
    _require_advanced(app)
    clean = _validate_definition(definition)
    row = session.get(AgentWorkflow, app.id)
    if row is None:
        row = AgentWorkflow(app_id=app.id, definition=clean)
        session.add(row)
    else:
        row.definition = clean
    app.update_time = utcnow()
    try:
        session.commit()
    except Exception as exc:  # pragma: no cover - defensive
        session.rollback()
        raise ServiceError(500, "工作流定义保存失败，请稍后重试", "database_error") from exc
    session.refresh(row)
    return {
        "app_id": app.id,
        "definition": row.definition,
        "update_time": row.update_time,
    }
