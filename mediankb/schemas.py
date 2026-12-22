"""Request and response models (Pydantic v2)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, field_validator, model_validator

# Search modes keep MaxKB's names; MiniKB's names are accepted as aliases.
SearchModeInput = Literal["keywords", "embedding", "blend", "bm25", "dense", "hybrid"]
SearchMode = Literal["keywords", "embedding", "blend"]

MODE_ALIASES: dict[str, str] = {
    "keywords": "keywords",
    "bm25": "keywords",
    "embedding": "embedding",
    "dense": "embedding",
    "blend": "blend",
    "hybrid": "blend",
}


def normalize_mode(mode: str) -> SearchMode:
    try:
        return MODE_ALIASES[mode]  # type: ignore[return-value]
    except KeyError as exc:
        raise ValueError(f"unsupported search mode: {mode}") from exc


def _iso_utc(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


UtcDateTime = Annotated[datetime, PlainSerializer(_iso_utc, return_type=str)]


class ErrorBody(BaseModel):
    code: str
    message: str
    details: Any | None = None


class ErrorEnvelope(BaseModel):
    error: ErrorBody


class MetaOut(BaseModel):
    name: str
    version: str
    api_prefix: str
    embedder: str
    embedder_kind: str
    embedding_model: str
    embed_provider: str | None = None
    llm_configured: bool
    llm_model: str | None
    llm_provider: str | None = None
    sample_docs_dir: str
    max_upload_mb: float = 20.0
    stats: dict[str, Any]


class ProviderOut(BaseModel):
    """Public provider capability. Never carries a secret value."""

    provider: str
    name: str
    kind: str
    default_base_url: str | None = None
    api_key_env: str | None = None
    api_key_set: bool = False
    chat_style: str
    embed_style: str
    default_model: str | None = None
    default_embedding_model: str | None = None
    models: list[str] = []
    embedding_models: list[str] = []
    notes: str = ""


class ProviderList(BaseModel):
    items: list[ProviderOut]
    total: int


class CredentialIn(BaseModel):
    api_key: str = Field(min_length=1, max_length=1000)

    @field_validator("api_key")
    @classmethod
    def _key_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("api_key must not be blank")
        return value


class CredentialOut(BaseModel):
    provider: str
    api_key_env: str
    hint: str
    configured: bool = True
    create_time: UtcDateTime
    update_time: UtcDateTime


class CredentialList(BaseModel):
    items: list[CredentialOut]
    total: int


# ---------------------------------------------------------------- studio apps
class AppIn(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    description: str = Field(default="", max_length=256)
    icon: str = Field(default="✦", max_length=16)
    app_type: str = Field(default="chat", max_length=32)
    knowledge_id: str | None = None
    mode: str = Field(default="blend", max_length=16)
    top_k: int = Field(default=5, ge=1, le=50)
    prompt: str = Field(default="", max_length=4000)
    folder_id: str | None = Field(default=None, max_length=36)
    settings: dict[str, Any] = Field(default_factory=dict)
    published: bool = False

    @field_validator("name")
    @classmethod
    def _app_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value

    @field_validator("mode")
    @classmethod
    def _app_mode(cls, value: str) -> str:
        return normalize_mode(value)


class AppUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=150)
    description: str | None = Field(default=None, max_length=256)
    icon: str | None = Field(default=None, max_length=16)
    app_type: str | None = Field(default=None, max_length=32)
    knowledge_id: str | None = None
    mode: str | None = Field(default=None, max_length=16)
    top_k: int | None = Field(default=None, ge=1, le=50)
    prompt: str | None = Field(default=None, max_length=4000)
    enabled: bool | None = None
    folder_id: str | None = Field(default=None, max_length=36)
    settings: dict[str, Any] | None = None
    published: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def _reject_explicit_null(cls, data):
        """Only knowledge_id / folder_id accept explicit null (unlink / root)."""
        if isinstance(data, dict):
            for key, value in data.items():
                if value is None and key not in {"knowledge_id", "folder_id"}:
                    raise ValueError(f"{key} must not be null")
        return data

    @field_validator("name")
    @classmethod
    def _strip_app_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value

    @field_validator("mode")
    @classmethod
    def _app_update_mode(cls, value: str | None) -> str | None:
        return None if value is None else normalize_mode(value)


class AppOut(BaseModel):
    id: str
    name: str
    description: str
    icon: str
    app_type: str
    knowledge_id: str | None
    knowledge_name: str | None = None
    mode: str
    top_k: int
    prompt: str
    enabled: bool
    folder_id: str | None = None
    folder_name: str | None = None
    settings: dict[str, Any] = Field(default_factory=dict)
    published: bool = False
    publish_time: UtcDateTime | None = None
    create_time: UtcDateTime
    update_time: UtcDateTime


class AppList(BaseModel):
    items: list[AppOut]
    total: int


class AgentFolderIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def _agent_folder_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value


class AgentFolderOut(BaseModel):
    id: str
    name: str
    agent_count: int = 0
    create_time: UtcDateTime
    update_time: UtcDateTime


class AgentFolderList(BaseModel):
    items: list[AgentFolderOut]
    total: int


class AgentChatIn(BaseModel):
    """调试/对话请求：检索模式与 top_k 来自智能体自身设置。"""

    query: str = Field(min_length=1, max_length=1000)
    include_context: bool = False
    conversation_id: str | None = Field(default=None, max_length=36)

    @field_validator("query")
    @classmethod
    def _agent_query(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("query must not be blank")
        return value


# ------------------------------------------------------------- model configs
ModelCategory = Literal[
    "llm", "embedding", "rerank", "asr", "tts", "vision",
    "image_generation", "image_to_video", "text_to_video",
]


class ModelConfigIn(BaseModel):
    name: str = Field(default="", max_length=150)
    category: ModelCategory = "llm"
    provider: str = Field(min_length=1, max_length=64)
    model_name: str = Field(min_length=1, max_length=200)
    api_url: str | None = Field(default=None, max_length=500)
    api_key: str | None = Field(default=None, max_length=1000)
    enabled: bool = True
    is_default: bool = False

    @field_validator("name")
    @classmethod
    def _strip_name(cls, value: str) -> str:
        return value.strip()

    @field_validator("provider", "model_name")
    @classmethod
    def _strip_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value

    @field_validator("api_url")
    @classmethod
    def _strip_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class ModelConfigUpdate(BaseModel):
    """Partial update; explicit null is rejected (use clear_api_key for the key)."""

    name: str | None = Field(default=None, max_length=150)
    category: ModelCategory | None = None
    provider: str | None = Field(default=None, min_length=1, max_length=64)
    model_name: str | None = Field(default=None, min_length=1, max_length=200)
    api_url: str | None = Field(default=None, max_length=500)
    api_key: str | None = Field(default=None, max_length=1000)
    clear_api_key: bool = False
    enabled: bool | None = None
    is_default: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def _reject_explicit_null(cls, data):
        if isinstance(data, dict):
            for key, value in data.items():
                if value is None and key not in {"api_key"}:
                    raise ValueError(f"{key} must not be null")
        return data

    @field_validator("name", "provider", "model_name")
    @classmethod
    def _strip_fields(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value

    @field_validator("api_url")
    @classmethod
    def _strip_api_url(cls, value: str | None) -> str | None:
        return None if value is None else value.strip()


class ModelConfigOut(BaseModel):
    id: str
    name: str
    category: str
    category_label: str
    provider: str
    provider_name: str
    model_name: str
    api_url: str
    api_key_set: bool
    api_key_hint: str
    enabled: bool
    is_default: bool
    is_active: bool
    runtime: bool
    create_time: UtcDateTime
    update_time: UtcDateTime


class ModelConfigList(BaseModel):
    items: list[ModelConfigOut]
    total: int


class ModelCategoryOut(BaseModel):
    key: str
    label: str
    runtime: bool


class ModelCategoryList(BaseModel):
    items: list[ModelCategoryOut]
    total: int


# ------------------------------------------------------------------- tools
ToolTypeKey = Literal["tool", "workflow", "skills", "mcp", "data_source"]


class ToolIn(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    description: str = Field(default="", max_length=500)
    tool_type: ToolTypeKey
    folder_id: str | None = Field(default=None, max_length=36)
    config: dict[str, Any] = Field(default_factory=dict)
    secret: str | None = Field(default=None, max_length=2000)
    enabled: bool = True

    @field_validator("name")
    @classmethod
    def _tool_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value


class ToolUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=150)
    description: str | None = Field(default=None, max_length=500)
    tool_type: ToolTypeKey | None = None
    folder_id: str | None = Field(default=None, max_length=36)
    config: dict[str, Any] | None = None
    secret: str | None = Field(default=None, max_length=2000)
    clear_secret: bool = False
    enabled: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def _reject_explicit_null(cls, data):
        if isinstance(data, dict):
            for key, value in data.items():
                if value is None and key not in {"secret", "folder_id"}:
                    raise ValueError(f"{key} must not be null")
        return data

    @field_validator("name")
    @classmethod
    def _strip_tool_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value

    @field_validator("description")
    @classmethod
    def _strip_tool_description(cls, value: str | None) -> str | None:
        return None if value is None else value.strip()


class ToolOut(BaseModel):
    id: str
    name: str
    description: str
    tool_type: str
    tool_type_label: str
    folder_id: str | None = None
    folder_name: str | None = None
    config: dict[str, Any]
    secret_set: bool
    secret_hint: str
    enabled: bool
    create_time: UtcDateTime
    update_time: UtcDateTime


class ToolList(BaseModel):
    items: list[ToolOut]
    total: int


class ToolTypeOut(BaseModel):
    key: str
    label: str
    description: str
    hint: str


class ToolTypeList(BaseModel):
    items: list[ToolTypeOut]
    total: int


class ToolImportIn(BaseModel):
    content: str = Field(min_length=1, max_length=50000)
    name: str | None = Field(default=None, max_length=150)
    format: Literal["auto", "openapi", "mcp", "generic"] = "auto"
    folder_id: str | None = Field(default=None, max_length=36)


class ToolFolderIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def _folder_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value


class ToolFolderOut(BaseModel):
    id: str
    name: str
    tool_count: int = 0
    create_time: UtcDateTime
    update_time: UtcDateTime


class ToolFolderList(BaseModel):
    items: list[ToolFolderOut]
    total: int


# --------------------------------------------------------------------- knowledge
class KnowledgeCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    desc: str = Field(default="", max_length=256)
    file_count_limit: int = Field(default=50, ge=1, le=1000)
    max_files_per_upload: int = Field(default=50, ge=1, le=500)
    max_file_size_mb: float | None = Field(default=None, ge=0.1, le=1024)

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value

    @field_validator("desc")
    @classmethod
    def _desc_strip(cls, value: str) -> str:
        return value.strip()


class KnowledgeUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    desc: str | None = Field(default=None, max_length=256)
    max_files_per_upload: int | None = Field(default=None, ge=1, le=500)
    max_file_size_mb: float | None = Field(default=None, ge=0.1, le=1024)

    @field_validator("name")
    @classmethod
    def _name_not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value

    @field_validator("desc")
    @classmethod
    def _desc_strip(cls, value: str | None) -> str | None:
        return None if value is None else value.strip()


class KnowledgeOut(BaseModel):
    id: str
    name: str
    desc: str
    type: str
    scope: str
    embedding_model: str
    file_count_limit: int
    max_files_per_upload: int = 50
    max_file_size_mb: float | None = None
    document_count: int
    paragraph_count: int
    meta: dict[str, Any]
    create_time: UtcDateTime
    update_time: UtcDateTime


class KnowledgeList(BaseModel):
    items: list[KnowledgeOut]
    total: int


class ReembedIn(BaseModel):
    """Switch a knowledge base to another embedding model.

    ``embedding_config_id`` selects one enabled embedding model config from
    the console; ``null`` means "follow the service-wide embedding model".
    All paragraphs of the KB are re-vectorized with the target model.
    """

    embedding_config_id: str | None = None


class VectorizeIn(BaseModel):
    """Vectorize selected documents (empty list = every un-vectorized doc)."""

    document_ids: list[str] = Field(default_factory=list, max_length=200)


class KbWorkflowIn(BaseModel):
    nodes: list[dict[str, Any]]
    edges: list[dict[str, Any]] = Field(default_factory=list)
    viewport: dict[str, Any] | None = None


class KbWorkflowOut(BaseModel):
    knowledge_id: str
    converted: bool
    definition: dict[str, Any] | None = None
    update_time: UtcDateTime | None = None


class AgentWorkflowIn(BaseModel):
    nodes: list[dict[str, Any]]
    edges: list[dict[str, Any]] = Field(default_factory=list)
    viewport: dict[str, Any] | None = None
    default_models: dict[str, str] = Field(default_factory=dict)


class AgentWorkflowOut(BaseModel):
    app_id: str
    definition: dict[str, Any] | None = None
    update_time: UtcDateTime | None = None


class AgentApiAccessOut(BaseModel):
    app_id: str
    published: bool
    enabled: bool
    endpoint_url: str
    has_key: bool
    api_key: str | None = None
    api_key_hint: str | None = None


# --------------------------------------------------------------------- documents
class DocumentOut(BaseModel):
    id: str
    knowledge_id: str
    name: str
    char_length: int
    status: str
    is_active: bool
    paragraph_count: int
    hit_handling_method: str
    directly_return_similarity: float
    meta: dict[str, Any]
    vectorized: bool = False
    create_time: UtcDateTime
    update_time: UtcDateTime


class DocumentUpdate(BaseModel):
    """Partial update for a document; omitted fields stay unchanged."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    is_active: bool | None = None

    @field_validator("name")
    @classmethod
    def _doc_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value


