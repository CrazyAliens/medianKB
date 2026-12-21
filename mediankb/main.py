"""FastAPI application factory for medianKB.

Everything is synchronous underneath (SQLite via SQLAlchemy, ``def`` routes
executed in the thread pool), so there is no async ORM or event-loop blocking.
"""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from .api import apps, chat, credentials, document, knowledge, meta, model_configs, paragraph, retrieval, tools
from .config import APP_NAME, PROJECT_DIR, VERSION, Settings
from .core.embeddings import EmbeddingError, create_embedder
from .core.providers import create_llm
from .database import create_engine_for, create_session_factory, init_database
from .errors import ServiceError
from .openapi_docs import (
    API_DOCS,
    API_TAGS,
    FIELD_DESCRIPTIONS,
    PARAM_DESCRIPTIONS,
    SCHEMA_FIELD_OVERRIDES,
)
from .services.credentials import CredentialStore

API_PREFIX = "/api"


def _error(status_code: int, code: str, message: str, details=None) -> JSONResponse:
    body: dict = {"error": {"code": code, "message": message}}
    if details is not None:
        body["error"]["details"] = details
    return JSONResponse(status_code=status_code, content=body)


def _seed_demo(state) -> None:
    """Index Markdown files from ``settings.sample_docs_dir`` into one demo KB."""
    from .services import knowledge as knowledge_service
    from .services.ingest import ingest_text

    settings: Settings = state.settings
    directory = Path(settings.sample_docs_dir)
    if not directory.is_dir():
        return
    files = sorted(p for p in directory.iterdir() if p.is_file() and p.suffix.lower() in {".md", ".markdown", ".txt"})
    if not files:
        return
    with state.session_factory() as session:
        existing = knowledge_service.list_knowledge(session)
        if existing:
            return
        kb = knowledge_service.create_knowledge(
            session,
            name="示例：产品与服务手册",
            desc="随服务预置的演示文档（合成内容，不含任何真实内部资料）",
            embedder_name=state.embedder.name,
            file_count_limit=max(50, len(files)),
        )
        for path in files:
            try:
                ingest_text(
                    session,
                    knowledge_id=kb.id,
                    name=path.stem,
                    text=path.read_text(encoding="utf-8-sig"),
                    settings=settings,
                    embedder=state.embedder,
                )
            except (ServiceError, EmbeddingError, OSError) as exc:  # pragma: no cover - demo only
                import logging

                logging.getLogger("mediankb").warning("seed failed for %s: %s", path.name, exc)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    credential_key_path = (
        Path(settings.db_path).parent / ".credential.key"
        if str(settings.db_path) != ":memory:"
        else None
    )
    credential_store = CredentialStore(key_path=credential_key_path)
    embed_spec = settings.resolved_embedder
    embedder = create_embedder(
        embed_spec["kind"],
        model=embed_spec["model"],
        base_url=embed_spec["base_url"],
        dim=settings.hash_dim,
        api_key_env=embed_spec["api_key_env"] or "OPENAI_API_KEY",
        timeout=embed_spec["timeout"],
        batch_size=8,
        key_resolver=credential_store.resolve,
        multimodal_path=embed_spec.get("multimodal_path", "/embeddings"),
    )
    llm_spec = settings.resolved_llm
    llm = (
        create_llm(
            llm_spec["provider"],
            model=llm_spec["model"],
            base_url=llm_spec["base_url"],
            api_key_env=llm_spec["api_key_env"],
            timeout=llm_spec["timeout"],
            key_resolver=credential_store.resolve,
        )
        if llm_spec
        else None
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine_for(settings.db_path)
        init_database(engine)
        app.state.engine = engine
        app.state.session_factory = create_session_factory(engine)
        credential_store.bind(app.state.session_factory)
        app.state.credentials = credential_store
        app.state.credential_key_path = credential_key_path
        app.state.runtime_cache = {}
        app.state.settings = settings
        app.state.embedder = embedder
        app.state.llm = llm
        if settings.seed_demo:
            _seed_demo(app.state)
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(
        title="medianKB",
        description=(
            "medianKB 是一个可本地运行的 RAG 知识库与智能体工作台。\n\n"
            "- 业务接口统一前缀为 `/api`，工作区固定为 `default`；\n"
            "- 所有错误统一返回 `{\"error\": {\"code\": \"...\", \"message\": \"...\"}}`；\n"
            "- API Key 只保存在后端（加密存储），接口不会返回明文；\n"
            "- 当前主要是中文场景，接口说明见各分组与操作详情。"
        ),
        version=VERSION,
        openapi_tags=API_TAGS,
        lifespan=lifespan,
    )

    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(settings.cors_origins),
            allow_methods=["*"],
            allow_headers=["*"],
        )

    # ------------------------------------------------------------------- auth
    admin_token = (settings.admin_token or "").strip()
    if admin_token:

        @app.middleware("http")
        async def _admin_token_guard(request: Request, call_next):
            """Require the optional admin token on every /api route.

            ``/api/health`` and ``/api/meta`` stay public so the console can
            boot and test connectivity / surface the settings form hint; all
            data, credentials and paid LLM routes need the token.
            """
            path = request.url.path
            public = {f"{API_PREFIX}/health", f"{API_PREFIX}/meta"}
            if (
                path.startswith(API_PREFIX)
                and path not in public
                and request.method != "OPTIONS"
            ):
                provided = request.headers.get("x-admin-token", "").strip()
                if not provided:
                    authorization = request.headers.get("authorization", "")
                    if authorization.lower().startswith("bearer "):
                        provided = authorization[7:].strip()
                if not provided or not secrets.compare_digest(provided, admin_token):
                    return _error(401, "admin_token_required", "需要管理令牌：请在请求头提供 X-Admin-Token 或 Authorization: Bearer")
            return await call_next(request)

    # ------------------------------------------------------------------ errors
    @app.exception_handler(ServiceError)
    async def _service_error(_request: Request, exc: ServiceError):
        return _error(exc.status_code, exc.code, exc.message)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_request: Request, exc: RequestValidationError):
        details = [
            {"loc": list(err.get("loc", [])), "msg": str(err.get("msg", "")), "type": err.get("type", "")}
            for err in exc.errors()
        ]
        return _error(422, "validation_error", "请求参数校验失败", details)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_request: Request, exc: StarletteHTTPException):
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        detail = exc.detail if isinstance(exc.detail, str) else "请求失败"
        return _error(exc.status_code, code, detail)

    @app.exception_handler(SQLAlchemyError)
    async def _db_error(_request: Request, _exc: SQLAlchemyError):
        return _error(500, "database_error", "数据库操作失败，请稍后重试")

    @app.exception_handler(Exception)
    async def _unhandled(_request: Request, _exc: Exception):
        return _error(500, "internal_error", "服务内部错误")

    for module in (meta, apps, credentials, model_configs, tools, knowledge, document, paragraph, retrieval, chat):
        app.include_router(module.router, prefix=API_PREFIX)

    # ------------------------------------------------------------------- docs
    # 用中文 summary / description / 分组标签重写默认的函数名 + 英文 docstring。
    def custom_openapi():
        if app.openapi_schema:
            return app.openapi_schema
        schema = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            routes=app.routes,
            tags=API_TAGS,
        )
        for path, methods in schema.get("paths", {}).items():
            for method, operation in methods.items():
                doc = API_DOCS.get((method.upper(), path))
                if doc:
                    operation["summary"] = doc["summary"]
                    operation["description"] = doc["description"]
                    operation["tags"] = [doc["tag"]]
                for parameter in operation.get("parameters", []):
                    description = PARAM_DESCRIPTIONS.get(parameter.get("name", ""))
                    if description and not parameter.get("description"):
                        parameter["description"] = description
        for schema_name, component in schema.get("components", {}).get("schemas", {}).items():
            overrides = SCHEMA_FIELD_OVERRIDES.get(schema_name, {})
            for prop_name, prop_schema in component.get("properties", {}).items():
                if prop_schema.get("description"):
                    continue
                description = overrides.get(prop_name) or FIELD_DESCRIPTIONS.get(prop_name)
                if description:
                    prop_schema["description"] = description
        # Swagger UI 的 Request body 默认展示「Example Value」，不会把 schema 的字段
        # description 显示在示例里。这里把字段说明同时写进 requestBody.description，
        # 让 POST / PUT / PATCH 的 Request body 区块直接可见（必填 / 可选 + 中文说明）。
        components = schema.get("components", {}).get("schemas", {})
        for path, methods in schema.get("paths", {}).items():
            for method, operation in methods.items():
                request_body = operation.get("requestBody")
                if not request_body:
                    continue
                lines: list[str] = []
                for media in request_body.get("content", {}).values():
                    ref_schema = media.get("schema", {})
                    ref = ref_schema.get("$ref", "")
                    target = components.get(ref.rsplit("/", 1)[-1], {}) if ref else ref_schema
                    required_fields = set(target.get("required", []))
                    for prop_name, prop_schema in target.get("properties", {}).items():
                        desc = prop_schema.get("description") or FIELD_DESCRIPTIONS.get(prop_name)
                        if not desc:
                            continue
                        label = "必填" if prop_name in required_fields else "可选"
                        lines.append(f"- `{prop_name}`（{label}）：{desc}")
                if lines:
                    existing = (request_body.get("description") or "").strip()
                    guide = "**请求体字段说明**\n\n" + "\n".join(lines)
                    request_body["description"] = (existing + "\n\n" + guide) if existing else guide
        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi

    # 新版 Vue 管理台：`cd web && npm run build` 后由后端直接挂载在 `/`；
    # 开发模式下仍可用 `npm run dev`（5173）通过 Vite 代理 /api。
    frontend_dir = PROJECT_DIR / "web" / "dist"
    if frontend_dir.is_dir():
        app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="web")
    else:

        @app.get("/", include_in_schema=False)
        def _frontend_not_built():
            return HTMLResponse(
                "<h3>medianKB 前端尚未构建</h3>"
                "<p>请执行 <code>cd web &amp;&amp; npm install &amp;&amp; npm run build</code> 后重启后端；"
                "开发模式可执行 <code>cd web &amp;&amp; npm run dev</code> 并访问 "
                "<a href='http://127.0.0.1:5173/'>http://127.0.0.1:5173/</a>。</p>"
            )
    return app


app = create_app()
