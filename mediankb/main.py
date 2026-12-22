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
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from .api import apps, chat, credentials, document, knowledge, meta, model_configs, paragraph, resource_grants, retrieval, system, tools
from .config import APP_NAME, PROJECT_DIR, VERSION, Settings
from .core.embeddings import EmbeddingError, create_embedder
from .core.providers import create_llm
from .database import create_engine_for, create_session_factory, init_database
from .errors import ServiceError
from .models import User
from .openapi_docs import (
    API_DOCS,
    API_TAGS,
    FIELD_DESCRIPTIONS,
    PARAM_DESCRIPTIONS,
    SCHEMA_FIELD_OVERRIDES,
)
from .services.credentials import CredentialStore
from .services import audit as audit_service
from .services import auth as auth_service
from .services import resource_grants as resource_grant_service

API_PREFIX = "/api"


def _error(status_code: int, code: str, message: str, details=None) -> JSONResponse:
    body: dict = {"error": {"code": code, "message": message}}
    if details is not None:
        body["error"]["details"] = details
    return JSONResponse(status_code=status_code, content=body)


def _resolve_jwt_secret(settings: Settings) -> str:
    """Use ``MEDIANKB_JWT_SECRET`` when set, else a stable random secret next to the DB."""
    if settings.jwt_secret:
        return settings.jwt_secret
    if str(settings.db_path) == ":memory:":
        return secrets.token_urlsafe(48)
    secret_path = Path(settings.db_path).with_name(Path(settings.db_path).name + ".jwt-secret")
    try:
        if secret_path.exists():
            value = secret_path.read_text(encoding="utf-8").strip()
            if value:
                return value
        value = secrets.token_urlsafe(48)
        secret_path.write_text(value, encoding="utf-8")
        return value
    except OSError:
        return secrets.token_urlsafe(48)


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
        app.state.jwt_secret = _resolve_jwt_secret(settings)
        app.state.embedder = embedder
        app.state.llm = llm
        if settings.auth_enabled:
            with app.state.session_factory() as boot_session:
                auth_service.ensure_bootstrap(boot_session, admin_password=settings.admin_password)
                resource_grant_service.ensure_default_grants(boot_session)
                resource_grant_service.migrate_legacy_grants(boot_session)
                try:
                    audit_service.prune_old_logs(boot_session)
                except Exception:
                    pass
        if settings.seed_demo:
            _seed_demo(app.state)
        try:
            yield
        finally:
            engine.dispose()

    docs_enabled = settings.expose_docs if settings.expose_docs is not None else (not settings.auth_enabled)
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
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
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
    if settings.auth_enabled:

        @app.middleware("http")
        async def _user_auth_guard(request: Request, call_next):
            """Console user auth: require a login session (or the legacy admin token)."""
            path = request.url.path
            if request.method == "OPTIONS" or not path.startswith(API_PREFIX):
                return await call_next(request)
            public = {
                f"{API_PREFIX}/health",
                f"{API_PREFIX}/auth/status",
                f"{API_PREFIX}/auth/login",
                f"{API_PREFIX}/auth/refresh",
            }
            if path in public or path.startswith(f"{API_PREFIX}/open/"):
                return await call_next(request)
            provided = request.headers.get("x-admin-token", "").strip()
            if not provided:
                authorization = request.headers.get("authorization", "")
                if authorization.lower().startswith("bearer "):
                    provided = authorization[7:].strip()
            use_admin_token = bool(
                admin_token
                and provided
                and secrets.compare_digest(provided.encode("utf-8"), admin_token.encode("utf-8"))
            )
            with app.state.session_factory() as session:
                user_row = None
                permissions: list[str] = []
                session_id = None
                if use_admin_token:
                    # The legacy admin token acts as the first enabled administrator.
                    users = session.scalars(select(User).where(User.enabled.is_(True))).all()
                    for candidate in users:
                        candidate_perms = auth_service.permissions_for(session, candidate)
                        if auth_service.is_full_admin(candidate_perms):
                            user_row = candidate
                            permissions = candidate_perms
                            break
                else:
                    found = auth_service.user_for_access_token(session, provided, secret=app.state.jwt_secret)
                    if found is not None:
                        user_row, session_row = found
                        permissions = auth_service.permissions_for(session, user_row)
                        session_id = session_row.id
                if user_row is None and not use_admin_token:
                    return _error(401, "auth_required", "请先登录")
                if (
                    not use_admin_token
                    and user_row is not None
                    and getattr(user_row, "must_change_password", False)
                    and path not in {
                        f"{API_PREFIX}/auth/me",
                        f"{API_PREFIX}/auth/change-password",
                        f"{API_PREFIX}/auth/logout",
                    }
                ):
                    return _error(403, "password_change_required", "首次登录请先修改密码")
                def _deny(code: str, message: str):
                    """F-10: record denied attempts (who tried which route and why)."""
                    try:
                        audit_service.record(
                            session,
                            action="access_denied",
                            username=getattr(user_row, "username", "") or "",
                            user_id=getattr(user_row, "id", None),
                            target_type="route",
                            target_id=f"{request.method} {path}"[:200],
                            summary=f"越权尝试被拒：{request.method} {path}（{code}）",
                            ip=audit_service.client_ip(request, getattr(request.app.state, "settings", None)),
                            detail={"method": request.method, "path": path, "code": code},
                        )
                    except Exception:
                        pass
                    return _error(403, code, message)
                if not use_admin_token:
                    needed = auth_service.permission_for_path(request.method, path)
                    if needed == auth_service.UNMAPPED_PERMISSION:
                        return _deny("route_unmapped", "接口尚未登记权限映射，已默认拒绝")
                    if needed and not auth_service.has_permission(permissions, needed):
                        return _deny("permission_denied", "没有权限执行此操作，请联系管理员为角色授予对应权限")
                    scope = auth_service.resource_scope_for_path(request.method, path)
                    if scope is not None and needed and user_row is not None:
                        resource_type, resource_id = scope
                        if not resource_grant_service.can_access(
                            session,
                            user_id=user_row.id,
                            role_id=user_row.role_id,
                            permissions=permissions,
                            resource_type=resource_type,
                            resource_id=resource_id,
                            permission_key=needed,
                        ):
                            return _deny(
                                "resource_forbidden",
                                "没有访问该资源的权限，请联系管理员在「资源授权」中授予",
                            )
                request.state.user = auth_service.user_out(user_row, session) if user_row is not None else None
                request.state.permissions = permissions
                request.state.session_id = session_id
                request.state.admin_token = use_admin_token
            return await call_next(request)
    elif admin_token:

        @app.middleware("http")
        async def _admin_token_guard(request: Request, call_next):
            """Require the optional admin token on every /api route.

            ``/api/health`` and ``/api/meta`` stay public so the console can
            boot and test connectivity / surface the settings form hint; all
            data, credentials and paid LLM routes need the token.
            """
            path = request.url.path
            public = {f"{API_PREFIX}/health", f"{API_PREFIX}/meta"}
            # 对外智能体 API 使用每个智能体自己的 API Key，不走全局管理令牌。
            open_api = path.startswith(f"{API_PREFIX}/open/")
            if (
                path.startswith(API_PREFIX)
                and path not in public
                and not open_api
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

    # ----------------------------------------------------------- security headers
    @app.middleware("http")
    async def _security_headers(request: Request, call_next):
        """Baseline hardening headers (CSP / anti-clickjacking / sniffing / referrer)."""
        response = await call_next(request)
        headers = response.headers
        headers.setdefault("X-Content-Type-Options", "nosniff")
        headers.setdefault("X-Frame-Options", "DENY")
        headers.setdefault("Referrer-Policy", "no-referrer")
        headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()")
        headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        if request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https":
            headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        path = request.url.path
        if path.startswith("/api/auth/"):
            headers.setdefault("Cache-Control", "no-store")
        if path.startswith("/docs") or path.startswith("/redoc") or path == "/openapi.json":
            # Swagger UI / ReDoc load their assets from jsDelivr and use inline boot scripts.
            headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
                "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; img-src 'self' data: https:; "
                "font-src 'self' data: https://cdn.jsdelivr.net; connect-src 'self'; object-src 'none'; "
                "frame-ancestors 'none'; base-uri 'self'",
            )
        else:
            headers.setdefault(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data: blob: https:; font-src 'self' data:; connect-src 'self'; "
                "media-src 'self' blob:; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; "
                "form-action 'self'",
            )
        return response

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

    for module in (meta, system, resource_grants, apps, credentials, model_configs, tools, knowledge, document, paragraph, retrieval, chat):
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