class DocumentList(BaseModel):
    items: list[DocumentOut]
    total: int


class ParagraphOut(BaseModel):
    id: str
    knowledge_id: str
    document_id: str
    document_name: str
    ordinal: int
    title: str
    heading_path: list[str]
    heading: str
    content: str
    char_length: int
    token_count: int
    is_active: bool
    hit_num: int
    status: str
    questions: list[str] = Field(default_factory=list)
    create_time: UtcDateTime


class ParagraphList(BaseModel):
    items: list[ParagraphOut]
    total: int


class ParagraphUpdate(BaseModel):
    """Edit one paragraph's Markdown content and/or its heading (full path)."""

    title: str | None = Field(default=None, max_length=256)
    content: str | None = Field(default=None, max_length=100000)
    questions: list[str] | None = None

    @field_validator("title")
    @classmethod
    def _paragraph_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("title must not be blank")
        return value

    @field_validator("content")
    @classmethod
    def _paragraph_content(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("content must not be blank")
        return value

    @field_validator("questions")
    @classmethod
    def _paragraph_questions(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        if len(value) > 50:
            raise ValueError("questions must contain at most 50 items")
        cleaned: list[str] = []
        for item in value:
            if not isinstance(item, str):
                raise ValueError("each question must be a string")
            text = item.strip()
            if not text:
                continue
            if len(text) > 500:
                raise ValueError("each question must be at most 500 characters")
            if text not in cleaned:
                cleaned.append(text)
        return cleaned


class QuestionGenerateIn(BaseModel):
    """AI 生成关联问题：对所选文档（空=全部）的分段调用 LLM。"""

    document_ids: list[str] = Field(default_factory=list, max_length=200)
    model_config_id: str | None = Field(default=None, max_length=36)
    prompt: str = Field(min_length=1, max_length=8000)
    only_unprocessed: bool = False

    @field_validator("prompt")
    @classmethod
    def _prompt_has_data(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("prompt must not be blank")
        if "{data}" not in value:
            raise ValueError("prompt must contain the {data} placeholder")
        return value


class QuestionGenerateOut(BaseModel):
    documents: int
    total: int
    succeeded: int
    failed: int
    questions: int
    failures: list[dict[str, Any]] = Field(default_factory=list)


# ---------------------------------------------------------------------- retrieval
class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    mode: SearchModeInput = "blend"
    top_k: int = Field(default=5, ge=1, le=50)
    include_context: bool = True

    @field_validator("query")
    @classmethod
    def _query_not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("query must not be blank")
        return value


class HitOut(BaseModel):
    paragraph_id: str
    document_id: str
    document_name: str
    ordinal: int
    heading_path: list[str]
    heading: str
    content: str
    score: float
    scores: dict[str, float]
    ranks: dict[str, int]


class SearchResponse(BaseModel):
    query: str
    mode: SearchMode
    top_k: int
    elapsed_ms: float
    candidate_counts: dict[str, int]
    hits: list[HitOut]
    context: str | None = None


# --------------------------------------------------------------------------- chat
class ChatRequest(SearchRequest):
    include_context: bool = False


class CitationOut(BaseModel):
    index: int
    paragraph_id: str
    document_id: str
    document_name: str
    heading: str
    excerpt: str
    score: float


class ChatResponse(BaseModel):
    id: str
    question: str
    answer: str | None
    answer_status: str
    citations: list[CitationOut]
    hits: list[HitOut]
    search_mode: SearchMode
    llm_model: str | None
    elapsed_ms: float
    create_time: UtcDateTime
    prompt: str | None = None
    error: str | None = None


class ChatRecordOut(BaseModel):
    id: str
    question: str
    answer: str | None
    answer_status: str
    citations: list[dict[str, Any]]
    knowledge_ids: list[str]
    app_id: str | None = None
    search_mode: str
    llm_model: str | None
    elapsed_ms: float
    create_time: UtcDateTime


class ChatRecordList(BaseModel):
    items: list[ChatRecordOut]
    total: int


class AgentConversationOut(BaseModel):
    id: str
    app_id: str
    title: str
    message_count: int
    create_time: UtcDateTime
    update_time: UtcDateTime


class AgentConversationList(BaseModel):
    items: list[AgentConversationOut]
    total: int


class AgentConversationDetail(AgentConversationOut):
    messages: list[ChatRecordOut]


# ------------------------------------------------------------- users / roles
class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


class PasswordChangeIn(BaseModel):
    old_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class UserOut(BaseModel):
    id: str
    username: str
    name: str
    email: str
    phone: str
    enabled: bool
    role_id: str | None = None
    role_name: str
    source: str
    must_change_password: bool = False
    last_login_time: UtcDateTime | None = None
    create_time: UtcDateTime
    update_time: UtcDateTime


class UserList(BaseModel):
    items: list[UserOut]
    total: int


class UserCreateIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    name: str = Field(default="", max_length=64)
    password: str = Field(min_length=8, max_length=128)
    email: str = Field(default="", max_length=128)
    phone: str = Field(default="", max_length=32)
    role_id: str | None = None
    enabled: bool = True


class UserUpdateIn(BaseModel):
    name: str | None = Field(default=None, max_length=64)
    email: str | None = Field(default=None, max_length=128)
    phone: str | None = Field(default=None, max_length=32)
    role_id: str | None = None
    enabled: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=128)
    # required when a user changes their own password via PATCH /users/{id}
    old_password: str | None = Field(default=None, max_length=128)


class RoleOut(BaseModel):
    id: str
    name: str
    description: str
    permissions: list[str]
    builtin: bool
    user_count: int
    create_time: UtcDateTime
    update_time: UtcDateTime


class RoleList(BaseModel):
    items: list[RoleOut]
    total: int


class RoleCreateIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    description: str = Field(default="", max_length=256)
    permissions: list[str] = Field(default_factory=list)


class RoleUpdateIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=256)
    permissions: list[str] | None = None


class PermissionOut(BaseModel):
    key: str
    group: str
    label: str
    description: str


class PermissionList(BaseModel):
    items: list[PermissionOut]


class AuthUserOut(BaseModel):
    user: UserOut
    permissions: list[str]


class LoginOut(AuthUserOut):
    # ``token`` is kept as an alias of the access JWT for older clients.
    token: str
    access_token: str
    token_type: str = "Bearer"
    expires_in: int
    refresh_token: str


class RefreshIn(BaseModel):
    refresh_token: str = Field(min_length=1, max_length=512)


class AdminTransferIn(BaseModel):
    """Transfer the protected 系统管理员 role: target user + actor password."""

    user_id: str = Field(min_length=1, max_length=36)
    password: str = Field(min_length=1, max_length=128)


class AuthStatusOut(BaseModel):
    auth_enabled: bool


class ResourceGrantOut(BaseModel):
    id: str
    subject_type: str
    subject_id: str
    subject_name: str
    resource_type: str
    resource_id: str
    resource_name: str
    level: str
    actions: list[str]
    create_time: UtcDateTime
    update_time: UtcDateTime


class ResourceGrantList(BaseModel):
    items: list[ResourceGrantOut]
    total: int


class ResourceGrantIn(BaseModel):
    subject_type: Literal["role", "user"]
    subject_id: str = Field(min_length=1, max_length=36)
    resource_type: Literal["agent", "knowledge"]
    resource_id: str = Field(min_length=1, max_length=36)
    level: Literal["view", "manage"] = "view"
    actions: list[str] | None = None


class ResourceGrantUpdate(BaseModel):
    level: Literal["view", "manage"] | None = None
    actions: list[str] | None = None


class ResourceOptionOut(BaseModel):
    id: str
    name: str


class ResourceOptionList(BaseModel):
    items: list[ResourceOptionOut]
    total: int


class AuditLogOut(BaseModel):
    id: str
    user_id: str | None = None
    username: str
    action: str
    target_type: str
    target_id: str
    summary: str
    ip: str
    detail: dict[str, Any] | None = None
    create_time: UtcDateTime


class AuditLogList(BaseModel):
    items: list[AuditLogOut]
    total: int


# ---------------------------------------------------------------------- ingestion
class DocumentTextIn(BaseModel):
    """Create or replace a document from JSON text (no multipart needed)."""

    name: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1)
    replace: bool = True
    vectorize: bool = True

    @field_validator("name")
    @classmethod
    def _doc_name_strip(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value


class IngestOut(BaseModel):
    document: DocumentOut
    paragraph_count: int
    embedded: int
    embedding_model: str
    dimension: int
    replaced: bool
