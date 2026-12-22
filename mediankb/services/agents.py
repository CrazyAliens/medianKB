"""Simple-agent (简易智能体) settings, grounded chat runtime and chat logs (v0.12.0).

A simple agent is a ``StudioApp`` row whose ``settings`` JSON stores the MaxKB-like
configuration: AI model, system / user prompts, history window, linked knowledge
bases and registered skill / tool / MCP / agent references.

Executable today: model choice, prompt templates (``{data}`` / ``{question}``),
linked knowledge bases, history window, opening remarks (UI only) and publish state.
Registered MCP / tools / Skills / agents, long-term memory, thinking output and
voice are stored for later versions and never executed here.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..config import Settings
from ..core.context import NO_EVIDENCE_ANSWER, build_evidence
from ..core.embeddings import Embedder
from ..core.providers import LLMClient, LLMError
from ..errors import ServiceError
from ..models import ChatRecord, Knowledge, ModelConfig, StudioApp, ToolConfig, utcnow
from ..schemas import normalize_mode
from .chat import SYSTEM_PROMPT, _citations
from .locking import WRITE_LOCK
from .retrieval import hit_to_dict, search

DEFAULT_KB_PROMPT = "已知信息：{data}\n用户问题：{question}\n回答要求：\n- 请使用中文回答用户问题"

AGENT_DEFAULT_SETTINGS: dict[str, Any] = {
    "model_config_id": "",
    "system_prompt": "",
    "user_prompt": "{question}",
    "user_prompt_kb": DEFAULT_KB_PROMPT,
    "history_count": 0,
    "long_term_memory": False,
    "knowledge_ids": [],
    "mcp_ids": [],
    "tool_ids": [],
    "skill_ids": [],
    "agent_ids": [],
    "output_execution_process": False,
    "opening_remarks": "",
    "output_thinking": False,
    "voice_input": False,
    "voice_playback": False,
}

_TEXT_LIMITS = {
    "system_prompt": 8000,
    "user_prompt": 8000,
    "user_prompt_kb": 8000,
    "opening_remarks": 4000,
}
_BOOL_KEYS = (
    "long_term_memory",
    "output_execution_process",
    "output_thinking",
    "voice_input",
    "voice_playback",
)
_LIST_KEYS = ("knowledge_ids", "mcp_ids", "tool_ids", "skill_ids", "agent_ids")
_TOOL_GROUP_TYPES = {
    "mcp_ids": {"mcp"},
    "tool_ids": {"tool", "workflow", "data_source"},
    "skill_ids": {"skills"},
}
_VAR_RE = re.compile(r"\{(data|question|memory)\}")


def default_agent_settings() -> dict[str, Any]:
    return {key: (list(value) if isinstance(value, list) else value) for key, value in AGENT_DEFAULT_SETTINGS.items()}


def merge_agent_settings(raw: Any) -> dict[str, Any]:
    """Lenient view of stored settings (fills defaults for old rows)."""
    out = default_agent_settings()
    if not isinstance(raw, dict):
        return out
    for key, default in out.items():
        if key not in raw or raw[key] is None:
            continue
        value = raw[key]
        if isinstance(default, list):
            if isinstance(value, list):
                out[key] = [str(item) for item in value if isinstance(item, (str, int))]
        elif isinstance(default, bool):
            out[key] = bool(value)
        elif isinstance(default, int):
            try:
                out[key] = int(value)
            except (TypeError, ValueError):
                pass
        else:
            out[key] = str(value)
    return out


def normalize_agent_settings(
    session: Session, raw: Any, *, app_id: str | None = None
) -> dict[str, Any]:
    """Validate and normalise settings submitted by the console (422 on bad input)."""
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ServiceError(422, "settings 必须是对象", "invalid_agent_settings")
    out = default_agent_settings()
    for key, limit in _TEXT_LIMITS.items():
        value = raw.get(key, out[key])
        if value is None:
            value = ""
        if not isinstance(value, str):
            raise ServiceError(422, f"{key} 必须是字符串", "invalid_agent_settings")
        if len(value) > limit:
            raise ServiceError(422, f"{key} 不能超过 {limit} 个字符", "invalid_agent_settings")
        out[key] = value
    model_id = raw.get("model_config_id", "") or ""
    if model_id:
        if not isinstance(model_id, str):
            raise ServiceError(422, "model_config_id 必须是字符串", "invalid_agent_settings")
        row = session.get(ModelConfig, model_id)
        if row is None or row.category != "llm":
            raise ServiceError(422, "所选 AI 模型不存在或不是大语言模型配置", "agent_model_invalid")
        if not row.enabled:
            raise ServiceError(422, "所选 AI 模型已停用，请重新选择", "agent_model_disabled")
        out["model_config_id"] = model_id
    if "history_count" in raw and raw["history_count"] is not None:
        try:
            count = int(raw["history_count"])
        except (TypeError, ValueError) as exc:
            raise ServiceError(422, "历史聊天记录需要是 0–20 的整数", "invalid_agent_settings") from exc
        if count < 0 or count > 20:
            raise ServiceError(422, "历史聊天记录需要是 0–20 的整数", "invalid_agent_settings")
        out["history_count"] = count
    for key in _BOOL_KEYS:
        out[key] = bool(raw.get(key, False))
    kb_models: dict[str, str] = {}
    for key in _LIST_KEYS:
        value = raw.get(key)
        if value is None:
            continue
        if not isinstance(value, list):
            raise ServiceError(422, f"{key} 必须是数组", "invalid_agent_settings")
        cleaned: list[str] = []
        for item in value:
            if not isinstance(item, str) or not item.strip():
                raise ServiceError(422, f"{key} 只能包含记录 ID", "invalid_agent_settings")
            item = item.strip()
            if item in cleaned:
                continue
            if key == "knowledge_ids":
                knowledge = session.get(Knowledge, item)
                if knowledge is None:
                    raise ServiceError(404, f"知识库不存在：{item}", "knowledge_not_found")
                kb_models[item] = knowledge.embedding_model
            elif key == "agent_ids":
                if item == app_id or session.get(StudioApp, item) is None:
                    raise ServiceError(422, f"关联的智能体不存在：{item}", "invalid_agent_settings")
            else:
                tool = session.get(ToolConfig, item)
                if tool is None or tool.tool_type not in _TOOL_GROUP_TYPES[key]:
                    raise ServiceError(422, f"关联记录不存在或类型不匹配：{item}", "invalid_agent_settings")
            cleaned.append(item)
        out[key] = cleaned[:50]
    distinct_models = sorted({model for model in kb_models.values() if model})
    if len(distinct_models) > 1:
        detail = "、".join(f"{kb_id}={kb_models[kb_id]}" for kb_id in kb_models)
        raise ServiceError(
            422,
            f"关联的知识库使用了不同的向量模型（{detail}）。"
            "请只选择使用同一向量模型的知识库，或先把它们重新向量化到同一模型。",
            "agent_kb_model_mismatch",
        )
    return out


def render_prompt(template: str, *, data: str = "", question: str = "", memory: str = "") -> str:
    values = {"data": data, "question": question, "memory": memory}
    return _VAR_RE.sub(lambda m: values[m.group(1)], template or "")


def detach_agent_references(
    session: Session,
    *,
    knowledge_id: str | None = None,
    tool_id: str | None = None,
    agent_id: str | None = None,
    model_config_id: str | None = None,
) -> int:
    """Remove a deleted object's id from every agent's settings in this transaction.

    Keeps the ``knowledge_id`` shortcut column in sync with ``knowledge_ids``.
    The caller is responsible for committing / deleting the referenced row.
    """
    if not any((knowledge_id, tool_id, agent_id, model_config_id)):
        return 0
    changed = 0
    for row in session.scalars(select(StudioApp)).all():
        settings = merge_agent_settings(row.settings)
        before = (
            list(settings["knowledge_ids"]),
            list(settings["mcp_ids"]),
            list(settings["tool_ids"]),
            list(settings["skill_ids"]),
            list(settings["agent_ids"]),
            settings["model_config_id"],
            row.knowledge_id,
        )
        if tool_id:
            for key in ("mcp_ids", "tool_ids", "skill_ids"):
                if tool_id in settings[key]:
                    settings[key] = [item for item in settings[key] if item != tool_id]
        if agent_id and agent_id in settings["agent_ids"]:
            settings["agent_ids"] = [item for item in settings["agent_ids"] if item != agent_id]
        if model_config_id and settings["model_config_id"] == model_config_id:
            settings["model_config_id"] = ""
        if knowledge_id:
            if knowledge_id in settings["knowledge_ids"]:
                settings["knowledge_ids"] = [item for item in settings["knowledge_ids"] if item != knowledge_id]
            if row.knowledge_id == knowledge_id:
                row.knowledge_id = settings["knowledge_ids"][0] if settings["knowledge_ids"] else None
        after = (
            list(settings["knowledge_ids"]),
            list(settings["mcp_ids"]),
            list(settings["tool_ids"]),
            list(settings["skill_ids"]),
            list(settings["agent_ids"]),
            settings["model_config_id"],
            row.knowledge_id,
        )
        if after != before:
            row.settings = settings
            changed += 1
    if changed:
        session.flush()
    return changed


def _record_dict(row: ChatRecord) -> dict[str, Any]:
    return {
        "id": row.id,
        "question": row.question,
        "answer": row.answer,
        "answer_status": row.answer_status,
        "citations": row.citations or [],
        "knowledge_ids": row.knowledge_ids or [],
        "app_id": row.app_id,
        "search_mode": row.search_mode,
        "llm_model": row.llm_model,
        "elapsed_ms": row.elapsed_ms,
        "create_time": row.create_time,
    }


def list_agent_records(session: Session, app_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
    rows = session.scalars(
        select(ChatRecord)
        .where(ChatRecord.app_id == app_id)
        .order_by(ChatRecord.create_time.desc(), ChatRecord.id.desc())
        .limit(limit)
    ).all()
    return [_record_dict(row) for row in rows]


def agent_chat(
    session: Session,
    *,
    app: StudioApp,
    question: str,
    settings: Settings,
    embedder: Embedder,
    embedder_resolver: Callable[[str], Embedder] | None = None,
    llm: LLMClient | None = None,
    include_context: bool = False,
    conversation_id: str | None = None,
) -> dict[str, Any]:
    """Answer one question with the simple agent's prompts / linked KBs / history."""
    started = time.perf_counter()
    cfg = merge_agent_settings(app.settings)
    mode = normalize_mode(app.mode)
    top_k = max(1, min(int(app.top_k or 5), settings.max_top_k))
    kb_ids = [kid for kid in cfg["knowledge_ids"] if session.get(Knowledge, kid) is not None]
    if not kb_ids and app.knowledge_id and session.get(Knowledge, app.knowledge_id) is not None:
        kb_ids = [app.knowledge_id]
    use_kb = bool(kb_ids)

    hits: list[Any] = []
    citations: list[dict[str, Any]] = []
    context_text = ""
    if use_kb:
        collected: list[Any] = []
        for kid in kb_ids:
            kb_embedder = embedder_resolver(kid) if embedder_resolver is not None else embedder
            found, _counts = search(
                session,
                knowledge_id=kid,
                query=question,
                mode=mode,
                top_k=top_k,
                settings=settings,
                embedder=kb_embedder,
            )
            collected.extend(found)
        collected.sort(key=lambda hit: hit.score, reverse=True)
        hits = collected[:top_k]
        evidence = build_evidence(
            hits, max_chars=settings.context_max_chars, max_chunks=settings.context_max_chunks
        )
        citations = _citations(hits, evidence)
        context_text = "\n\n".join(block for _, block in evidence)

    template = cfg["user_prompt_kb"] if use_kb else cfg["user_prompt"]
    system_text = render_prompt(cfg["system_prompt"], data=context_text, question=question).strip()
    if not system_text and use_kb:
        system_text = SYSTEM_PROMPT
    user_text = render_prompt(template, data=context_text, question=question).strip() or question

    messages: list[dict[str, str]] = []
    if system_text:
        messages.append({"role": "system", "content": system_text})
    history_count = cfg["history_count"]
    if history_count > 0:
        history_query = select(ChatRecord).where(
            ChatRecord.app_id == app.id,
            ChatRecord.answer.is_not(None),
            ChatRecord.answer_status == "answered",
        )
        if conversation_id:
            history_query = history_query.where(ChatRecord.conversation_id == conversation_id)
        prior = session.scalars(
            history_query
            .order_by(ChatRecord.create_time.desc(), ChatRecord.id.desc())
            .limit(history_count)
        ).all()
        for row in reversed(prior):
            messages.append({"role": "user", "content": row.question})
            messages.append({"role": "assistant", "content": row.answer or ""})
    messages.append({"role": "user", "content": user_text})

    answer: str | None = None
    answer_status: str
    llm_model: str | None = None
    error: str | None = None
    if use_kb and not hits:
        answer = NO_EVIDENCE_ANSWER
        answer_status = "no_evidence"
    elif llm is None:
        answer_status = "no_llm"
    else:
        llm_model = getattr(llm, "model", None)
        try:
            answer = llm.chat(messages)
            answer_status = "answered"
        except LLMError as exc:
            error = str(exc)
            answer_status = "llm_error"
        except Exception as exc:  # provider adapters only raise LLMError, stay defensive
            error = f"无法连接 LLM 服务：{exc}"
            answer_status = "llm_error"

    elapsed_ms = round((time.perf_counter() - started) * 1000, 3)
    record = ChatRecord(
        app_id=app.id,
        conversation_id=conversation_id,
        question=question,
        answer=answer,
        answer_status=answer_status,
        citations=citations,
        knowledge_ids=kb_ids,
        search_mode=mode,
        llm_model=llm_model,
        elapsed_ms=elapsed_ms,
        create_time=utcnow(),
    )
    with WRITE_LOCK:
        try:
            session.add(record)
            session.commit()
        except SQLAlchemyError:
            session.rollback()
            raise ServiceError(500, "问答已生成但记录写入失败", "database_error")
    return {
        "id": record.id,
        "question": question,
        "answer": answer,
        "answer_status": answer_status,
        "citations": citations,
        "hits": [hit_to_dict(hit) for hit in hits],
        "search_mode": mode,
        "llm_model": llm_model,
        "elapsed_ms": elapsed_ms,
        "create_time": record.create_time,
        "prompt": "\n\n".join(f"[{m['role']}]\n{m['content']}" for m in messages)
        if include_context
        else None,
        "error": error,
    }
