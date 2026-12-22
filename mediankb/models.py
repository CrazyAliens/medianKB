"""Relational model for the MaxKB knowledge / document / paragraph / embedding chain.

The table layout mirrors MaxKB 2.0's core entities:

* ``knowledge``   one knowledge base
* ``document``    one source document inside a knowledge base
* ``paragraph``   one retrieved paragraph (a heading-bounded Markdown chunk)
* ``embedding``   one embedded unit with its model, dimension and float32 vector
* ``posting``     term frequencies for BM25, keyed by paragraph and term
* ``chat_record`` one question / answer / citation trace for auditing

Deleting a knowledge base or document cascades through every derived table via
``ON DELETE CASCADE`` (SQLite ``PRAGMA foreign_keys=ON`` is set per connection).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def _uuid() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    """Naive UTC timestamp (SQLite has no timezone type)."""
    return datetime.now(UTC).replace(tzinfo=None)


class TimestampMixin:
    create_time: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)
    update_time: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=False)


class Knowledge(TimestampMixin, Base):
    __tablename__ = "knowledge"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    desc: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    type: Mapped[str] = mapped_column(String(32), nullable=False, default="document")
    scope: Mapped[str] = mapped_column(String(32), nullable=False, default="WORKSPACE")
    embedding_model: Mapped[str] = mapped_column(String(200), nullable=False)
    file_count_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=50)
    max_files_per_upload: Mapped[int] = mapped_column(Integer, nullable=False, default=50)
    max_file_size_mb: Mapped[float | None] = mapped_column(Float, nullable=True)
    meta: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    documents: Mapped[list[Document]] = relationship(
        back_populates="knowledge", cascade="all, delete-orphan", passive_deletes=True
    )


class Document(TimestampMixin, Base):
    __tablename__ = "document"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    knowledge_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    char_length: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="success")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    hit_handling_method: Mapped[str] = mapped_column(String(32), nullable=False, default="optimization")
    directly_return_similarity: Mapped[float] = mapped_column(Float, nullable=False, default=0.9)
    meta: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)

    knowledge: Mapped[Knowledge] = relationship(back_populates="documents")
    paragraphs: Mapped[list[Paragraph]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="Paragraph.ordinal",
    )


class Paragraph(TimestampMixin, Base):
    __tablename__ = "paragraph"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    knowledge_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge.id", ondelete="CASCADE"), nullable=False, index=True
    )
    document_id: Mapped[str] = mapped_column(
        ForeignKey("document.id", ondelete="CASCADE"), nullable=False, index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    title: Mapped[str] = mapped_column(String(512), nullable=False, default="")
    heading_path: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    hit_num: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, default="paragraph")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="success")
    # v0.17.0: AI-generated / manually added related questions (FAQ links).
    questions: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)

    document: Mapped[Document] = relationship(back_populates="paragraphs")
    embeddings: Mapped[list[Embedding]] = relationship(
        back_populates="paragraph", cascade="all, delete-orphan", passive_deletes=True
    )
    postings: Mapped[list[Posting]] = relationship(
        back_populates="paragraph", cascade="all, delete-orphan", passive_deletes=True
    )

    @property
    def heading(self) -> str:
        return " > ".join(self.heading_path or [])


class Embedding(Base):
    __tablename__ = "embedding"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    knowledge_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge.id", ondelete="CASCADE"), nullable=False, index=True
    )
    document_id: Mapped[str] = mapped_column(
        ForeignKey("document.id", ondelete="CASCADE"), nullable=False, index=True
    )
    paragraph_id: Mapped[str] = mapped_column(
        ForeignKey("paragraph.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, default="paragraph")
    model: Mapped[str] = mapped_column(String(200), nullable=False)
    dim: Mapped[int] = mapped_column(Integer, nullable=False)
    vector: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    create_time: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False)

    paragraph: Mapped[Paragraph] = relationship(back_populates="embeddings")


class Posting(Base):
    __tablename__ = "posting"

    paragraph_id: Mapped[str] = mapped_column(
        ForeignKey("paragraph.id", ondelete="CASCADE"), primary_key=True
    )
    term: Mapped[str] = mapped_column(String(64), primary_key=True)
    tf: Mapped[int] = mapped_column(Integer, nullable=False)

    paragraph: Mapped[Paragraph] = relationship(back_populates="postings")


Index("ix_posting_term", Posting.term)
Index("ix_embedding_kb_model", Embedding.knowledge_id, Embedding.model, Embedding.is_active)


class ChatRecord(Base):
    __tablename__ = "chat_record"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    question: Mapped[str] = mapped_column(Text, nullable=False)
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    answer_status: Mapped[str] = mapped_column(String(32), nullable=False)
    citations: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    knowledge_ids: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    app_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    conversation_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    search_mode: Mapped[str] = mapped_column(String(32), nullable=False, default="hybrid")
    llm_model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    elapsed_ms: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    create_time: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=False, index=True)


class AgentConversation(TimestampMixin, Base):
    """One chat conversation in an agent's standalone chat window.

    Chat records carry ``conversation_id``; a conversation's title is taken
    from its first question and its ``update_time`` tracks the latest message.
    """

    __tablename__ = "agent_conversation"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    app_id: Mapped[str] = mapped_column(
        ForeignKey("studio_app.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False, default="")


class Role(TimestampMixin, Base):
    """A role: a named set of console permission keys. ``["*"]`` = everything."""

    __tablename__ = "app_role"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    description: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    permissions: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    builtin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # v0.24: explicit marker for the protected 系统管理员 role (unique account).
    is_system_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class User(TimestampMixin, Base):
    """A console user account; passwords are stored as PBKDF2 hashes only."""

    __tablename__ = "app_user"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    username: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    password_hash: Mapped[str] = mapped_column(String(300), nullable=False)
    email: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    phone: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    role_id: Mapped[str | None] = mapped_column(
        ForeignKey("app_role.id", ondelete="SET NULL"), nullable=True, index=True
    )
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="system")
    # v0.25 (F-09): true for a freshly bootstrapped admin created with the default weak password.
    must_change_password: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    last_login_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class UserSession(Base):
    """Refresh-token session family (v0.19 JWT access + refresh).

    ``id`` is a stable session id embedded in access JWTs as the ``sid`` claim.
    The raw refresh token is never stored: keys are looked up by
    ``refresh_hash = sha256(refresh_token)`` and rotate on every refresh.
    """

    __tablename__ = "user_session"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(
        ForeignKey("app_user.id", ondelete="CASCADE"), nullable=False, index=True
    )
    refresh_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    create_time: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)


class ResourceGrant(TimestampMixin, Base):
    """Resource-level ACL grant: a role or user gets view/manage on an agent or KB.

    ``resource_id == "*"`` grants every resource of that type. Full
    administrators (roles holding every permission key) bypass these grants.
    """

    __tablename__ = "resource_grant"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    subject_type: Mapped[str] = mapped_column(String(16), nullable=False)  # role | user
    subject_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    resource_type: Mapped[str] = mapped_column(String(24), nullable=False, index=True)  # agent | knowledge
    resource_id: Mapped[str] = mapped_column(String(36), nullable=False)  # specific id or '*'
    level: Mapped[str] = mapped_column(String(16), nullable=False, default="view")  # view | manage
    # v0.21: per-resource action list, e.g. ["agents.view", "agents.chat"].
    # NULL on rows created before v0.21 (migrated from ``level`` at startup).
    actions: Mapped[list[str] | None] = mapped_column(JSON(none_as_null=True), nullable=True)


class AuditLog(Base):
    """Security audit trail: logins, user / role / grant / password changes."""

    __tablename__ = "audit_log"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    action: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    target_type: Mapped[str] = mapped_column(String(24), nullable=False, default="")
    target_id: Mapped[str] = mapped_column(String(36), nullable=False, default="")
    summary: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    ip: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    create_time: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, index=True)


class SchemaMeta(Base):
    """Tiny key/value table for one-time data migrations (e.g. permission schema)."""

    __tablename__ = "schema_meta"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(200), nullable=False, default="")


class ProviderCredential(TimestampMixin, Base):
    """An encrypted API key supplied from the console.

    Only the ciphertext is persisted; plaintext is never returned by an API
    and never written to logs. ``api_key_env`` is the environment variable
    name expected by the provider registry, so a DB credential transparently
    overrides the process environment at request time.
    """

    __tablename__ = "provider_credential"

    provider: Mapped[str] = mapped_column(String(64), primary_key=True)
    api_key_env: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    cipher: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    hint: Mapped[str] = mapped_column(String(32), nullable=False, default="")


class KbWorkflow(TimestampMixin, Base):
    """MaxKB-style workflow canvas definition for one knowledge base.

    ``definition`` holds the whole canvas: nodes (id / type / position / data),
    edges and the last viewport. Creation happens through the
    "转换为工作流知识库" conversion; the definition is an authored plan — the
    execution engine is not part of the runtime yet.
    """

    __tablename__ = "kb_workflow"

    knowledge_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge.id", ondelete="CASCADE"), primary_key=True
    )
    definition: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class AgentWorkflow(TimestampMixin, Base):
    """MaxKB-style workflow canvas definition for one advanced agent.

    Only apps with ``app_type == "agent"`` use it. The definition holds the
    authored plan: nodes (id / type / position / data), edges and the last
    viewport. The execution engine is not part of the runtime yet.
    """

    __tablename__ = "agent_workflow"

    app_id: Mapped[str] = mapped_column(
        ForeignKey("studio_app.id", ondelete="CASCADE"), primary_key=True
    )
    definition: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)


class StudioApp(TimestampMixin, Base):
    """A lightweight studio application bound to one knowledge base.

    Mirrors Dify's studio cards (chat assistant / agent / workflow ...) but
    only the grounded chat assistant is executable in medianKB today. Other
    types are kept as placeholders so the studio grid can grow later.
    """

    __tablename__ = "studio_app"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    description: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    icon: Mapped[str] = mapped_column(String(16), nullable=False, default="✦")
    app_type: Mapped[str] = mapped_column(String(32), nullable=False, default="chat")
    knowledge_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    mode: Mapped[str] = mapped_column(String(16), nullable=False, default="blend")
    top_k: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    prompt: Mapped[str] = mapped_column(Text, nullable=False, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # v0.12.0: MaxKB-style 智能体 (simple agent) folder / settings / publish state.
    folder_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    settings: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    published: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    publish_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # v0.18: 对外 API 访问 —— 外部应用用每个智能体自己的 API Key 调用已发布的智能体
    api_key_cipher: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    api_key_hint: Mapped[str] = mapped_column(String(32), nullable=False, default="")


class AgentFolder(TimestampMixin, Base):
    """One level of 智能体 folders (根目录 is the implicit ``folder_id IS NULL``)."""

    __tablename__ = "agent_folder"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)


class ModelConfig(TimestampMixin, Base):
    """One configured model of a given category (LLM / embedding / ...).

    Unlike ``provider_credential`` (one key per vendor), a model config carries
    the full connection tuple: category + provider + model name + API URL +
    encrypted API key. ``is_default`` marks the model used by the runtime for
    the two categories medianKB can execute today (LLM, embedding).
    """

    __tablename__ = "model_config"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(150), nullable=False)
    category: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    model_name: Mapped[str] = mapped_column(String(200), nullable=False)
    api_url: Mapped[str] = mapped_column(String(500), nullable=False)
    api_key_cipher: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    api_key_hint: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    meta: Mapped[dict[str, Any]] = mapped_column("meta", JSON, nullable=False, default=dict)


class ToolConfig(TimestampMixin, Base):
    """A registered tool / workflow / skill / MCP server / data source.

    ``config`` holds non-secret type-specific fields; an optional access token
    is stored encrypted in ``secret_cipher``. Registration only: tools are not
    executed by the runtime yet.
    """

    __tablename__ = "tool_config"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    description: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    tool_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    folder_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    config: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    secret_cipher: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    secret_hint: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class ToolFolder(TimestampMixin, Base):
    """One level of tool folders (根目录 is the implicit ``folder_id IS NULL``)."""

    __tablename__ = "tool_folder"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
