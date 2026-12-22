"""Resource-level ACL tests: grants → visibility, view/manage levels, wildcard."""

from __future__ import annotations

import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from mediankb import create_app
from mediankb.config import Settings

WS = "/api/workspace/default"


def make_app():
    return create_app(
        Settings(
            db_path=Path(":memory:"),
            embedder_kind="hash",
            hash_dim=128,
            auth_enabled=True,
            admin_password="first-pass",
        )
    )


class ResourceAclTests(unittest.TestCase):
    def setUp(self):
        self.app = make_app()
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.admin = self.login("admin", "first-pass")
        # Start from no grants: remove the seeded wildcard grants of 普通成员.
        for g in self.client.get("/api/resource-grants", headers=self.auth(self.admin)).json()["items"]:
            self.client.delete(f"/api/resource-grants/{g['id']}", headers=self.auth(self.admin))

    def login(self, username, password):
        r = self.client.post("/api/auth/login", json={"username": username, "password": password})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["token"]

    def auth(self, token):
        return {"Authorization": f"Bearer {token}"}

    def role(self, name, perms):
        r = self.client.post("/api/roles", json={"name": name, "permissions": perms}, headers=self.auth(self.admin))
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def user(self, username, role_id):
        r = self.client.post(
            "/api/users", json={"username": username, "password": "Secret123", "role_id": role_id},
            headers=self.auth(self.admin),
        )
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def grant(self, **payload):
        payload.setdefault("subject_type", "role")
        r = self.client.post("/api/resource-grants", json=payload, headers=self.auth(self.admin))
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def make_agent(self, name="智能体一"):
        r = self.client.post("/api/apps", json={"name": name, "app_type": "simple"}, headers=self.auth(self.admin))
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    # ------------------------------------------------------------------- agents
    def test_agent_grants_view_manage_and_wildcard(self):
        role = self.role("客服", ["agents"])
        self.user("bob", role["id"])
        bob = self.login("bob", "Secret123")
        app1 = self.make_agent()
        app2 = self.make_agent("智能体二")

        # Without a grant a non-admin sees no agents and cannot read or edit one.
        self.assertEqual(self.client.get("/api/apps", headers=self.auth(bob)).json()["total"], 0)
        self.assertEqual(self.client.get(f"/api/apps/{app1['id']}", headers=self.auth(bob)).status_code, 403)
        denied = self.client.patch(f"/api/apps/{app1['id']}", json={"name": "改名"}, headers=self.auth(bob))
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json()["error"]["code"], "resource_forbidden")

        # view → visible + readable, still no editing.
        g = self.grant(subject_type="role", subject_id=role["id"], resource_type="agent", resource_id=app1["id"], level="view")
        self.assertEqual(g["subject_name"], "客服")
        self.assertEqual(g["resource_name"], "智能体一")
        listed = self.client.get("/api/apps", headers=self.auth(bob)).json()
        self.assertEqual([a["id"] for a in listed["items"]], [app1["id"]])
        self.assertEqual(self.client.get(f"/api/apps/{app1['id']}", headers=self.auth(bob)).status_code, 200)
        self.assertEqual(
            self.client.patch(f"/api/apps/{app1['id']}", json={"name": "改名"}, headers=self.auth(bob)).status_code, 403
        )

        # manage → editing now allowed.
        up = self.client.patch(f"/api/resource-grants/{g['id']}", json={"level": "manage"}, headers=self.auth(self.admin))
        self.assertEqual(up.status_code, 200, up.text)
        self.assertEqual(up.json()["level"], "manage")
        ok = self.client.patch(f"/api/apps/{app1['id']}", json={"name": "改名"}, headers=self.auth(bob))
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(ok.json()["name"], "改名")

        # A wildcard grant (view) exposes every agent of that type.
        self.grant(subject_type="user", subject_id=self.user("carol", role["id"])["id"], resource_type="agent", resource_id="*", level="view")
        carol = self.login("carol", "Secret123")
        self.assertEqual(self.client.get("/api/apps", headers=self.auth(carol)).json()["total"], 2)
        self.assertEqual(self.client.get(f"/api/apps/{app2['id']}", headers=self.auth(carol)).status_code, 200)

    # --------------------------------------------------------------- knowledge
    def test_knowledge_scope_and_creator_auto_grant(self):
        role = self.role("知识库成员", ["knowledge"])
        self.user("bob", role["id"])
        bob = self.login("bob", "Secret123")

        admin_kb = self.client.post(f"{WS}/knowledge", json={"name": "管理员库"}, headers=self.auth(self.admin)).json()
        self.assertEqual(self.client.get(f"{WS}/knowledge", headers=self.auth(bob)).json()["total"], 0)
        self.assertEqual(self.client.get(f"{WS}/knowledge/{admin_kb['id']}", headers=self.auth(bob)).status_code, 403)

        # A restricted user can create a KB; they automatically get manage on it.
        mine = self.client.post(f"{WS}/knowledge", json={"name": "我的库"}, headers=self.auth(bob))
        self.assertEqual(mine.status_code, 201, mine.text)
        my_kb = mine.json()
        listed = self.client.get(f"{WS}/knowledge", headers=self.auth(bob)).json()
        self.assertEqual([k["id"] for k in listed["items"]], [my_kb["id"]])
        self.assertEqual(self.client.get(f"{WS}/knowledge/{my_kb['id']}", headers=self.auth(bob)).status_code, 200)
        ren = self.client.put(f"{WS}/knowledge/{my_kb['id']}", json={"name": "我的库2"}, headers=self.auth(bob))
        self.assertEqual(ren.status_code, 200, ren.text)

        # Grant view on the admin KB → visible, but write operations stay forbidden.
        g = self.grant(subject_type="role", subject_id=role["id"], resource_type="knowledge", resource_id=admin_kb["id"], level="view")
        self.assertEqual(self.client.get(f"{WS}/knowledge", headers=self.auth(bob)).json()["total"], 2)
        self.assertEqual(self.client.get(f"{WS}/knowledge/{admin_kb['id']}", headers=self.auth(bob)).status_code, 200)
        write = self.client.post(
            f"{WS}/knowledge/{admin_kb['id']}/document",
            json={"name": "文档", "content": "# 标题\n\n正文内容"}, headers=self.auth(bob),
        )
        self.assertEqual(write.status_code, 403)
        self.assertEqual(write.json()["error"]["code"], "resource_forbidden")
        self.assertEqual(self.client.delete(f"{WS}/knowledge/{admin_kb['id']}", headers=self.auth(bob)).status_code, 403)
        self.assertEqual(self.client.post(f"{WS}/knowledge/{admin_kb['id']}/hit_test", json={"query": "标题"}, headers=self.auth(bob)).status_code, 200)

        # manage → can edit the KB.
        self.client.patch(f"/api/resource-grants/{g['id']}", json={"level": "manage"}, headers=self.auth(self.admin))
        upd = self.client.put(f"{WS}/knowledge/{admin_kb['id']}", json={"name": "管理员库2"}, headers=self.auth(bob))
        self.assertEqual(upd.status_code, 200, upd.text)

    # --------------------------------------------------------------- grants API
    def test_grant_crud_validation_options_and_cleanup(self):
        role = self.role("测试角色", ["agents"])
        app = self.make_agent()
        user = self.user("dave", role["id"])

        # Validation
        self.assertEqual(
            self.client.post("/api/resource-grants", json={"subject_type": "role", "subject_id": "nope", "resource_type": "agent", "resource_id": app["id"]}, headers=self.auth(self.admin)).status_code,
            404,
        )
        self.assertEqual(
            self.client.post("/api/resource-grants", json={"subject_type": "role", "subject_id": role["id"], "resource_type": "agent", "resource_id": "nope"}, headers=self.auth(self.admin)).status_code,
            404,
        )
        self.assertEqual(
            self.client.post("/api/resource-grants", json={"subject_type": "role", "subject_id": role["id"], "resource_type": "nope", "resource_id": app["id"]}, headers=self.auth(self.admin)).status_code,
            422,
        )

        # Upsert: the same triple updates the level instead of duplicating.
        g = self.grant(subject_type="role", subject_id=role["id"], resource_type="agent", resource_id=app["id"], level="view")
        again = self.grant(subject_type="role", subject_id=role["id"], resource_type="agent", resource_id=app["id"], level="manage")
        self.assertEqual(again["id"], g["id"])
        self.assertEqual(again["level"], "manage")
        grants = self.client.get("/api/resource-grants", headers=self.auth(self.admin)).json()
        self.assertEqual(grants["total"], 1)

        # Options endpoint returns every agent (for pickers), even for full admins.
        opts = self.client.get("/api/resource-grants/options?resource_type=agent", headers=self.auth(self.admin)).json()
        self.assertEqual([o["id"] for o in opts["items"]], [app["id"]])
        self.assertEqual(self.client.get("/api/resource-grants/options?resource_type=knowledge", headers=self.auth(self.admin)).json()["total"], 0)
        self.assertEqual(self.client.get("/api/resource-grants/options?resource_type=other", headers=self.auth(self.admin)).status_code, 422)

        # A non-admin without the roles permission cannot manage grants.
        bob_token = self.login("dave", "Secret123")
        self.assertEqual(self.client.get("/api/resource-grants", headers=self.auth(bob_token)).status_code, 403)

        # Deleting the resource cleans up grants pointing at it.
        self.assertEqual(self.client.delete(f"/api/apps/{app['id']}", headers=self.auth(self.admin)).status_code, 204)
        self.assertEqual(self.client.get("/api/resource-grants", headers=self.auth(self.admin)).json()["total"], 0)

        # Deleting a user removes their grants.
        app2 = self.make_agent("智能体三")
        self.grant(subject_type="user", subject_id=user["id"], resource_type="agent", resource_id=app2["id"], level="view")
        self.assertEqual(self.client.get("/api/resource-grants", headers=self.auth(self.admin)).json()["total"], 1)
        self.assertEqual(self.client.delete(f"/api/users/{user['id']}", headers=self.auth(self.admin)).status_code, 204)
        self.assertEqual(self.client.get("/api/resource-grants", headers=self.auth(self.admin)).json()["total"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
