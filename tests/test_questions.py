"""AI question generation + manual related-question editing (v0.17.0)."""

from __future__ import annotations

import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from mediankb import create_app
from mediankb.config import Settings

WS = "/api/workspace/default"
PROMPT = "内容：{data}\n\n请生成 2 个问题，并放在 <question></question> 标签中。"


class FakeQLLM:
    model = "fake-qllm"

    def __init__(self):
        self.calls = []
        self.fail_part = ""

    def chat(self, messages):
        prompt = messages[-1]["content"]
        self.calls.append(prompt)
        if self.fail_part and self.fail_part in prompt:
            return "抱歉，这次没有按标签格式输出"
        tag = "病假" if "病假" in prompt else "年假"
        return f"<question>{tag}问题一</question>\n<question>{tag}问题二</question>\n<question>{tag}问题一</question>"


def make_app():
    return create_app(Settings(db_path=Path(":memory:"), embedder_kind="hash", hash_dim=128))


class QuestionGenerationTests(unittest.TestCase):
    def setUp(self):
        self.app = make_app()
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.kb = self.client.post(f"{WS}/knowledge", json={"name": "制度库"}).json()
        self.kb_id = self.kb["id"]
        created = self.client.post(
            f"{WS}/knowledge/{self.kb_id}/document",
            json={
                "name": "手册",
                "content": "# 制度\n\n年假 10 天，需提前 3 天申请。\n\n## 病假\n\n病假需要医院诊断证明。",
            },
        )
        self.assertEqual(created.status_code, 201, created.text)
        self.doc = created.json()["document"]
        self.paragraphs = self.client.get(
            f"{WS}/knowledge/{self.kb_id}/document/{self.doc['id']}/paragraph"
        ).json()["items"]
        self.fake = FakeQLLM()
        self.app.state.llm = self.fake
        self.gen_url = f"{WS}/knowledge/{self.kb_id}/generate-questions"

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def test_generate_saves_questions_and_dedupes(self):
        r = self.client.post(self.gen_url, json={"prompt": PROMPT, "document_ids": [self.doc["id"]]})
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertEqual(data["documents"], 1)
        self.assertEqual(data["total"], len(self.paragraphs))
        self.assertEqual(data["succeeded"], len(self.paragraphs))
        self.assertEqual(data["failed"], 0)
        self.assertEqual(data["questions"], 2 * len(self.paragraphs))
        self.assertEqual(len(self.fake.calls), len(self.paragraphs))
        self.assertTrue(all("{data}" not in c for c in self.fake.calls))

        items = self.client.get(
            f"{WS}/knowledge/{self.kb_id}/document/{self.doc['id']}/paragraph"
        ).json()["items"]
        for p in items:
            self.assertEqual(len(p["questions"]), 2)
            self.assertTrue(all(q.endswith(("问题一", "问题二")) for q in p["questions"]))
        # single-paragraph fetch returns questions too
        one = self.client.get(
            f"{WS}/knowledge/{self.kb_id}/document/{self.doc['id']}/paragraph/{items[0]['id']}"
        ).json()
        self.assertEqual(one["questions"], items[0]["questions"])

    def test_only_unprocessed_and_manual_questions_edit(self):
        self.client.post(self.gen_url, json={"prompt": PROMPT})
        first = self.paragraphs[0]
        r = self.client.patch(
            f"{WS}/knowledge/{self.kb_id}/document/{self.doc['id']}/paragraph/{first['id']}",
            json={"questions": [" 手工问题A ", "手工问题A", "手工问题B"]},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["questions"], ["手工问题A", "手工问题B"])
        # only questions changed -> vectors stay valid
        self.assertTrue(
            self.client.get(f"{WS}/knowledge/{self.kb_id}/document/{self.doc['id']}").json()["vectorized"]
        )
        r = self.client.patch(
            f"{WS}/knowledge/{self.kb_id}/document/{self.doc['id']}/paragraph/{first['id']}",
            json={"questions": []},
        )
        self.assertEqual(r.json()["questions"], [])
        calls_before = len(self.fake.calls)
        r = self.client.post(self.gen_url, json={"prompt": PROMPT, "only_unprocessed": True})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["total"], 1)
        self.assertEqual(r.json()["succeeded"], 1)
        self.assertEqual(len(self.fake.calls), calls_before + 1)
        refreshed = self.client.get(
            f"{WS}/knowledge/{self.kb_id}/document/{self.doc['id']}/paragraph"
        ).json()["items"]
        self.assertEqual(len(refreshed[0]["questions"]), 2)
        # the other paragraph was not regenerated (same old questions/calls)
        self.assertEqual(len(refreshed[1]["questions"]), 2)
        again = self.client.post(self.gen_url, json={"prompt": PROMPT, "only_unprocessed": True})
        self.assertEqual(again.json()["total"], 0)

    def test_partial_failure_keeps_old_questions(self):
        self.client.post(self.gen_url, json={"prompt": PROMPT})
        before = {
            p["id"]: p["questions"]
            for p in self.client.get(f"{WS}/knowledge/{self.kb_id}/document/{self.doc['id']}/paragraph").json()["items"]
        }
        self.fake.fail_part = "年假"  # all prompts for the 年假 paragraph fail to include tags
        r = self.client.post(self.gen_url, json={"prompt": PROMPT})
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertGreaterEqual(data["failed"], 1)
        self.assertGreaterEqual(data["succeeded"], 1)
        self.assertTrue(data["failures"])
        self.assertTrue(all(f["message"] for f in data["failures"]))
        after = {
            p["id"]: p["questions"]
            for p in self.client.get(f"{WS}/knowledge/{self.kb_id}/document/{self.doc['id']}/paragraph").json()["items"]
        }
        for pid, old in before.items():
            if any(f["paragraph_id"] == pid for f in data["failures"]):
                self.assertEqual(after[pid], old)  # failed paragraph keeps old questions

    def test_validation_and_unknown_document(self):
        bad = self.client.post(self.gen_url, json={"prompt": "没有占位符"})
        self.assertEqual(bad.status_code, 422, bad.text)
        self.assertEqual(self.client.post(self.gen_url, json={"prompt": ""}).status_code, 422)
        r = self.client.post(self.gen_url, json={"prompt": PROMPT, "document_ids": ["nope"]})
        self.assertEqual(r.status_code, 404, r.text)
        self.assertEqual(r.json()["error"]["code"], "document_not_found")
        self.app.state.llm = None
        r = self.client.post(self.gen_url, json={"prompt": PROMPT})
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["error"]["code"], "llm_not_configured")


if __name__ == "__main__":
    unittest.main(verbosity=2)
