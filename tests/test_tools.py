"""Tool registry tests: five categories, validation, encrypted secret, import."""

from __future__ import annotations

import io
import json
import sqlite3
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
from sqlalchemy import inspect, select, text

from mediankb import create_app
from mediankb.config import Settings
from mediankb.database import create_engine_for, init_database
from mediankb.models import ToolConfig
from mediankb.services import tools as tools_service


def make_app():
    return create_app(Settings(db_path=Path(":memory:"), embedder_kind="hash", hash_dim=128))


def tool_payload(**extra):
    base = {
        "name": "天气查询",
        "description": "通过 OpenAPI 登记的 HTTP 工具",
        "tool_type": "tool",
        "config": {
            "openapi_url": "https://example.com/openapi.json",
            "endpoint": "https://api.example.com/v1",
            "auth_type": "bearer",
            "unexpected": "must-be-dropped",
        },
        "secret": "sk-tool-secret-12345678",
    }
    base.update(extra)
    return base


class ToolApiTests(unittest.TestCase):
    def setUp(self):
        self.app = make_app()
        self.client = TestClient(self.app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def post(self, payload):
        return self.client.post("/api/tools", json=payload)

    def test_five_tool_types(self):
        data = self.client.get("/api/tool-types").json()
        self.assertEqual(data["total"], 5)
        self.assertEqual([i["key"] for i in data["items"]], ["tool", "workflow", "skills", "mcp", "data_source"])
        self.assertEqual([i["label"] for i in data["items"]], ["工具", "工作流", "Skills", "MCP", "数据源"])
        self.assertEqual(data["items"][0]["description"], "脚本工具或工作流工具")
        self.assertTrue(all(i["hint"] for i in data["items"]))

    def test_create_tool_hides_secret_and_sanitizes_config(self):
        r = self.post(tool_payload())
        self.assertEqual(r.status_code, 201, r.text)
        data = r.json()
        self.assertEqual(data["tool_type_label"], "工具")
        self.assertEqual(data["name"], "天气查询")
        self.assertNotIn("sk-tool-secret-12345678", r.text)
        self.assertTrue(data["secret_set"])
        self.assertEqual(data["secret_hint"], "sk***5678")
        self.assertEqual(data["config"], {
            "openapi_url": "https://example.com/openapi.json",
            "endpoint": "https://api.example.com/v1",
            "auth_type": "bearer",
        })
        self.assertNotIn("unexpected", data["config"])
        with self.app.state.session_factory() as session:
            row = session.scalar(select(ToolConfig))
            self.assertNotIn(b"sk-tool-secret-12345678", row.secret_cipher)
            raw = session.execute(text("SELECT secret_cipher FROM tool_config")).scalar_one()
            self.assertNotIn(b"sk-tool-secret-12345678", raw)
        listed = self.client.get("/api/tools").json()
        self.assertEqual(listed["total"], 1)
        self.assertNotIn("sk-tool-secret-12345678", json.dumps(listed))

    def test_tool_validation(self):
        bad = [
            ({**tool_payload(), "config": {}}, 422, "invalid_tool_config"),
            ({**tool_payload(), "config": {"openapi_url": "ftp://x"}}, 422, "invalid_tool_config"),
            ({**tool_payload(), "config": {"openapi_url": "https://x.test/s.json", "endpoint": "not-a-url"}}, 422, "invalid_tool_config"),
            ({**tool_payload(), "config": {"openapi_url": "https://x.test/s.json", "auth_type": "oauth"}}, 422, "invalid_tool_config"),
            ({**tool_payload(), "name": "   "}, 422, "validation_error"),
            ({**tool_payload(), "tool_type": "unknown"}, 422, "validation_error"),
        ]
        for payload, status, code in bad:
            with self.subTest(code=code, payload=payload.get("config")):
                r = self.post(payload)
                self.assertEqual(r.status_code, status, r.text)
                self.assertEqual(r.json()["error"]["code"], code)

    def test_endpoint_only_tool_is_allowed(self):
        r = self.post({**tool_payload(), "config": {"endpoint": "https://api.example.com/v1"}})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["config"]["openapi_url"], "")

    def test_workflow_tool(self):
        r = self.post({"name": "日报工作流", "tool_type": "workflow", "config": {"definition": "steps:\n  - id: fetch\n    tool: http"}})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["tool_type_label"], "工作流")
        self.assertFalse(r.json()["secret_set"])
        missing = self.post({"name": "空工作流", "tool_type": "workflow", "config": {}})
        self.assertEqual(missing.status_code, 422)
        too_long = self.post({"name": "长", "tool_type": "workflow", "config": {"definition": "x" * 8001}})
        self.assertEqual(too_long.status_code, 422)

    def test_skills_tool(self):
        r = self.post({"name": "合同审查", "tool_type": "skills", "config": {"instructions": "# 审查\n1. 检查金额\n2. 检查条款", "extra": "x"}})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["tool_type_label"], "Skills")
        self.assertIn("检查金额", r.json()["config"]["instructions"])
        self.assertNotIn("extra", r.json()["config"])
        missing = self.post({"name": "空技能", "tool_type": "skills", "config": {"instructions": "  "}})
        self.assertEqual(missing.status_code, 422)

    def test_mcp_transports(self):
        sse = self.post({"name": "SSE MCP", "tool_type": "mcp", "config": {"transport": "sse", "url": "https://mcp.example.com/sse"}})
        self.assertEqual(sse.status_code, 201, sse.text)
        self.assertEqual(sse.json()["config"], {"transport": "sse", "url": "https://mcp.example.com/sse", "command": ""})
        http = self.post({"name": "HTTP MCP", "tool_type": "mcp", "config": {"transport": "streamable_http", "url": "https://mcp.example.com/mcp"}})
        self.assertEqual(http.status_code, 201, http.text)
        stdio = self.post({"name": "stdio MCP", "tool_type": "mcp", "config": {"transport": "stdio", "command": "npx -y @modelcontextprotocol/server-filesystem /data"}})
        self.assertEqual(stdio.status_code, 201, stdio.text)
        self.assertEqual(stdio.json()["config"]["url"], "")
        self.assertIn("npx", stdio.json()["config"]["command"])
        for payload in (
            {"name": "缺地址", "tool_type": "mcp", "config": {"transport": "sse"}},
            {"name": "缺命令", "tool_type": "mcp", "config": {"transport": "stdio"}},
            {"name": "坏传输", "tool_type": "mcp", "config": {"transport": "websocket", "url": "https://x.test"}},
            {"name": "坏地址", "tool_type": "mcp", "config": {"transport": "sse", "url": "mcp.example.com"}},
        ):
            with self.subTest(name=payload["name"]):
                self.assertEqual(self.post(payload).status_code, 422)

    def test_data_source_kinds(self):
        for kind, address in (
            ("http_api", "https://api.example.com/data"),
            ("vector_store", "https://vec.example.com:8000"),
            ("database", "postgresql://db.internal:5432/kb"),
            ("file", "D:/shared/exports"),
        ):
            with self.subTest(kind=kind):
                r = self.post({"name": f"源-{kind}", "tool_type": "data_source", "config": {"kind": kind, "address": address}})
                self.assertEqual(r.status_code, 201, r.text)
                self.assertEqual(r.json()["config"]["kind"], kind)
        for payload in (
            {"name": "缺地址", "tool_type": "data_source", "config": {"kind": "http_api"}},
            {"name": "坏类型", "tool_type": "data_source", "config": {"kind": "redis", "address": "x"}},
            {"name": "坏地址", "tool_type": "data_source", "config": {"kind": "http_api", "address": "example.com"}},
        ):
            self.assertEqual(self.post(payload).status_code, 422, payload["name"])

    def test_update_secret_and_validation(self):
        cid = self.post(tool_payload()).json()["id"]
        r = self.client.patch(f"/api/tools/{cid}", json={"name": "新名称", "config": {"openapi_url": "https://example.com/v2.json", "auth_type": "bearer"}})
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertEqual(data["name"], "新名称")
        self.assertEqual(data["config"]["openapi_url"], "https://example.com/v2.json")
        self.assertTrue(data["secret_set"])
        self.assertEqual(data["secret_hint"], "sk***5678")
        r = self.client.patch(f"/api/tools/{cid}", json={"secret": "sk-rotated-secret-9999"})
        self.assertEqual(r.json()["secret_hint"], "sk***9999")
        self.assertNotIn("sk-rotated-secret-9999", r.text)
        r = self.client.patch(f"/api/tools/{cid}", json={"clear_secret": True})
        self.assertFalse(r.json()["secret_set"])
        self.assertEqual(r.json()["secret_hint"], "")
        for body in ({"name": None}, {"config": None}, {"enabled": None}, {"name": "   "}):
            with self.subTest(body=body):
                self.assertEqual(self.client.patch(f"/api/tools/{cid}", json=body).status_code, 422)
        # explicit null secret means "keep the stored secret", not an error
        self.assertEqual(self.client.patch(f"/api/tools/{cid}", json={"secret": None}).status_code, 200)
        self.assertEqual(self.client.patch(f"/api/tools/{cid}", json={"config": {}}).status_code, 422)
        self.assertEqual(self.client.patch(f"/api/tools/{cid}", json={"tool_type": "workflow"}).status_code, 422)
        r = self.client.patch(f"/api/tools/{cid}", json={"tool_type": "workflow", "config": {"definition": "steps: []"}})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["tool_type_label"], "工作流")

    def test_filter_and_delete(self):
        self.post(tool_payload())
        self.post({"name": "技能A", "tool_type": "skills", "config": {"instructions": "do x"}})
        self.assertEqual(self.client.get("/api/tools").json()["total"], 2)
        skills = self.client.get("/api/tools?type=skills").json()
        self.assertEqual(skills["total"], 1)
        self.assertEqual(skills["items"][0]["name"], "技能A")
        self.assertEqual(self.client.get("/api/tools?type=nope").status_code, 422)
        cid = skills["items"][0]["id"]
        self.assertEqual(self.client.delete(f"/api/tools/{cid}").status_code, 204)
        self.assertEqual(self.client.get(f"/api/tools/{cid}").status_code, 404)
        self.assertEqual(self.client.patch(f"/api/tools/{cid}", json={"description": "x"}).status_code, 404)

    def test_folders_and_assignment(self):
        self.assertEqual(self.client.get("/api/tool-folders").json()["total"], 0)
        r = self.client.post("/api/tool-folders", json={"name": "办公"})
        self.assertEqual(r.status_code, 201, r.text)
        fid = r.json()["id"]
        self.assertEqual(self.client.post("/api/tool-folders", json={"name": "办公"}).status_code, 409)
        self.assertEqual(self.client.post("/api/tool-folders", json={"name": "  "}).status_code, 422)
        in_folder = self.client.post("/api/tools", json=tool_payload(name="带目录工具", folder_id=fid))
        self.assertEqual(in_folder.status_code, 201, in_folder.text)
        t1 = in_folder.json()
        self.assertEqual(t1["folder_id"], fid)
        self.assertEqual(t1["folder_name"], "办公")
        t2 = self.post(tool_payload(name="根目录工具")).json()
        self.assertIsNone(t2["folder_id"])
        self.assertIsNone(t2["folder_name"])
        self.assertEqual(self.client.get(f"/api/tools?folder_id={fid}").json()["total"], 1)
        self.assertEqual(self.client.get(f"/api/tools?folder_id={fid}").json()["items"][0]["name"], "带目录工具")
        root = self.client.get("/api/tools?root=true").json()
        self.assertEqual(root["total"], 1)
        self.assertEqual(root["items"][0]["name"], "根目录工具")
        self.assertEqual(self.client.get("/api/tools?folder_id=nope").status_code, 404)
        folders = self.client.get("/api/tool-folders").json()
        self.assertEqual(folders["items"][0]["tool_count"], 1)
        self.assertEqual(self.post(tool_payload(name="未知目录", folder_id="nope")).status_code, 404)
        imp = self.client.post("/api/tools/import", json={
            "content": json.dumps({"name": "导入到目录", "endpoint": "https://api.example.com"}),
            "folder_id": fid,
        })
        self.assertEqual(imp.status_code, 201, imp.text)
        self.assertEqual(imp.json()["folder_name"], "办公")
        moved = self.client.patch(f"/api/tools/{t2['id']}", json={"folder_id": fid})
        self.assertEqual(moved.json()["folder_name"], "办公")
        rooted = self.client.patch(f"/api/tools/{t2['id']}", json={"folder_id": None})
        self.assertEqual(rooted.status_code, 200, rooted.text)
        self.assertIsNone(rooted.json()["folder_id"])
        self.assertEqual(self.client.patch(f"/api/tools/{t2['id']}", json={"folder_id": "nope"}).status_code, 404)
        self.assertEqual(self.client.delete(f"/api/tool-folders/{fid}").status_code, 204)
        self.assertEqual(self.client.delete(f"/api/tool-folders/{fid}").status_code, 404)
        self.assertEqual(self.client.get("/api/tool-folders").json()["total"], 0)
        after = self.client.get(f"/api/tools/{t1['id']}").json()
        self.assertIsNone(after["folder_id"])
        self.assertIsNone(after["folder_name"])
        self.assertEqual(self.client.get("/api/tools?root=true").json()["total"], 3)

    def test_init_database_adds_folder_column_to_old_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "old.db"
            con = sqlite3.connect(db_path)
            con.execute(
                "CREATE TABLE tool_config (id VARCHAR(36) PRIMARY KEY, name VARCHAR(150) NOT NULL, "
                "description VARCHAR(500) NOT NULL, tool_type VARCHAR(32) NOT NULL, config JSON NOT NULL, "
                "secret_cipher BLOB, secret_hint VARCHAR(32) NOT NULL, enabled BOOLEAN NOT NULL, "
                "create_time DATETIME NOT NULL, update_time DATETIME NOT NULL)"
            )
            con.commit()
            con.close()
            engine = create_engine_for(db_path)
            init_database(engine)
            columns = {c["name"] for c in inspect(engine).get_columns("tool_config")}
            self.assertIn("folder_id", columns)
            self.assertIn("tool_folder", inspect(engine).get_table_names())
            engine.dispose()

    def test_import_openapi(self):
        doc = {
            "openapi": "3.0.0",
            "info": {"title": "Pet API", "description": "Pet operations"},
            "servers": [{"url": "https://pet.example.com/v2"}],
            "paths": {"/pets": {"get": {}}},
        }
        r = self.client.post("/api/tools/import", json={"content": json.dumps(doc)})
        self.assertEqual(r.status_code, 201, r.text)
        data = r.json()
        self.assertEqual(data["tool_type"], "tool")
        self.assertEqual(data["name"], "Pet API")
        self.assertEqual(data["description"], "Pet operations")
        self.assertEqual(data["config"]["endpoint"], "https://pet.example.com/v2")
        self.assertEqual(data["config"]["openapi_url"], "")
        self.assertFalse(data["secret_set"])
        named = self.client.post("/api/tools/import", json={"content": json.dumps(doc), "name": "宠物接口"}).json()
        self.assertEqual(named["name"], "宠物接口")
        # Imported tools are editable once an endpoint/schema URL exists.
        r = self.client.patch(f"/api/tools/{data['id']}", json={"description": "edited"})
        self.assertEqual(r.status_code, 200, r.text)

    def test_import_mcp(self):
        content = json.dumps({"mcpServers": {"filesystem": {"command": "npx", "args": ["-y", "@modelcontextprotocol/server-filesystem", "/data"]}}})
        r = self.client.post("/api/tools/import", json={"content": content})
        self.assertEqual(r.status_code, 201, r.text)
        data = r.json()
        self.assertEqual(data["tool_type"], "mcp")
        self.assertEqual(data["name"], "filesystem")
        self.assertEqual(data["config"]["transport"], "stdio")
        self.assertIn("npx -y @modelcontextprotocol/server-filesystem /data", data["config"]["command"])
        url_doc = json.dumps({"mcpServers": {"remote": {"url": "https://mcp.example.com/sse"}}})
        data2 = self.client.post("/api/tools/import", json={"content": url_doc}).json()
        self.assertEqual(data2["config"]["transport"], "sse")
        data3 = self.client.post("/api/tools/import", json={"content": json.dumps({"mcpServers": {"remote2": {"url": "https://mcp.example.com/mcp"}}})}).json()
        self.assertEqual(data3["config"]["transport"], "streamable_http")
        bad = self.client.post("/api/tools/import", json={"content": json.dumps({"mcpServers": {"empty": {}}})})
        self.assertEqual(bad.status_code, 422)

    def test_import_generic_and_errors(self):
        r = self.client.post("/api/tools/import", json={"content": json.dumps({"name": "通用工具", "description": "来自 JSON", "endpoint": "https://api.example.com"})})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["tool_type"], "tool")
        self.assertEqual(r.json()["name"], "通用工具")
        self.assertEqual(r.json()["config"]["endpoint"], "https://api.example.com")
        errors = [
            ("{not json", "invalid_import_json"),
            ("[1,2,3]", "invalid_import_json"),
            ("   ", "empty_import"),
            (json.dumps({"name": "x"}), "invalid_import_format"),
        ]
        for body, code in errors[:3]:
            rr = self.client.post("/api/tools/import", json={"content": body})
            self.assertEqual(rr.status_code, 422, body)
            self.assertEqual(rr.json()["error"]["code"], code)
        # explicit format mismatch
        rr = self.client.post("/api/tools/import", json={"content": json.dumps({"name": "x"}), "format": "openapi"})
        self.assertEqual(rr.status_code, 422)
        self.assertEqual(rr.json()["error"]["code"], "invalid_import_format")
        rr = self.client.post("/api/tools/import", json={"content": json.dumps({"name": "x"}), "format": "mcp"})
        self.assertEqual(rr.status_code, 422)
        rr = self.client.post("/api/tools/import", json={"content": "x" * 50001})
        self.assertEqual(rr.status_code, 422)

    @staticmethod
    def _zip(entries):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, content in entries.items():
                archive.writestr(name, content)
        return buffer.getvalue()

    def test_import_skills_zip_with_frontmatter(self):
        skill_md = (
            "---\r\n"
            "name: pdf-tables\r\n"
            "description: >\r\n"
            "  Extract tables from PDF files.\r\n"
            "  Works offline.\r\n"
            "license: MIT\r\n"
            "---\r\n"
            "\r\n"
            "# PDF Tables\r\n\r\n"
            "1. Run pdftotext\r\n"
            "2. Return the markdown table\r\n"
        )
        blob = self._zip({
            "pdf-tables/SKILL.md": skill_md.encode("utf-8"),
            "pdf-tables/scripts/extract.py": b"print('hi')\n",
            "pdf-tables/references/guide.md": b"# guide\n",
            "__MACOSX/pdf-tables/._SKILL.md": b"junk",
            "pdf-tables/.DS_Store": b"junk",
        })
        r = self.client.post(
            "/api/tools/import-skills-zip",
            files={"file": ("pdf-tables.zip", blob, "application/zip")},
        )
        self.assertEqual(r.status_code, 201, r.text)
        data = r.json()
        self.assertEqual(data["tool_type"], "skills")
        self.assertEqual(data["tool_type_label"], "Skills")
        self.assertEqual(data["name"], "pdf-tables")
        self.assertEqual(data["description"], "Extract tables from PDF files. Works offline.")
        self.assertIn("# PDF Tables", data["config"]["instructions"])
        self.assertNotIn("description:", data["config"]["instructions"])
        self.assertNotIn("license", data["config"]["instructions"])
        self.assertIn("scripts/extract.py", data["config"]["files"])
        self.assertIn("references/guide.md", data["config"]["files"])
        self.assertNotIn("__MACOSX", data["config"]["files"])
        self.assertNotIn(".DS_Store", data["config"]["files"])
        self.assertFalse(data["secret_set"])
        # Imported rows are ordinary editable Skills; the manifest survives an edit.
        r = self.client.patch(
            f"/api/tools/{data['id']}",
            json={"config": {"instructions": data["config"]["instructions"], "files": data["config"]["files"]}},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("extract.py", r.json()["config"]["files"])
        self.assertEqual(self.client.get("/api/tools?type=skills").json()["total"], 1)

    def test_skills_zip_name_override_folder_and_fallbacks(self):
        fid = self.client.post("/api/tool-folders", json={"name": "技能库"}).json()["id"]
        body = "# 季度复盘\n\n1. 收集数据\n2. 生成报告\n"
        r = self.client.post(
            "/api/tools/import-skills-zip",
            files={"file": ("quarter-review.zip", self._zip({"quarter-review/SKILL.md": body}), "application/zip")},
            data={"folder_id": fid},
        )
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["name"], "quarter-review")
        self.assertEqual(r.json()["config"]["instructions"], body.strip())
        self.assertEqual(r.json()["folder_name"], "技能库")
        self.assertNotIn("files", r.json()["config"])

        quoted = "---\nname: from-front\ndescription: \"Quoted: desc\"\n---\nDo the thing.\n"
        r2 = self.client.post(
            "/api/tools/import-skills-zip",
            files={"file": ("x.zip", self._zip({"SKILL.md": quoted}), "application/zip")},
            data={"name": "覆盖名称", "description": "覆盖描述"},
        )
        self.assertEqual(r2.status_code, 201, r2.text)
        self.assertEqual(r2.json()["name"], "覆盖名称")
        self.assertEqual(r2.json()["description"], "覆盖描述")
        self.assertEqual(r2.json()["config"]["instructions"], "Do the thing.")

        plain = self.client.post(
            "/api/tools/import-skills-zip",
            files={"file": ("x.zip", self._zip({"SKILL.md": quoted}), "application/zip")},
        ).json()
        self.assertEqual(plain["name"], "from-front")
        self.assertEqual(plain["description"], "Quoted: desc")

    def test_skills_zip_errors(self):
        def post(blob, filename="skill.zip", data=None):
            return self.client.post(
                "/api/tools/import-skills-zip",
                files={"file": (filename, blob, "application/zip")},
                data=data or {},
            )

        cases = [
            (b"not a zip", "skill.zip", "invalid_skill_zip"),
            (self._zip({"README.md": "# hi"}), "skill.zip", "skill_md_missing"),
            (self._zip({"a/SKILL.md": "# A\nbody", "b/SKILL.md": "# B\nbody"}), "skill.zip", "invalid_skill_zip"),
            (self._zip({"skill/SKILL.md": "---\nname: x\n---\n"}), "skill.zip", "invalid_skill_md"),
            (self._zip({"../evil/SKILL.md": "# x\nbody"}), "skill.zip", "invalid_skill_zip"),
            (self._zip({"skill/SKILL.md": "# " + "x" * 20001}), "skill.zip", "invalid_skill_md"),
            (self._zip({"skill/SKILL.md": "# ok\nbody"}), "skill.txt", "invalid_skill_zip"),
        ]
        for blob, filename, code in cases:
            with self.subTest(code=code, filename=filename):
                r = post(blob, filename)
                self.assertEqual(r.status_code, 422, r.text)
                self.assertEqual(r.json()["error"]["code"], code)
        self.assertEqual(post(self._zip({"skill/SKILL.md": "# ok\nbody"}), data={"folder_id": "nope"}).status_code, 404)
        self.assertEqual(self.client.get("/api/tools").json()["total"], 0)
        # Oversized uploads are rejected with 413 without touching the registry.
        with mock.patch.object(tools_service, "MAX_SKILL_ZIP_BYTES", 64):
            big = self._zip({"skill/SKILL.md": "# ok\n" + "body " * 64})
            r = post(big)
        self.assertEqual(r.status_code, 413, r.text)
        self.assertEqual(r.json()["error"]["code"], "skill_zip_too_large")
        self.assertEqual(self.client.get("/api/tools").json()["total"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
