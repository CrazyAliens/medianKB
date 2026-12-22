"""Tool registry: CRUD + OpenAPI / MCP JSON / Skills ZIP import (registration only)."""

from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..core.tools import (
    ALLOWED_CONFIG_KEYS,
    AUTH_TYPES,
    DATA_SOURCE_KINDS,
    MCP_TRANSPORTS,
    TOOL_TYPES,
)
from ..core.url_safety import UnsafeUrlError, check_outbound_url
from ..errors import ServiceError
from ..models import ToolConfig, ToolFolder
from ..schemas import ToolFolderIn, ToolImportIn, ToolIn, ToolUpdate
from .credentials import _secret, encrypt, mask_key

MAX_DEFINITION = 8000
MAX_INSTRUCTIONS = 20000
MAX_TEXT = 1000
MAX_SKILL_FILES_TEXT = 2000
MAX_SKILL_ZIP_BYTES = 10 * 1024 * 1024
MAX_SKILL_ZIP_ENTRIES = 500
MAX_SKILL_ZIP_UNCOMPRESSED = 50 * 1024 * 1024
MAX_SKILL_MD_BYTES = 512 * 1024


def _is_http_url(value: str) -> bool:
    parsed = urlsplit(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _clean(tool_type: str, raw: dict[str, Any] | None) -> dict[str, Any]:
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ServiceError(422, "config 必须是对象", "invalid_tool_config")
    allowed = ALLOWED_CONFIG_KEYS[tool_type]
    config: dict[str, Any] = {}
    for key in allowed:
        value = raw.get(key)
        if value is None:
            continue
        if not isinstance(value, (str, int, float, bool)):
            raise ServiceError(422, f"配置项 {key} 必须是字符串", "invalid_tool_config")
        config[key] = str(value).strip()
    return config


def _require_text(config: dict[str, Any], key: str, label: str, *, max_len: int = MAX_TEXT) -> str:
    value = config.get(key, "")
    if not value:
        raise ServiceError(422, f"{label}不能为空", "invalid_tool_config")
    if len(value) > max_len:
        raise ServiceError(422, f"{label}不能超过 {max_len} 个字符", "invalid_tool_config")
    return value


def _validate_url(value: str, label: str) -> None:
    if len(value) > 500:
        raise ServiceError(422, f"{label}过长", "invalid_tool_config")
    if not _is_http_url(value):
        raise ServiceError(422, f"{label}必须是 http:// 或 https:// 开头的完整地址", "invalid_tool_config")
    try:
        check_outbound_url(value, label=label)
    except UnsafeUrlError as exc:
        raise ServiceError(422, str(exc), "unsafe_tool_url") from exc


def sanitize_config(tool_type: str, raw: dict[str, Any] | None) -> dict[str, Any]:
    config = _clean(tool_type, raw)
    if tool_type == "tool":
        schema_url = config.get("openapi_url", "")
        if schema_url:
            _validate_url(schema_url, "OpenAPI Schema URL")
        endpoint = config.get("endpoint", "")
        if endpoint:
            _validate_url(endpoint, "API 基础地址")
        if not schema_url and not endpoint:
            raise ServiceError(422, "OpenAPI Schema URL 与 API 基础地址至少填写一个", "invalid_tool_config")
        auth_type = config.get("auth_type") or "none"
        if auth_type not in AUTH_TYPES:
            raise ServiceError(422, f"不支持的认证方式：{auth_type}", "invalid_tool_config")
        return {"openapi_url": schema_url, "endpoint": endpoint, "auth_type": auth_type}
    if tool_type == "workflow":
        return {"definition": _require_text(config, "definition", "工作流定义", max_len=MAX_DEFINITION)}
    if tool_type == "skills":
        result = {"instructions": _require_text(config, "instructions", "技能指令", max_len=MAX_INSTRUCTIONS)}
        files = config.get("files", "")
        if files:
            if len(files) > MAX_SKILL_FILES_TEXT:
                raise ServiceError(422, "技能附件清单过长", "invalid_tool_config")
            result["files"] = files
        return result
    if tool_type == "mcp":
        transport = config.get("transport") or "sse"
        if transport not in MCP_TRANSPORTS:
            raise ServiceError(422, f"不支持的 MCP 传输方式：{transport}", "invalid_tool_config")
        if transport == "stdio":
            command = _require_text(config, "command", "启动命令")
            return {"transport": "stdio", "url": "", "command": command}
        url = _require_text(config, "url", "MCP 服务地址")
        _validate_url(url, "MCP 服务地址")
        return {"transport": transport, "url": url, "command": ""}
    if tool_type == "data_source":
        kind = config.get("kind") or "http_api"
        if kind not in DATA_SOURCE_KINDS:
            raise ServiceError(422, f"不支持的数据源类型：{kind}", "invalid_tool_config")
        address = _require_text(config, "address", "连接地址")
        if kind in {"http_api", "vector_store"}:
            _validate_url(address, "连接地址")
        return {"kind": kind, "address": address}
    raise ServiceError(422, f"不支持的工具类型：{tool_type}", "invalid_tool_type")


def to_dict(row: ToolConfig, folder_name: str | None = None) -> dict[str, Any]:
    meta = TOOL_TYPES.get(row.tool_type, {})
    return {
        "id": row.id,
        "name": row.name,
        "description": row.description or "",
        "tool_type": row.tool_type,
        "tool_type_label": meta.get("label", row.tool_type),
        "folder_id": row.folder_id,
        "folder_name": folder_name,
        "config": dict(row.config or {}),
        "secret_set": row.secret_cipher is not None,
        "secret_hint": row.secret_hint or "",
        "enabled": bool(row.enabled),
        "create_time": row.create_time,
        "update_time": row.update_time,
    }


def _commit(session: Session) -> None:
    try:
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        raise ServiceError(500, "工具配置保存失败，请稍后重试", "database_error") from exc


def _store(
    session: Session,
    *,
    name: str,
    description: str,
    tool_type: str,
    config: dict[str, Any],
    secret: str | None,
    folder_id: str | None = None,
    enabled: bool = True,
    key_path: Path | None = None,
) -> ToolConfig:
    value = (secret or "").strip()
    row = ToolConfig(
        name=name[:150],
        description=(description or "")[:500],
        tool_type=tool_type,
        folder_id=folder_id,
        config=config,
        secret_cipher=encrypt(value, _secret(key_path)) if value else None,
        secret_hint=mask_key(value) if value else "",
        enabled=enabled,
    )
    session.add(row)
    _commit(session)
    session.refresh(row)
    return row


def get_tool(session: Session, tool_id: str) -> ToolConfig:
    row = session.get(ToolConfig, tool_id)
    if row is None:
        raise ServiceError(404, f"工具不存在：{tool_id}", "tool_not_found")
    return row


def list_tools(
    session: Session,
    tool_type: str | None = None,
    folder_id: str | None = None,
    root: bool = False,
) -> list[ToolConfig]:
    stmt = select(ToolConfig)
    if tool_type:
        if tool_type not in TOOL_TYPES:
            raise ServiceError(422, f"不支持的工具类型：{tool_type}", "invalid_tool_type")
        stmt = stmt.where(ToolConfig.tool_type == tool_type)
    if folder_id:
        get_folder(session, folder_id)
        stmt = stmt.where(ToolConfig.folder_id == folder_id)
    elif root:
        stmt = stmt.where(ToolConfig.folder_id.is_(None))
    return list(session.scalars(stmt.order_by(ToolConfig.update_time.desc())).all())


def create_tool(session: Session, payload: ToolIn, *, key_path: Path | None = None) -> ToolConfig:
    config = sanitize_config(payload.tool_type, payload.config)
    folder_id = _require_folder(session, payload.folder_id)
    return _store(
        session,
        name=payload.name,
        description=payload.description,
        tool_type=payload.tool_type,
        config=config,
        secret=payload.secret,
        folder_id=folder_id,
        enabled=payload.enabled,
        key_path=key_path,
    )


def update_tool(session: Session, row: ToolConfig, payload: ToolUpdate, *, key_path: Path | None = None) -> ToolConfig:
    data = payload.model_dump(exclude_unset=True)
    clear_secret = bool(data.pop("clear_secret", False))
    secret = data.pop("secret", None)
    new_type = data.get("tool_type", row.tool_type)
    if "config" in data or "tool_type" in data:
        raw_config = data.get("config", row.config)
        data["config"] = sanitize_config(new_type, raw_config)
    if "folder_id" in data:
        data["folder_id"] = _require_folder(session, data["folder_id"])
    for field, value in data.items():
        setattr(row, field, value)
    if isinstance(secret, str) and secret.strip():
        value = secret.strip()
        row.secret_cipher = encrypt(value, _secret(key_path))
        row.secret_hint = mask_key(value)
    elif clear_secret:
        row.secret_cipher = None
        row.secret_hint = ""
    _commit(session)
    session.refresh(row)
    return row


def delete_tool(session: Session, row: ToolConfig) -> None:
    from .agents import detach_agent_references

    detach_agent_references(session, tool_id=row.id)
    session.delete(row)
    _commit(session)


# --------------------------------------------------------------------- import
def _truncate(value: str, limit: int) -> str:
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _parse_openapi(data: dict[str, Any], name_override: str | None) -> dict[str, Any]:
    info = data.get("info") if isinstance(data.get("info"), dict) else {}
    name = (name_override or "").strip() or str(info.get("title") or "Imported API")
    description = str(info.get("description") or "")
    endpoint = ""
    servers = data.get("servers")
    if isinstance(servers, list) and servers and isinstance(servers[0], dict):
        url = servers[0].get("url")
        if isinstance(url, str):
            endpoint = url.strip()
    if endpoint:
        parsed = urlsplit(endpoint)
        if parsed.scheme in {"http", "https"} and parsed.netloc:
            endpoint = endpoint[:500]
        else:
            endpoint = ""
    if not endpoint and isinstance(data.get("host"), str):
        scheme = "https" if isinstance(data.get("schemes"), list) and "https" in data["schemes"] else "http"
        endpoint = f"{scheme}://{data['host']}{data.get('basePath', '')}"[:500]
        if not _is_http_url(endpoint):
            endpoint = ""
    return {"tool_type": "tool", "name": name, "description": description, "config": {"openapi_url": "", "endpoint": endpoint, "auth_type": "none"}}


def _parse_mcp(data: dict[str, Any], name_override: str | None) -> dict[str, Any]:
    servers = data.get("mcpServers")
    if not isinstance(servers, dict) or not servers:
        raise ServiceError(422, "MCP 配置缺少 mcpServers 对象", "invalid_import_format")
    first_name = str(next(iter(servers.keys())))
    entry = servers[first_name] if isinstance(servers.get(first_name), dict) else {}
    name = (name_override or "").strip() or first_name
    description = str(entry.get("description") or f"Imported MCP server: {first_name}")
    url = entry.get("url") if isinstance(entry.get("url"), str) else ""
    command = entry.get("command") if isinstance(entry.get("command"), str) else ""
    if url.strip():
        url = url.strip()
        if not _is_http_url(url):
            raise ServiceError(422, "MCP 配置里的 url 必须是 http(s) 地址", "invalid_import_format")
        transport = "sse" if url.rstrip("/").endswith("/sse") else "streamable_http"
        config = {"transport": transport, "url": url[:500], "command": ""}
    elif command.strip():
        args = entry.get("args") if isinstance(entry.get("args"), list) else []
        full = " ".join([command.strip(), *[str(a) for a in args if isinstance(a, (str, int))]])
        config = {"transport": "stdio", "url": "", "command": _truncate(full.strip(), MAX_TEXT)}
    else:
        raise ServiceError(422, "MCP 服务配置缺少 url 或 command", "invalid_import_format")
    return {"tool_type": "mcp", "name": name, "description": description, "config": config}


def _parse_generic(data: dict[str, Any], name_override: str | None) -> dict[str, Any]:
    name = (name_override or "").strip() or str(data.get("name") or data.get("title") or "Imported Tool")
    description = str(data.get("description") or "导入的通用 JSON 配置")
    endpoint = str(data.get("url") or data.get("endpoint") or "").strip()
    if endpoint and not _is_http_url(endpoint):
        endpoint = ""
    return {"tool_type": "tool", "name": name, "description": description, "config": {"openapi_url": "", "endpoint": endpoint[:500], "auth_type": "none"}}


def import_tool(session: Session, payload: ToolImportIn, *, key_path: Path | None = None) -> ToolConfig:
    raw = payload.content.strip()
    if not raw:
        raise ServiceError(422, "导入内容不能为空", "empty_import")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ServiceError(422, "仅支持合法 JSON 配置（OpenAPI / MCP / 通用 JSON）", "invalid_import_json") from exc
    if not isinstance(data, dict):
        raise ServiceError(422, "导入内容必须是 JSON 对象", "invalid_import_json")
    folder_id = _require_folder(session, payload.folder_id)
    fmt = payload.format
    is_openapi = isinstance(data.get("openapi"), str) or isinstance(data.get("swagger"), str)
    is_mcp = isinstance(data.get("mcpServers"), dict)
    if fmt == "auto":
        if is_openapi:
            fmt = "openapi"
        elif is_mcp:
            fmt = "mcp"
        else:
            fmt = "generic"
    if fmt == "openapi":
        if not is_openapi:
            raise ServiceError(422, "不是 OpenAPI / Swagger 文档", "invalid_import_format")
        parsed = _parse_openapi(data, payload.name)
    elif fmt == "mcp":
        parsed = _parse_mcp(data, payload.name)
    elif fmt == "generic":
        parsed = _parse_generic(data, payload.name)
    else:  # pragma: no cover - Literal guards this
        raise ServiceError(422, f"不支持的导入格式：{fmt}", "invalid_import_format")
    return _store(
        session,
        name=parsed["name"],
        description=parsed["description"],
        tool_type=parsed["tool_type"],
        config=parsed["config"],
        secret=None,
        folder_id=folder_id,
        enabled=True,
        key_path=key_path,
    )


# ------------------------------------------------------------- skills zip import
def _split_skill_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Split a SKILL.md into its small YAML front matter and Markdown body.

    Only scalar top-level fields are needed here (``name`` / ``description``);
    folded / literal block scalars (``>`` / ``|``) are supported so multi-line
    descriptions survive. No third-party YAML dependency is required.
    """
    text = text.lstrip("\ufeff")
    match = re.match(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", text, re.DOTALL)
    if not match:
        return {}, text.strip()
    fields: dict[str, str] = {}
    lines = match.group(1).splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip() or line[:1].isspace():
            index += 1
            continue
        key, sep, rest = line.partition(":")
        key = key.strip()
        if not sep or not re.fullmatch(r"[A-Za-z0-9_-]+", key):
            index += 1
            continue
        value = rest.strip()
        index += 1
        if value[:1] in {"|", ">"}:
            folded = value[0] == ">"
            collected: list[str] = []
            while index < len(lines) and (not lines[index].strip() or lines[index][:1].isspace()):
                collected.append(lines[index])
                index += 1
            while collected and not collected[-1].strip():
                collected.pop()
            indents = [len(item) - len(item.lstrip(" \t")) for item in collected if item.strip()]
            cut = min(indents) if indents else 0
            dedented = [item[cut:] if len(item) >= cut else "" for item in collected]
            if folded:
                value = " ".join(item.strip() for item in dedented).strip()
            else:
                value = "\n".join(dedented).strip()
        elif len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        fields[key] = value.strip()
    return fields, text[match.end():].strip()


def import_skills_zip(
    session: Session,
    *,
    filename: str | None,
    raw: bytes,
    name: str | None = None,
    description: str | None = None,
    folder_id: str | None = None,
    key_path: Path | None = None,
) -> ToolConfig:
    """Register one Skills tool from a ``.zip`` containing ``SKILL.md``.

    The bundle is inspected in memory only: ``SKILL.md`` (UTF-8) supplies the
    display name / description from its front matter and the Markdown body
    becomes ``config.instructions``. Other files are listed in
    ``config.files`` for reference but are never extracted or executed.
    """
    if not (filename or "").lower().endswith(".zip"):
        raise ServiceError(422, "请上传 .zip 格式的 Skills 压缩包", "invalid_skill_zip")
    if not raw:
        raise ServiceError(422, "ZIP 文件为空", "invalid_skill_zip")
    if len(raw) > MAX_SKILL_ZIP_BYTES:
        raise ServiceError(
            413,
            f"ZIP 文件不能超过 {MAX_SKILL_ZIP_BYTES // (1024 * 1024)} MB",
            "skill_zip_too_large",
        )
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except zipfile.BadZipFile as exc:
        raise ServiceError(422, "无法解析 ZIP 文件，请上传有效的 Skills 压缩包（.zip）", "invalid_skill_zip") from exc
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_SKILL_ZIP_ENTRIES:
            raise ServiceError(422, f"ZIP 内文件数量过多（最多 {MAX_SKILL_ZIP_ENTRIES} 个）", "invalid_skill_zip")
        if sum(max(info.file_size, 0) for info in infos) > MAX_SKILL_ZIP_UNCOMPRESSED:
            raise ServiceError(422, "ZIP 解压后体积过大", "invalid_skill_zip")
        entries: list[tuple[str, zipfile.ZipInfo]] = []
        for info in infos:
            path = info.filename.replace("\\", "/")
            if not path or info.is_dir() or path.endswith("/"):
                continue
            parts = path.split("/")
            if path.startswith("/") or re.match(r"^[A-Za-z]:", path) or ".." in parts:
                raise ServiceError(422, "ZIP 中存在不安全的文件路径", "invalid_skill_zip")
            if parts[0] == "__MACOSX" or parts[-1].lower() in {".ds_store", "thumbs.db"}:
                continue
            entries.append((path, info))
        skill_entries = [(path, info) for path, info in entries if path.rsplit("/", 1)[-1].lower() == "skill.md"]
        if not skill_entries:
            raise ServiceError(422, "ZIP 中未找到 SKILL.md（Skills 包需要在包内提供 SKILL.md）", "skill_md_missing")
        if len(skill_entries) > 1:
            raise ServiceError(422, "ZIP 中包含多个 SKILL.md，请每次只导入一个 Skills 包", "invalid_skill_zip")
        skill_path, skill_info = skill_entries[0]
        if skill_info.file_size > MAX_SKILL_MD_BYTES:
            raise ServiceError(422, "SKILL.md 文件过大", "invalid_skill_md")
        try:
            with archive.open(skill_info) as handle:
                raw_md = handle.read(MAX_SKILL_MD_BYTES + 1)
        except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError) as exc:
            raise ServiceError(422, "无法读取 ZIP 中的 SKILL.md", "invalid_skill_zip") from exc
        if len(raw_md) > MAX_SKILL_MD_BYTES:
            raise ServiceError(422, "SKILL.md 文件过大", "invalid_skill_md")
    try:
        text = raw_md.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ServiceError(422, "SKILL.md 必须是 UTF-8 编码的 Markdown 文本", "invalid_skill_md") from exc
    fields, body = _split_skill_frontmatter(text)
    if not body:
        raise ServiceError(422, "SKILL.md 缺少技能指令正文", "invalid_skill_md")
    if len(body) > MAX_INSTRUCTIONS:
        raise ServiceError(422, f"SKILL.md 正文超过 {MAX_INSTRUCTIONS} 个字符，无法保存为技能指令", "invalid_skill_md")
    parent = PurePosixPath(skill_path).parent.name
    fallback = Path(filename or "").stem or "Imported Skill"
    display_name = ((name or "").strip() or str(fields.get("name") or "").strip() or parent or fallback)[:150]
    display_desc = ((description or "").strip() or str(fields.get("description") or "").strip())[:500]
    manifest = "\n".join(f"{path} ({info.file_size} B)" for path, info in entries if path != skill_path)
    if len(manifest) > MAX_SKILL_FILES_TEXT:
        manifest = manifest[: MAX_SKILL_FILES_TEXT - 1] + "…"
    config: dict[str, Any] = {"instructions": body}
    if manifest:
        config["files"] = manifest
    return _store(
        session,
        name=display_name,
        description=display_desc,
        tool_type="skills",
        config=config,
        secret=None,
        folder_id=_require_folder(session, folder_id),
        enabled=True,
        key_path=key_path,
    )


# -------------------------------------------------------------------- folders
def _require_folder(session: Session, folder_id: str | None) -> str | None:
    if not folder_id:
        return None
    if session.get(ToolFolder, folder_id) is None:
        raise ServiceError(404, f"文件夹不存在：{folder_id}", "tool_folder_not_found")
    return folder_id


def get_folder(session: Session, folder_id: str) -> ToolFolder:
    row = session.get(ToolFolder, folder_id)
    if row is None:
        raise ServiceError(404, f"文件夹不存在：{folder_id}", "tool_folder_not_found")
    return row


def list_folders(session: Session) -> list[dict[str, Any]]:
    counts = dict(
        session.execute(
            select(ToolConfig.folder_id, func.count())
            .where(ToolConfig.folder_id.is_not(None))
            .group_by(ToolConfig.folder_id)
        ).all()
    )
    rows = session.scalars(select(ToolFolder).order_by(ToolFolder.create_time, ToolFolder.id)).all()
    return [
        {
            "id": row.id,
            "name": row.name,
            "tool_count": int(counts.get(row.id, 0)),
            "create_time": row.create_time,
            "update_time": row.update_time,
        }
        for row in rows
    ]


def create_folder(session: Session, payload: ToolFolderIn) -> ToolFolder:
    name = payload.name.strip()
    clash = session.scalar(select(ToolFolder.id).where(func.lower(ToolFolder.name) == name.lower()))
    if clash is not None:
        raise ServiceError(409, f"文件夹名称已存在：{name}", "tool_folder_name_conflict")
    row = ToolFolder(name=name)
    session.add(row)
    _commit(session)
    session.refresh(row)
    return row


def delete_folder(session: Session, folder_id: str) -> None:
    folder = get_folder(session, folder_id)
    try:
        session.execute(update(ToolConfig).where(ToolConfig.folder_id == folder.id).values(folder_id=None))
        session.delete(folder)
        session.commit()
    except SQLAlchemyError as exc:
        session.rollback()
        raise ServiceError(500, "删除文件夹失败，请稍后重试", "database_error") from exc
