"""AI 生成关联问题 (v0.17.0): call the LLM per paragraph, parse <question> tags."""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor, as_completed

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..core.providers import LLMClient, LLMError
from ..errors import ServiceError
from ..models import Document, Knowledge, Paragraph, utcnow

DEFAULT_QUESTION_PROMPT = """内容：{data}

请总结上面的内容，并根据内容总结生成 5 个问题。
回答要求：
- 请只输出问题；
- 请将每个问题放置<question></question>标签中。"""

QUESTION_RE = re.compile(r"<question>(.*?)</question>", re.IGNORECASE | re.DOTALL)
MAX_QUESTIONS_PER_PARAGRAPH = 30


def extract_questions(answer: str) -> list[str]:
    """Pull <question>…</question> items; whitespace collapsed, duplicates dropped."""
    questions: list[str] = []
    for match in QUESTION_RE.finditer(answer or ""):
        text = re.sub(r"\s+", " ", match.group(1)).strip()
        if not text:
            continue
        text = text[:500]
        if text not in questions:
            questions.append(text)
        if len(questions) >= MAX_QUESTIONS_PER_PARAGRAPH:
            break
    return questions


def generate_questions(
    session: Session,
    knowledge: Knowledge,
    *,
    document_ids: list[str],
    llm: LLMClient,
    prompt: str,
    only_unprocessed: bool = False,
    workers: int = 4,
) -> dict:
    """Generate related questions for paragraphs of the selected documents.

    ``document_ids`` empty = every document of this KB. ``only_unprocessed``
    targets only paragraphs whose ``questions`` list is still empty (retry).
    A single LLM failure does not abort the batch; results are summarised.
    """
    docs = list(
        session.scalars(select(Document).where(Document.knowledge_id == knowledge.id)).all()
    )
    by_doc = {doc.id: doc for doc in docs}
    if document_ids:
        requested = [str(item) for item in document_ids]
        missing = [item for item in requested if item not in by_doc]
        if missing:
            raise ServiceError(404, f"文档不存在：{missing[0]}", "document_not_found")
        docs = [by_doc[item] for item in requested]
    doc_ids = [doc.id for doc in docs]
    if not doc_ids:
        return {"documents": 0, "total": 0, "succeeded": 0, "failed": 0, "questions": 0, "failures": []}

    rows = list(
        session.scalars(
            select(Paragraph)
            .where(Paragraph.document_id.in_(doc_ids))
            .order_by(Paragraph.document_id, Paragraph.ordinal, Paragraph.id)
        ).all()
    )
    if only_unprocessed:
        rows = [row for row in rows if not (row.questions or [])]
    if not rows:
        return {
            "documents": len(doc_ids),
            "total": 0,
            "succeeded": 0,
            "failed": 0,
            "questions": 0,
            "failures": [],
        }

    tasks = [(row.id, row.ordinal, row.content) for row in rows]

    def ask(item):
        paragraph_id, ordinal, content = item
        filled = prompt.replace("{data}", content)
        try:
            answer = llm.chat([{"role": "user", "content": filled}])
            parsed = extract_questions(answer)
            if not parsed:
                return paragraph_id, ordinal, None, "模型输出中没有 <question> 标签"
            return paragraph_id, ordinal, parsed, None
        except LLMError as exc:
            return paragraph_id, ordinal, None, str(exc)
        except Exception as exc:  # defensive: one bad call must not abort the batch
            return paragraph_id, ordinal, None, f"调用 LLM 失败：{exc}"

    results = []
    pool_size = max(1, min(int(workers), len(tasks)))
    with ThreadPoolExecutor(max_workers=pool_size, thread_name_prefix="qgen") as pool:
        futures = [pool.submit(ask, item) for item in tasks]
        for future in as_completed(futures):
            results.append(future.result())

    by_id = {row.id: row for row in rows}
    succeeded = 0
    generated = 0
    failures: list[dict] = []
    now = utcnow()
    for paragraph_id, ordinal, parsed, error in results:
        if parsed is None:
            failures.append({"paragraph_id": paragraph_id, "ordinal": ordinal, "message": (error or "生成失败")[:300]})
            continue
        row = by_id[paragraph_id]
        row.questions = parsed
        row.update_time = now
        succeeded += 1
        generated += len(parsed)
    if succeeded:
        knowledge.update_time = now
        try:
            session.commit()
        except SQLAlchemyError as exc:
            session.rollback()
            raise ServiceError(500, "生成的问题保存失败，请稍后重试", "database_error") from exc
    return {
        "documents": len(doc_ids),
        "total": len(rows),
        "succeeded": succeeded,
        "failed": len(failures),
        "questions": generated,
        "failures": failures[:30],
    }
