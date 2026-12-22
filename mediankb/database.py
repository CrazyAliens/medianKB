"""SQLite engine setup and per-request sessions."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool


class Base(DeclarativeBase):
    pass


def create_engine_for(db_path: Path | str) -> Engine:
    """Create a SQLite engine tuned for a small concurrent web service.

    File databases use WAL so readers are never blocked by a writer. The
    in-memory flavour keeps one shared connection (StaticPool) because every
    new SQLite ``:memory:`` connection would otherwise see an empty database.
    """
    path = str(db_path)
    is_memory = path == ":memory:"
    if not is_memory:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        url = f"sqlite:///{Path(path).as_posix()}"
        kwargs: dict = {"connect_args": {"check_same_thread": False, "timeout": 30}}
    else:
        url = "sqlite://"
        kwargs = {
            "connect_args": {"check_same_thread": False},
            "poolclass": StaticPool,
        }
    engine = create_engine(url, future=True, **kwargs)

    @event.listens_for(engine, "connect")
    def _set_pragmas(dbapi_connection, _connection_record) -> None:  # type: ignore[no-untyped-def]
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys = ON")
            cursor.execute("PRAGMA busy_timeout = 30000")
            if not is_memory:
                cursor.execute("PRAGMA journal_mode = WAL")
                cursor.execute("PRAGMA synchronous = NORMAL")
        finally:
            cursor.close()

    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


def init_database(engine: Engine) -> None:
    # Import for side effect: registers every mapped table on Base.metadata.
    from . import models  # noqa: F401

    Base.metadata.create_all(engine)
    # Lightweight in-place migration for SQLite files created by older versions:
    # v0.6 added tool_config.folder_id; create_all() does not alter existing tables.
    inspector = inspect(engine)
    if "tool_config" in inspector.get_table_names():
        columns = {column["name"] for column in inspector.get_columns("tool_config")}
        if "folder_id" not in columns:
            with engine.begin() as connection:
                connection.execute(text("ALTER TABLE tool_config ADD COLUMN folder_id VARCHAR(36)"))
    # v0.7 added per-knowledge upload limits (每次上传最多文件数 / 每个文档最大 MB).
    if "knowledge" in inspector.get_table_names():
        knowledge_columns = {column["name"] for column in inspector.get_columns("knowledge")}
        with engine.begin() as connection:
            if "max_files_per_upload" not in knowledge_columns:
                connection.execute(
                    text("ALTER TABLE knowledge ADD COLUMN max_files_per_upload INTEGER NOT NULL DEFAULT 50")
                )
            if "max_file_size_mb" not in knowledge_columns:
                connection.execute(text("ALTER TABLE knowledge ADD COLUMN max_file_size_mb FLOAT"))
    # v0.12.0: MaxKB-style 智能体 — folder / settings / publish state on studio_app,
    # and per-agent chat log attribution on chat_record.
    tables = set(inspector.get_table_names())
    if "studio_app" in tables:
        app_columns = {column["name"] for column in inspector.get_columns("studio_app")}
        with engine.begin() as connection:
            if "folder_id" not in app_columns:
                connection.execute(text("ALTER TABLE studio_app ADD COLUMN folder_id VARCHAR(36)"))
            if "settings" not in app_columns:
                connection.execute(text("ALTER TABLE studio_app ADD COLUMN settings JSON NOT NULL DEFAULT '{}'"))
            if "published" not in app_columns:
                connection.execute(text("ALTER TABLE studio_app ADD COLUMN published BOOLEAN NOT NULL DEFAULT 0"))
            if "publish_time" not in app_columns:
                connection.execute(text("ALTER TABLE studio_app ADD COLUMN publish_time DATETIME"))
            if "api_key_cipher" not in app_columns:
                connection.execute(text("ALTER TABLE studio_app ADD COLUMN api_key_cipher BLOB"))
            if "api_key_hint" not in app_columns:
                connection.execute(
                    text("ALTER TABLE studio_app ADD COLUMN api_key_hint VARCHAR(32) NOT NULL DEFAULT ''")
                )
            connection.execute(
                text("CREATE INDEX IF NOT EXISTS ix_studio_app_folder_id ON studio_app (folder_id)")
            )
    if "chat_record" in tables:
        chat_columns = {column["name"] for column in inspector.get_columns("chat_record")}
        if "app_id" not in chat_columns:
            with engine.begin() as connection:
                connection.execute(text("ALTER TABLE chat_record ADD COLUMN app_id VARCHAR(36)"))
                connection.execute(text("CREATE INDEX IF NOT EXISTS ix_chat_record_app_id ON chat_record (app_id)"))
        if "conversation_id" not in chat_columns:
            with engine.begin() as connection:
                connection.execute(text("ALTER TABLE chat_record ADD COLUMN conversation_id VARCHAR(36)"))
                connection.execute(
                    text("CREATE INDEX IF NOT EXISTS ix_chat_record_conversation_id ON chat_record (conversation_id)")
                )
    # v0.17.0: related questions per paragraph (生成问题 / 手动编辑).
    if "paragraph" in tables:
        paragraph_columns = {column["name"] for column in inspector.get_columns("paragraph")}
        if "questions" not in paragraph_columns:
            with engine.begin() as connection:
                connection.execute(text("ALTER TABLE paragraph ADD COLUMN questions JSON NOT NULL DEFAULT '[]'"))
    # v0.19: user_session switched from opaque tokens (id = sha256(token)) to
    # refresh-token families (id = stable session id, refresh_hash = sha256(refresh)).
    # Old rows cannot be reused; drop and recreate so everyone logs in again.
    if "user_session" in tables:
        session_columns = {column["name"] for column in inspector.get_columns("user_session")}
        if "refresh_hash" not in session_columns:
            models.UserSession.__table__.drop(bind=engine, checkfirst=True)
            models.UserSession.__table__.create(bind=engine)
    # v0.21: per-resource action sets on resource_grant (NULL = legacy level row).
    if "resource_grant" in tables:
        grant_columns = {column["name"] for column in inspector.get_columns("resource_grant")}
        if "actions" not in grant_columns:
            with engine.begin() as connection:
                connection.execute(text("ALTER TABLE resource_grant ADD COLUMN actions JSON"))
    # v0.25: forced password change flag for default-password bootstrap admin.
    if "app_user" in tables:
        user_columns = {column["name"] for column in inspector.get_columns("app_user")}
        if "must_change_password" not in user_columns:
            with engine.begin() as connection:
                connection.execute(
                    text("ALTER TABLE app_user ADD COLUMN must_change_password BOOLEAN NOT NULL DEFAULT 0")
                )
    # v0.24: explicit flag for the protected 系统管理员 role (replaces heuristics).
    if "app_role" in tables:
        role_columns = {column["name"] for column in inspector.get_columns("app_role")}
        if "is_system_admin" not in role_columns:
            with engine.begin() as connection:
                connection.execute(
                    text("ALTER TABLE app_role ADD COLUMN is_system_admin BOOLEAN NOT NULL DEFAULT 0")
                )


def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    session = factory()
    try:
        yield session
    finally:
        session.close()
