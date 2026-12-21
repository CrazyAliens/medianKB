"""Swagger / OpenAPI documentation is fully localised in Chinese (v0.17.0)."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from mediankb import create_app
from mediankb.config import Settings
from mediankb.openapi_docs import API_DOCS, API_TAGS

CJK = re.compile(r"[\u4e00-\u9fff]")


class ApiDocsTests(unittest.TestCase):
    def test_every_operation_has_chinese_summary_description_and_tag(self):
        app = create_app(Settings(db_path=Path(":memory:"), embedder_kind="hash", hash_dim=128))
        with TestClient(app) as client:
            schema = client.get("/openapi.json").json()
        tag_names = {tag["name"] for tag in API_TAGS}
        self.assertIn("模型配置", tag_names)
        self.assertEqual({tag["name"] for tag in schema["tags"]}, tag_names)

        operations = {}
        for path, methods in schema["paths"].items():
            for method, operation in methods.items():
                if method in {"get", "post", "put", "patch", "delete"}:
                    operations[(method.upper(), path)] = operation
        self.assertEqual(len(operations), 56, "新增接口后请在 mediankb/openapi_docs.py 补充中文说明")
        self.assertEqual(set(operations), set(API_DOCS), "openapi_docs.py 与实际路由不一致")
        for key, operation in operations.items():
            with self.subTest(operation=key):
                self.assertTrue(CJK.search(operation.get("summary", "")), key)
                self.assertTrue(CJK.search(operation.get("description", "")), key)
                self.assertEqual(len(operation.get("tags", [])), 1)
                self.assertIn(operation["tags"][0], tag_names)
                for parameter in operation.get("parameters", []):
                    self.assertTrue(CJK.search(parameter.get("description", "")), (key, parameter["name"]))
        property_count = 0
        for schema_name, component in schema["components"]["schemas"].items():
            for prop_name, prop_schema in component.get("properties", {}).items():
                property_count += 1
                with self.subTest(schema=schema_name, property=prop_name):
                    self.assertTrue(CJK.search(prop_schema.get("description", "")), (schema_name, prop_name))
        self.assertEqual(property_count, 340, "请求 / 响应模型字段新增后请补充中文说明")
        request_body_count = 0
        for key, operation in operations.items():
            request_body = operation.get("requestBody")
            if not request_body:
                continue
            request_body_count += 1
            with self.subTest(request_body=key):
                self.assertIn("请求体字段说明", request_body.get("description", ""))
                for media in request_body["content"].values():
                    ref = media.get("schema", {}).get("$ref", "")
                    target = schema["components"]["schemas"][ref.rsplit("/", 1)[-1]] if ref else media["schema"]
                    for prop_name in target.get("properties", {}):
                        self.assertIn(f"`{prop_name}`", request_body["description"])
        self.assertEqual(request_body_count, 24, "有请求体的接口应生成 Request body 字段说明")
        # Spot-check the docs users see on /docs
        self.assertEqual(operations[("GET", "/api/meta")]["summary"], "获取服务元信息")
        self.assertEqual(operations[("POST", "/api/workspace/{workspace_id}/knowledge/{knowledge_id}/generate-questions")]["summary"], "AI 生成关联问题")
        self.assertIn("智能体", operations[("GET", "/api/apps/{app_id}")]["parameters"][0]["description"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
