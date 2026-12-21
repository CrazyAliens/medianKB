"""Workflow knowledge base: conversion, canvas definition persistence."""

from __future__ import annotations

import copy
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from mediankb import create_app
from mediankb.config import Settings

WS = "/api/workspace/default"


def make_app():
    return create_app(Settings(db_path=Path(":memory:"), embedder_kind="hash", hash_dim=128))


class KbWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(make_app())
        self.client.__enter__()
        self.kb = self.client.post(f"{WS}/knowledge", json={"name": "员工手册"}).json()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def wf_url(self, kb_id=None):
        return f"{WS}/knowledge/{kb_id or self.kb['id']}/workflow"

    def test_get_before_convert(self):
        r = self.client.get(self.wf_url())
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertFalse(data["converted"])
        self.assertIsNone(data["definition"])

    def test_convert_creates_template(self):
        r = self.client.post(f"{WS}/knowledge/{self.kb['id']}/convert-workflow")
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertTrue(data["converted"])
        nodes = data["definition"]["nodes"]
        edges = data["definition"]["edges"]
        self.assertEqual([n["type"] for n in nodes], ["start", "extract", "segment", "kb_write"])
        self.assertEqual(len(edges), 3)
        self.assertEqual(
            [(e["source"], e["target"]) for e in edges],
            [("start", "extract-1"), ("extract-1", "segment-1"), ("segment-1", "kb-write-1")],
        )
        detail = self.client.get(f"{WS}/knowledge/{self.kb['id']}").json()
        self.assertEqual(detail["type"], "workflow")
        listed = self.client.get(f"{WS}/knowledge").json()["items"][0]
        self.assertEqual(listed["type"], "workflow")
        fetched = self.client.get(self.wf_url()).json()
        self.assertTrue(fetched["converted"])
        self.assertEqual(fetched["definition"]["nodes"], nodes)

    def test_convert_is_idempotent(self):
        first = self.client.post(f"{WS}/knowledge/{self.kb['id']}/convert-workflow").json()
        moved = copy.deepcopy(first["definition"])
        moved["nodes"][0]["position"]["x"] = 500.0
        saved = self.client.put(self.wf_url(), json=moved)
        self.assertEqual(saved.status_code, 200, saved.text)
        second = self.client.post(f"{WS}/knowledge/{self.kb['id']}/convert-workflow")
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.json()["definition"]["nodes"][0]["position"]["x"], 500.0)
        self.assertEqual(len(second.json()["definition"]["nodes"]), len(first["definition"]["nodes"]))

    def test_put_before_convert_conflict(self):
        r = self.client.put(self.wf_url(), json={"nodes": [{"id": "start", "type": "start", "position": {"x": 0, "y": 0}}]})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["error"]["code"], "kb_not_converted")

    def test_put_and_get_roundtrip(self):
        self.client.post(f"{WS}/knowledge/{self.kb['id']}/convert-workflow")
        definition = {
            "nodes": [
                {"id": "start", "type": "start", "position": {"x": 40, "y": 80}, "data": {}},
                {"id": "llm-1", "type": "llm", "position": {"x": 340, "y": 60}, "data": {"model": "cfg-1", "prompt": "总结文档"}},
            ],
            "edges": [{"id": "e1", "source": "start", "target": "llm-1"}],
            "viewport": {"x": 12.5, "y": -8, "zoom": 1.25},
        }
        r = self.client.put(self.wf_url(), json=definition)
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertEqual(data["definition"]["viewport"], {"x": 12.5, "y": -8.0, "zoom": 1.25})
        fetched = self.client.get(self.wf_url()).json()
        self.assertEqual(fetched["definition"]["nodes"][1]["data"]["prompt"], "总结文档")

    def test_put_validation(self):
        self.client.post(f"{WS}/knowledge/{self.kb['id']}/convert-workflow")
        good_start = {"id": "start", "type": "start", "position": {"x": 0, "y": 0}}
        cases = [
            ({"nodes": [{"id": "a", "type": "extract", "position": {"x": 1, "y": 1}}], "edges": [{"source": "a", "target": "a"}]}, "invalid_workflow_definition"),
            ({"nodes": [good_start, {**good_start, "id": "start", "position": {"x": 5, "y": 5}}]}, "invalid_workflow_definition"),
            ({"nodes": [{"id": "a", "type": "extract", "position": {"x": 0, "y": 0}}]}, "invalid_workflow_definition"),
            ({"nodes": [good_start, {"id": "a", "type": "extract", "position": {"x": 1, "y": 1}}], "edges": [{"source": "start", "target": "ghost"}]}, "invalid_workflow_definition"),
            ({"nodes": [good_start, {"id": "a", "type": "extract", "position": {"x": 1, "y": 1}}], "edges": [{"source": "a", "target": "a"}]}, "invalid_workflow_definition"),
            ({"nodes": [good_start, {"id": "a", "type": "extract", "position": {"x": 1, "y": 1}}], "edges": [{"source": "a", "target": "start", "id": "e1"}, {"source": "a", "target": "start", "id": "e1"}]}, "invalid_workflow_definition"),
        ]
        pydantic_cases = [
            {"nodes": "nope"},
            {"nodes": [good_start], "edges": "nope"},
            {"edges": []},
        ]
        for body in pydantic_cases:
            with self.subTest(body=json.dumps(body)[:80]):
                r = self.client.put(self.wf_url(), json=body)
                self.assertEqual(r.status_code, 422, r.text)
        for body, code in cases:
            with self.subTest(body=json.dumps(body)[:80]):
                r = self.client.put(self.wf_url(), json=body)
                self.assertEqual(r.status_code, 422, r.text)
                self.assertEqual(r.json()["error"]["code"], code)

    def test_unknown_kb_404(self):
        cases = (
            ("get", f"{WS}/knowledge/nope/workflow", None),
            ("put", f"{WS}/knowledge/nope/workflow", {"nodes": []}),
            ("post", f"{WS}/knowledge/nope/convert-workflow", None),
        )
        for method_name, url, body in cases:
            with self.subTest(method=method_name):
                if method_name == "put":
                    r = self.client.put(url, json=body)
                elif method_name == "post":
                    r = self.client.post(url)
                else:
                    r = self.client.get(url)
                self.assertEqual(r.status_code, 404, r.text)


import json  # noqa: E402  (used in subtest labels)

if __name__ == "__main__":
    unittest.main(verbosity=2)
