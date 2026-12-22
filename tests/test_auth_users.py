"""Console user system tests: login sessions, users, roles and permission enforcement."""

from __future__ import annotations

import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from mediankb import create_app
from mediankb.config import Settings
from mediankb.services.auth import PERMISSION_KEYS


def make_app(**overrides):
    return create_app(
        Settings(
            db_path=Path(":memory:"),
            embedder_kind="hash",
            hash_dim=128,
            auth_enabled=True,
            admin_password="first-pass",
            **overrides,
        )
    )


class UserAuthTests(unittest.TestCase):
    def setUp(self):
        self.app = make_app()
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def login(self, username, password):
        r = self.client.post("/api/auth/login", json={"username": username, "password": password})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def auth(self, token):
        return {"Authorization": f"Bearer {token}"}

    def make_role(self, token, name, permissions):
        r = self.client.post(
            "/api/roles", json={"name": name, "description": "测试角色", "permissions": permissions},
            headers=self.auth(token),
        )
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def make_user(self, token, username, password="Secret123", **extra):
        payload = {"username": username, "name": username.title(), "password": password, **extra}
        r = self.client.post("/api/users", json=payload, headers=self.auth(token))
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    # ------------------------------------------------------------------ auth
    def test_status_login_me_logout(self):
        status = self.client.get("/api/auth/status")
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.json(), {"auth_enabled": True})

        self.assertEqual(self.client.get("/api/apps").status_code, 401)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)

        wrong = self.client.post("/api/auth/login", json={"username": "admin", "password": "nope"})
        self.assertEqual(wrong.status_code, 401)
        self.assertEqual(wrong.json()["error"]["code"], "invalid_credentials")

        data = self.login("admin", "first-pass")
        self.assertTrue(data["token"])
        self.assertEqual(data["user"]["username"], "admin")
        self.assertEqual(data["user"]["role_name"], "系统管理员")
        self.assertEqual(data["permissions"], PERMISSION_KEYS)
        token = data["token"]

        me = self.client.get("/api/auth/me", headers=self.auth(token))
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["user"]["id"], data["user"]["id"])
        self.assertEqual(me.json()["permissions"], PERMISSION_KEYS)
        self.assertEqual(self.client.get("/api/apps", headers=self.auth(token)).status_code, 200)

        out = self.client.post("/api/auth/logout", headers=self.auth(token))
        self.assertEqual(out.status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me", headers=self.auth(token)).status_code, 401)
        self.assertEqual(self.client.get("/api/apps", headers=self.auth(token)).status_code, 401)

    # ------------------------------------------------------------- roles/users
    def test_role_and_user_crud_and_permissions(self):
        admin = self.login("admin", "first-pass")["token"]
        expected = ["knowledge.view", "knowledge.document_upload", "knowledge.vectorize", "records.view"]
        role = self.make_role(admin, "知识库编辑", expected)
        self.assertEqual(role["permissions"], expected)
        self.assertFalse(role["builtin"])

        user = self.make_user(admin, "alice", role_id=role["id"], email="alice@example.com")
        self.assertEqual(user["role_name"], "知识库编辑")
        self.assertEqual(user["email"], "alice@example.com")
        self.assertEqual(user["source"], "system")

        listed = self.client.get("/api/users?q=alice", headers=self.auth(admin)).json()
        self.assertEqual(listed["total"], 1)
        self.assertEqual(listed["items"][0]["username"], "alice")
        self.assertEqual(self.client.get("/api/users", headers=self.auth(admin)).json()["total"], 2)

        login = self.login("alice", "Secret123")
        alice = login["token"]
        self.assertEqual(login["permissions"], expected)
        self.assertEqual(self.client.get("/api/auth/me", headers=self.auth(alice)).json()["permissions"], login["permissions"])
        self.assertEqual(self.client.get("/api/apps", headers=self.auth(alice)).status_code, 403)
        self.assertEqual(self.client.get("/api/workspace/default/knowledge", headers=self.auth(alice)).status_code, 200)
        self.assertEqual(self.client.get("/api/users", headers=self.auth(alice)).status_code, 403)
        # Any signed-in user may read the role list (needed for pickers), but only
        # roles-permission holders may create or edit roles.
        self.assertEqual(self.client.get("/api/roles", headers=self.auth(alice)).status_code, 200)
        self.assertEqual(
            self.client.post("/api/roles", json={"name": "x", "permissions": []}, headers=self.auth(alice)).status_code,
            403,
        )

        # Changing the role's permissions takes effect on the existing session.
        updated = self.client.patch(
            f"/api/roles/{role['id']}",
            json={"permissions": expected + ["agents.view"]},
            headers=self.auth(admin),
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(self.client.get("/api/apps", headers=self.auth(alice)).status_code, 200)
        # view-only 智能体权限可以看到列表，但不能创建
        self.assertEqual(
            self.client.post("/api/apps", json={"name": "x", "app_type": "simple"}, headers=self.auth(alice)).status_code,
            403,
        )

        # Disabling a user invalidates their sessions and prevents login.
        off = self.client.patch(f"/api/users/{user['id']}", json={"enabled": False}, headers=self.auth(admin))
        self.assertEqual(off.status_code, 200, off.text)
        self.assertFalse(off.json()["enabled"])
        self.assertEqual(self.client.get("/api/auth/me", headers=self.auth(alice)).status_code, 401)
        self.assertEqual(self.client.post("/api/auth/login", json={"username": "alice", "password": "Secret123"}).status_code, 401)

        # A role in use cannot be deleted; built-in roles cannot be changed or deleted.
        self.assertEqual(self.client.delete(f"/api/roles/{role['id']}", headers=self.auth(admin)).status_code, 409)
        self.assertEqual(self.client.delete(f"/api/users/{user['id']}", headers=self.auth(admin)).status_code, 204)
        self.assertEqual(self.client.delete(f"/api/roles/{role['id']}", headers=self.auth(admin)).status_code, 204)

        roles = self.client.get("/api/roles", headers=self.auth(admin)).json()
        builtin = [r for r in roles["items"] if r["builtin"]]
        self.assertEqual({r["name"] for r in builtin}, {"系统管理员", "普通成员"})
        admin_role = next(r for r in builtin if r["name"] == "系统管理员")
        self.assertEqual(admin_role["permissions"], PERMISSION_KEYS)

        # Built-in roles are customisable too (rename + change permissions).
        member_role = next(r for r in builtin if r["name"] == "普通成员")
        edited = self.client.patch(
            f"/api/roles/{member_role['id']}",
            json={"name": "知识库成员", "permissions": ["knowledge.view"]},
            headers=self.auth(admin),
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()["name"], "知识库成员")
        self.assertEqual(edited.json()["permissions"], ["knowledge.view"])

        # The last administrator role cannot lose full permissions.
        lost = self.client.patch(
            f"/api/roles/{admin_role['id']}", json={"permissions": ["knowledge.view"]}, headers=self.auth(admin)
        )
        self.assertEqual(lost.status_code, 422)
        self.assertEqual(lost.json()["error"]["code"], "system_role_immutable")

    def test_user_validation_and_self_protection(self):
        admin = self.login("admin", "first-pass")
        token = admin["token"]
        self.assertEqual(self.client.post("/api/users", json={"username": "admin", "password": "Secret123"}, headers=self.auth(token)).status_code, 409)
        self.assertEqual(self.client.post("/api/users", json={"username": "no-pass", "password": "123"}, headers=self.auth(token)).status_code, 422)
        self.assertEqual(self.client.post("/api/roles", json={"name": "bad", "permissions": ["nope"]}, headers=self.auth(token)).status_code, 422)
        self.assertEqual(self.client.post("/api/roles", json={"name": "bad", "permissions": ["*"]}, headers=self.auth(token)).status_code, 422)

        self.assertEqual(self.client.delete(f"/api/users/{admin['user']['id']}", headers=self.auth(token)).status_code, 422)
        self.assertEqual(self.client.patch(f"/api/users/{admin['user']['id']}", json={"enabled": False}, headers=self.auth(token)).status_code, 422)

        # A second full-permission admin (custom role) may disable the original
        # admin, but then cannot demote themself — that would leave no enabled admin.
        roles = self.client.get("/api/roles", headers=self.auth(token)).json()["items"]
        member_role = next(r for r in roles if r["name"] == "普通成员")
        alt_admin_role = self.make_role(token, "备用管理员", PERMISSION_KEYS)
        second = self.make_user(token, "bob", role_id=alt_admin_role["id"])
        bob = self.login("bob", "Secret123")["token"]
        # bob (another admin) may disable the original admin …
        self.assertEqual(
            self.client.patch(f"/api/users/{admin['user']['id']}", json={"enabled": False}, headers=self.auth(bob)).status_code,
            200,
        )
        # … but then bob cannot demote himself — that would leave no enabled admin.
        last = self.client.patch(f"/api/users/{second['id']}", json={"role_id": member_role["id"]}, headers=self.auth(bob))
        self.assertEqual(last.status_code, 422)
        self.assertEqual(last.json()["error"]["code"], "last_admin")

    def test_change_password_and_logout(self):
        admin = self.login("admin", "first-pass")
        token = admin["token"]
        user = self.make_user(token, "carol", password="Secret123")
        login = self.login("carol", "Secret123")
        carol = login["token"]

        bad = self.client.post("/api/auth/change-password", json={"old_password": "wrong", "new_password": "Secret456"}, headers=self.auth(carol))
        self.assertEqual(bad.status_code, 422)
        self.assertEqual(bad.json()["error"]["code"], "invalid_old_password")

        ok = self.client.post("/api/auth/change-password", json={"old_password": "Secret123", "new_password": "Secret456"}, headers=self.auth(carol))
        self.assertEqual(ok.status_code, 200, ok.text)
        # Current session stays valid; the old password no longer works.
        self.assertEqual(self.client.get("/api/auth/me", headers=self.auth(carol)).status_code, 200)
        self.assertEqual(self.client.post("/api/auth/login", json={"username": "carol", "password": "Secret123"}).status_code, 401)
        self.assertEqual(self.client.post("/api/auth/login", json={"username": "carol", "password": "Secret456"}).status_code, 200)

        # An admin password reset logs the target out everywhere.
        reset = self.client.patch(f"/api/users/{user['id']}", json={"password": "Secret789"}, headers=self.auth(token))
        self.assertEqual(reset.status_code, 200, reset.text)
        self.assertEqual(self.client.get("/api/auth/me", headers=self.auth(carol)).status_code, 401)
        self.assertEqual(self.client.post("/api/auth/login", json={"username": "carol", "password": "Secret789"}).status_code, 200)

    def test_admin_token_still_works_when_auth_enabled(self):
        app = make_app(admin_token="machine-token")
        with TestClient(app) as client:
            r = client.get("/api/apps", headers={"X-Admin-Token": "machine-token"})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(client.get("/api/apps").status_code, 401)

    def test_permission_catalog_and_auth_disabled(self):
        admin = self.login("admin", "first-pass")["token"]
        perms = self.client.get("/api/permissions", headers=self.auth(admin)).json()["items"]
        self.assertEqual([p["key"] for p in perms], PERMISSION_KEYS)
        self.assertEqual(len(perms), 48)
        self.assertTrue(all(p.get("group") for p in perms))
        self.assertEqual(perms[0]["key"], "agents.view")

    def test_action_level_permissions_and_legacy_keys(self):
        admin = self.login("admin", "first-pass")["token"]
        # legacy coarse keys are accepted and expanded to action-level keys
        legacy = self.make_role(admin, "旧权限兼容", ["knowledge"])
        self.assertEqual(legacy["permissions"], [k for k in PERMISSION_KEYS if k.startswith("knowledge.")])

        role = self.make_role(admin, "只读用户", ["users.view", "agents.view", "knowledge.view", "grants.view"])
        self.make_user(admin, "reader", role_id=role["id"])
        reader = self.login("reader", "Secret123")["token"]
        h = self.auth(reader)
        self.assertEqual(self.client.get("/api/users", headers=h).status_code, 200)
        self.assertEqual(self.client.post("/api/users", json={"username": "newbie", "password": "GoodPass1"}, headers=h).status_code, 403)
        self.assertEqual(self.client.get("/api/apps", headers=h).status_code, 200)
        self.assertEqual(self.client.post("/api/apps", json={"name": "x", "app_type": "simple"}, headers=h).status_code, 403)
        self.assertEqual(self.client.get("/api/workspace/default/knowledge", headers=h).status_code, 200)
        self.assertEqual(self.client.post("/api/workspace/default/knowledge", json={"name": "x"}, headers=h).status_code, 403)
        self.assertEqual(self.client.get("/api/resource-grants", headers=h).status_code, 200)
        self.assertEqual(
            self.client.post("/api/resource-grants", json={"subject_type": "role", "subject_id": role["id"], "resource_type": "agent", "resource_id": "*"}, headers=h).status_code,
            403,
        )
        self.assertEqual(self.client.get("/api/audit-logs", headers=h).status_code, 403)

        public = TestClient(create_app(Settings(db_path=Path(":memory:"), embedder_kind="hash", hash_dim=128)))
        with public:
            self.assertEqual(public.get("/api/auth/status").json(), {"auth_enabled": False})
            self.assertEqual(public.get("/api/apps").status_code, 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
