"""Simple-agent (简易智能体) tests: settings, folders, publish state, chat runtime."""

from __future__ import annotations

import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from mediankb import create_app
from mediankb.config import Settings

WS = "/api/workspace/default"


class FakeLLM:
    def __init__(self, answer="这是测试回答"):
        self.model = "fake-llm"
        self.answer = answer
        self.calls = []

    def chat(self, messages):
        self.calls.append(messages)
        return self.answer


def make_app():
    return create_app(Settings(db_path=Path(":memory:"), embedder_kind="hash", hash_dim=128))


class AgentApiTests(unittest.TestCase):
    def setUp(self):
        self.app = make_app()
        self.client = TestClient(self.app)
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def create(self, **extra):
        payload = {
            "name": "客服小助手",
            "description": "回答常见问题",
            "icon": "🤖",
            "app_type": "simple",
            "knowledge_id": None,
            "mode": "blend",
            "top_k": 5,
        }
        payload.update(extra)
        return self.client.post("/api/apps", json=payload)

    def test_create_simple_agent_defaults_and_settings_update(self):
        r = self.create()
        self.assertEqual(r.status_code, 201, r.text)
        data = r.json()
        self.assertEqual(data["app_type"], "simple")
        self.assertFalse(data["published"])
        self.assertIsNone(data["publish_time"])
        self.assertIsNone(data["folder_id"])
        s = data["settings"]
        self.assertEqual(s["user_prompt"], "{question}")
        self.assertEqual(s["history_count"], 0)
        self.assertEqual(s["knowledge_ids"], [])
        self.assertTrue(s["user_prompt_kb"].startswith("已知信息：{data}"))

        r = self.client.patch(
            f"/api/apps/{data['id']}",
            json={"settings": {"system_prompt": "你是客服", "history_count": 3, "opening_remarks": "您好\n- 问题一"}},
        )
        self.assertEqual(r.status_code, 200, r.text)
        updated = r.json()
        self.assertEqual(updated["settings"]["system_prompt"], "你是客服")
        self.assertEqual(updated["settings"]["history_count"], 3)
        self.assertEqual(updated["settings"]["opening_remarks"], "您好\n- 问题一")
        # Partial settings patches keep the other defaults / previously saved fields.
        self.assertEqual(updated["settings"]["user_prompt"], "{question}")

    def test_agent_settings_validation(self):
        aid = self.create().json()["id"]
        for body in (
            {"settings": {"history_count": 99}},
            {"settings": {"history_count": -1}},
            {"settings": {"history_count": "abc"}},
            {"settings": {"model_config_id": "nope"}},
            {"settings": {"tool_ids": ["nope"]}},
            {"settings": {"mcp_ids": ["nope"]}},
            {"settings": {"skill_ids": ["nope"]}},
            {"settings": {"agent_ids": [aid]}},
            {"settings": {"system_prompt": "x" * 8001}},
            {"settings": {"knowledge_ids": "not-a-list"}},
            {"settings": "bad"},
        ):
            with self.subTest(body=str(body)[:60]):
                r = self.client.patch(f"/api/apps/{aid}", json=body)
                self.assertIn(r.status_code, (404, 422), r.text)
                self.assertIn("error", r.json())
        # nothing from the rejected payloads was persisted
        self.assertEqual(self.client.get(f"/api/apps/{aid}").json()["settings"]["system_prompt"], "")

    def test_agent_folders_publish_and_delete(self):
        r = self.client.post("/api/app-folders", json={"name": "客服"})
        self.assertEqual(r.status_code, 201, r.text)
        fid = r.json()["id"]
        self.assertEqual(r.json()["agent_count"], 0)
        self.assertEqual(self.client.post("/api/app-folders", json={"name": "客服"}).status_code, 409)
        self.assertEqual(self.client.post("/api/app-folders", json={"name": "  "}).status_code, 422)

        created = self.create(folder_id=fid)
        self.assertEqual(created.status_code, 201, created.text)
        aid = created.json()["id"]
        self.assertEqual(created.json()["folder_name"], "客服")
        folders = self.client.get("/api/app-folders").json()
        self.assertEqual(folders["total"], 1)
        self.assertEqual(folders["items"][0]["agent_count"], 1)

        r = self.client.patch(f"/api/apps/{aid}", json={"published": True})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["published"])
        self.assertIsNotNone(r.json()["publish_time"])
        first_time = r.json()["publish_time"]
        # Saving settings / name again does not reset the publish time.
        r = self.client.patch(f"/api/apps/{aid}", json={"name": "新名字", "settings": {"history_count": 2}})
        self.assertEqual(r.json()["publish_time"], first_time)
        r = self.client.patch(f"/api/apps/{aid}", json={"published": False})
        self.assertFalse(r.json()["published"])
        self.assertIsNone(r.json()["publish_time"])

        self.assertEqual(self.client.delete(f"/api/app-folders/{fid}").status_code, 204)
        after = self.client.get(f"/api/apps/{aid}").json()
        self.assertIsNone(after["folder_id"])
        self.assertIsNone(after["folder_name"])
        self.assertEqual(self.client.get("/api/app-folders").json()["total"], 0)
        self.assertEqual(self.client.post("/api/apps", json={"name": "x", "folder_id": "nope"}).status_code, 404)

    def test_agent_chat_without_kb_uses_prompts_and_history(self):
        fake = FakeLLM("好的")
        self.app.state.llm = fake
        aid = self.create(
            settings={
                "system_prompt": "你是客服助手",
                "user_prompt": "请回答：{question}",
                "history_count": 1,
            }
        ).json()["id"]
        r = self.client.post(f"/api/apps/{aid}/chat", json={"query": "你好"})
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertEqual(data["answer_status"], "answered")
        self.assertEqual(data["answer"], "好的")
        self.assertEqual(data["llm_model"], "fake-llm")
        self.assertEqual(data["citations"], [])
        self.assertEqual(fake.calls[0], [
            {"role": "system", "content": "你是客服助手"},
            {"role": "user", "content": "请回答：你好"},
        ])

        second = self.client.post(f"/api/apps/{aid}/chat", json={"query": "第二问"})
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(len(fake.calls[1]), 4)
        self.assertEqual(fake.calls[1][1], {"role": "user", "content": "你好"})
        self.assertEqual(fake.calls[1][2], {"role": "assistant", "content": "好的"})
        self.assertEqual(fake.calls[1][3], {"role": "user", "content": "请回答：第二问"})

        logs = self.client.get(f"/api/apps/{aid}/chat/records").json()
        self.assertEqual(logs["total"], 2)
        self.assertEqual(logs["items"][0]["question"], "第二问")
        self.assertEqual(logs["items"][0]["app_id"], aid)
        other = self.create(name="另一个").json()["id"]
        self.assertEqual(self.client.get(f"/api/apps/{other}/chat/records").json()["total"], 0)
        # the same records are still visible in the global record list
        self.assertEqual(self.client.get(f"{WS}/chat/record").json()["total"], 2)

    def test_agent_chat_with_kb_grounds_answer_and_reports_no_evidence(self):
        kb = self.client.post(f"{WS}/knowledge", json={"name": "制度库"}).json()
        self.client.post(
            f"{WS}/knowledge/{kb['id']}/document",
            json={"name": "员工手册", "content": "# 年假\n\n年假 10 天，需提前 3 天申请。"},
        )
        fake = FakeLLM("年假 10 天 [1]")
        self.app.state.llm = fake
        created = self.create(knowledge_id=kb["id"])
        self.assertEqual(created.status_code, 201, created.text)
        aid = created.json()["id"]
        self.assertEqual(created.json()["settings"]["knowledge_ids"], [kb["id"]])

        r = self.client.post(f"/api/apps/{aid}/chat", json={"query": "年假提前几天申请", "include_context": True})
        self.assertEqual(r.status_code, 200, r.text)
        data = r.json()
        self.assertEqual(data["answer_status"], "answered")
        self.assertTrue(data["citations"])
        self.assertIn("[1]", data["prompt"])
        self.assertIn("年假", data["prompt"])
        self.assertNotIn("{data}", data["prompt"])
        self.assertNotIn("{question}", data["prompt"])

        # No evidence in keyword mode -> honest no_evidence and the LLM is not called.
        self.client.patch(f"/api/apps/{aid}", json={"mode": "keywords"})
        none = self.client.post(f"/api/apps/{aid}/chat", json={"query": "量子计算机构造"}).json()
        self.assertEqual(none["answer_status"], "no_evidence")
        self.assertEqual(none["citations"], [])
        self.assertEqual(len(fake.calls), 1)

        # Unbinding via knowledge_id also clears settings.knowledge_ids.
        unbound = self.client.patch(f"/api/apps/{aid}", json={"knowledge_id": None}).json()
        self.assertIsNone(unbound["knowledge_id"])
        self.assertEqual(unbound["settings"]["knowledge_ids"], [])

    def test_agent_chat_no_llm_reports_status(self):
        aid = self.create().json()["id"]
        r = self.client.post(f"/api/apps/{aid}/chat", json={"query": "你好"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["answer_status"], "no_llm")
        self.assertIsNone(r.json()["answer"])

    def test_agent_chat_unknown_app_and_validation(self):
        self.assertEqual(self.client.post("/api/apps/nope/chat", json={"query": "hi"}).status_code, 404)
        aid = self.create().json()["id"]
        self.assertEqual(self.client.post(f"/api/apps/{aid}/chat", json={"query": "  "}).status_code, 422)
        self.assertEqual(self.client.get("/api/apps/nope/chat/records").status_code, 404)


if __name__ == "__main__":
    unittest.main(verbosity=2)
