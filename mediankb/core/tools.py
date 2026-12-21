"""Tool registry metadata (Dify-style "添加工具" categories).

Five storage categories are kept; "导入创建" is an action that parses an
OpenAPI / MCP JSON document and creates a row of the matching category.
Only registration is implemented: nothing here executes a tool yet.
"""

from __future__ import annotations

TOOL_TYPES: dict[str, dict[str, str]] = {
    "tool": {"label": "工具", "description": "脚本工具或工作流工具", "hint": "登记 OpenAPI Schema 描述的 HTTP 工具"},
    "workflow": {"label": "工作流", "description": "把工作流发布为可调用工具", "hint": "登记工作流定义（YAML / JSON 文本）"},
    "skills": {
        "label": "Skills",
        "description": "可复用的技能指令包",
        "hint": "登记 Markdown 技能指令，或从含 SKILL.md 的 ZIP 技能包导入",
    },
    "mcp": {"label": "MCP", "description": "Model Context Protocol 服务", "hint": "登记 SSE / Streamable HTTP / stdio MCP 服务"},
    "data_source": {"label": "数据源", "description": "外部数据连接", "hint": "登记 HTTP API / 数据库 / 文件 / 向量库连接信息"},
}
ALLOWED_CONFIG_KEYS: dict[str, tuple[str, ...]] = {
    "tool": ("openapi_url", "endpoint", "auth_type"),
    "workflow": ("definition",),
    "skills": ("instructions", "files"),
    "mcp": ("transport", "url", "command"),
    "data_source": ("kind", "address"),
}
MCP_TRANSPORTS = ("sse", "streamable_http", "stdio")
DATA_SOURCE_KINDS = ("http_api", "database", "file", "vector_store")
AUTH_TYPES = ("none", "bearer", "api_key")
IMPORT_FORMATS = ("auto", "openapi", "mcp", "generic")
