"""Advanced-agent workflow runtime (v0.18).

Executes the authored canvas saved in ``agent_workflow``: start → knowledge
search → condition → LLM → reply. It is deliberately small: linear edges,
condition branches mapped to the node's outgoing edges in order, variable
interpolation ``{node_id:output_key}``. Nodes whose capability is still a
planning placeholder (TTS / image / video / tools / ...) raise 422 instead of
silently producing a wrong answer.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..config import Settings
from ..core.context import NO_EVIDENCE_ANSWER, build_evidence
from ..core.embeddings import Embedder
from ..core.providers import LLMClient, LLMError
from ..errors import ServiceError
from ..models import AgentWorkflow, ChatRecord, Knowledge, StudioApp, utcnow
from ..schemas import normalize_mode
from .agents import merge_agent_settings, render_prompt
from .chat import SYSTEM_PROMPT, _citations
from .locking import WRITE_LOCK
from .retrieval import hit_to_dict, search

MAX_STEPS = 40
_OUTPUT_RE = re.compile(r"\{([A-Za-z0-9_-]+):([A-Za-z0-9_]+)\}")


def interpolate(template: str, variables: dict[str, Any]) -> str:
    """Replace ``{node_id:output_key}`` placeholders with runtime values."""

    def repl(match: re.Match[str]) -> str:
        value = variables.get(f"{match.group(1)}:{match.group(2)}")
        if value is None:
            return ""
        if isinstance(value, (list, tuple)):
            return "\n".join(str(item) for item in value)
        return str(value)

    return _OUTPUT_RE.sub(repl, template or "")


def _condition_matches(operator: str, value: Any, expected: str) -> bool:
    if operator == "not_empty":
        return value not in (None, "", [], {}, ())
    if operator == "is_empty":
        return value in (None, "", [], {}, ())
    if operator == "contains":
        if isinstance(value, (list, tuple)):
            return any(expected in str(item) for item in value)
        return expected in str(value or "")
    if operator == "equals":
        if isinstance(value, (list, tuple)):
            return any(str(item) == expected for item in value)
        return str(value if value is not None else "") == expected
    return False


def run_advanced_agent(
    session: Session,
    *,
    app: StudioApp,
    question: str,
    settings: Settings,
    default_embedder: Embedder,
    default_llm: LLMClient | None,
    embedder_resolver: Callable[[str], Embedder] | None = None,
    llm_resolver: Callable[[str], LLMClient | None] | None = None,
    include_context: bool = False,
    conversation_id: str | None = None,
) -> dict[str, Any]:
    """Execute one question through the app's saved workflow and log the record."""
    started = time.perf_counter()
    row = session.get(AgentWorkflow, app.id)
    definition = row.definition if row is not None else None
    if not isinstance(definition, dict):
        raise ServiceError(422, "该高级智能体尚未保存工作流", "agent_workflow_missing")
    nodes = {
        str(node.get("id")): node
        for node in (definition.get("nodes") or [])
        if isinstance(node, dict) and node.get("id")
    }
    outgoing: dict[str, list[str]] = {}
    for edge in definition.get("edges") or []:
        if isinstance(edge, dict):
            outgoing.setdefault(str(edge.get("source")), []).append(str(edge.get("target")))
    cfg = merge_agent_settings(app.settings)
    defaults = definition.get("default_models") or {}
    start = next((node for node in nodes.values() if node.get("type") == "start"), None)
    if start is None:
        raise ServiceError(422, "工作流缺少开始节点", "invalid_agent_workflow")

    variables: dict[str, Any] = {"question": question, "data": ""}
    hits: list[Any] = []
    citations: list[dict[str, Any]] = []
    kb_ids: list[str] = []
    mode_used = normalize_mode(app.mode)
    llm_model: str | None = None
    answer: str | None = None
    status: str | None = None
    error: str | None = None
    prompt_text = ""

    cur: str | None = str(start.get("id"))
    steps = 0
    while cur and steps < MAX_STEPS:
        steps += 1
        node = nodes.get(cur)
        if node is None:
            break
        ntype = node.get("type")
        data = node.get("data") if isinstance(node.get("data"), dict) else {}

        if ntype == "start":
            variables[f"{cur}:question"] = question
            for param in data.get("params") or []:
                key = str((param or {}).get("key") or "").strip()
                if key and key != "question":
                    variables.setdefault(f"{cur}:{key}", str((param or {}).get("default") or ""))

        elif ntype == "kb_search":
            selected = [
                kid for kid in (data.get("knowledge_ids") or [])
                if isinstance(kid, str) and session.get(Knowledge, kid) is not None
            ]
            mode = normalize_mode(str(data.get("mode") or "blend"))
            try:
                top_k = int(data.get("top_k") or 5)
            except (TypeError, ValueError):
                top_k = 5
            top_k = max(1, min(top_k, settings.max_top_k))
            collected: list[Any] = []
            for kid in selected:
                kb_embedder = embedder_resolver(kid) if embedder_resolver is not None else default_embedder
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
            variables[f"{cur}:hits"] = hits
            variables[f"{cur}:context"] = context_text
            variables["data"] = context_text
            kb_ids = selected
            mode_used = mode

        elif ntype == "condition":
            targets = outgoing.get(cur, [])
            chosen: str | None = None
            for index, branch in enumerate(data.get("branches") or []):
                branch = branch if isinstance(branch, dict) else {}
                field = str(branch.get("field") or "")
                value = variables.get(field)
                if _condition_matches(
                    str(branch.get("operator") or "not_empty"), value, str(branch.get("value") or "")
                ):
                    if index < len(targets):
                        chosen = targets[index]
                    break
            cur = chosen
            continue

        elif ntype == "llm":
            model_id = str(data.get("model") or defaults.get("llm") or cfg.get("model_config_id") or "")
            llm = default_llm
            if model_id and llm_resolver is not None:
                llm = llm_resolver(model_id)
            context_text = str(variables.get("data") or "")
            system_template = str(data.get("system_prompt") or cfg.get("system_prompt") or "")
            system_text = render_prompt(system_template, data=context_text, question=question).strip()
            if not system_text and context_text:
                system_text = SYSTEM_PROMPT
            user_template = str(data.get("user_prompt") or "")
            if not user_template:
                user_template = cfg.get("user_prompt_kb") if context_text else cfg.get("user_prompt")
            user_text = render_prompt(
                str(user_template or question), data=context_text, question=question
            ).strip() or question
            messages: list[dict[str, str]] = []
            if system_text:
                messages.append({"role": "system", "content": system_text})
            messages.append({"role": "user", "content": user_text})
            prompt_text = "\n\n".join(f"[{m['role']}]\n{m['content']}" for m in messages)
            if llm is None:
                status = "no_llm"
                variables[f"{cur}:answer"] = ""
            else:
                llm_model = getattr(llm, "model", None) or llm_model
                try:
                    answer_text = llm.chat(messages)
                except LLMError as exc:
                    answer_text = None
                    error = str(exc)
                    status = "llm_error"
                except Exception as exc:  # provider adapters should raise LLMError; stay defensive
                    answer_text = None
                    error = f"无法连接 LLM 服务：{exc}"
                    status = "llm_error"
                if answer_text is not None:
                    answer = answer_text
                    variables[f"{cur}:answer"] = answer_text
                    status = "answered"

        elif ntype == "reply":
            rendered = interpolate(str(data.get("content") or ""), variables).strip()
            if rendered:
                answer = rendered
                status = "answered"
            break

        elif ntype == "base":
            pass

        else:
            raise ServiceError(
                422,
                f"工作流包含暂不支持执行的节点类型：{ntype or '未知'}",
                "agent_node_unsupported",
            )

        targets = outgoing.get(cur, [])
        cur = targets[0] if targets else None

    if status is None:
        if answer:
            status = "answered"
        else:
            status = "no_evidence"
            answer = NO_EVIDENCE_ANSWER

    elapsed_ms = round((time.perf_counter() - started) * 1000, 3)
    record = ChatRecord(
        app_id=app.id,
        conversation_id=conversation_id,
        question=question,
        answer=answer,
        answer_status=status,
        citations=citations,
        knowledge_ids=kb_ids,
        search_mode=mode_used,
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
        "answer_status": status,
        "citations": citations,
        "hits": [hit_to_dict(hit) for hit in hits],
        "search_mode": mode_used,
        "llm_model": llm_model,
        "elapsed_ms": elapsed_ms,
        "create_time": record.create_time,
        "prompt": prompt_text if include_context else None,
        "error": error,
    }
