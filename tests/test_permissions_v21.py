"""v0.21 tests: atomic operation permissions + per-resource action grants."""

from __future__ import annotations

import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from mediankb import create_app
from mediankb.config import Settings
from mediankb.models import ResourceGrant, Role, SchemaMeta
from mediankb.services import auth as auth_service
from mediankb.services import resource_grants as rg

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


class PermissionV21Tests(unittest.TestCase):
    def setUp(self):
        self.app = make_app()
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.admin = self.login("admin", "first-pass")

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

    def user(self, username, role_id=None):
        payload = {"username": username, "password": "Secret123"}
        if role_id:
            payload["role_id"] = role_id
        r = self.client.post("/api/users", json=payload, headers=self.auth(self.admin))
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def make_app_row(self, name="应用"):
        r = self.client.post("/api/apps", json={"name": name, "app_type": "simple"}, headers=self.auth(self.admin))
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def grant(self, **payload):
        payload.setdefault("subject_type", "role")
        r = self.client.post("/api/resource-grants", json=payload, headers=self.auth(self.admin))
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    # -------------------------------------------------------------- catalog
    def test_permission_catalog_is_atomic(self):
        perms = self.client.get("/api/permissions", headers=self.auth(self.admin)).json()["items"]
        keys = [p["key"] for p in perms]
        self.assertEqual(len(keys), 48)
        for key in (
            "agents.publish", "agents.workflow", "agents.api_view", "agents.api_manage", "agents.conversations",
            "knowledge.document_upload", "knowledge.document_edit", "knowledge.document_delete",
            "knowledge.vectorize", "knowledge.reembed", "knowledge.paragraph_edit", "knowledge.question_manage",
            "users.reset_password", "users.assign_role", "users.enable", "roles.delete", "grants.create",
            "models.create", "tools.import",
        ):
            self.assertIn(key, keys)
        # the intermediate v0.20 action keys are gone
        r = self.client.post("/api/roles", json={"name": "旧键", "permissions": ["knowledge.documents"]}, headers=self.auth(self.admin))
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["error"]["code"], "invalid_permissions")
        # coarse module macro still accepted as shorthand → expands to all atomic actions of the module
        macro = self.role("粗粒度宏", ["knowledge"])
        self.assertEqual(macro["permissions"], [k for k in keys if k.startswith("knowledge.")])

    # --------------------------------------------------- payload-dependent checks
    def test_user_patch_requires_the_matching_atomic_action(self):
        target = self.user("target", None)
        resetter = self.role("重置员", ["users.view", "users.reset_password"])
        self.user("resetter", resetter["id"])
        rt = self.login("resetter", "Secret123")
        h = self.auth(rt)

        ok = self.client.patch(f"/api/users/{target['id']}", json={"password": "Changed123"}, headers=h)
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(
            self.client.patch(f"/api/users/{target['id']}", json={"name": "改名"}, headers=h).status_code, 403
        )
        self.assertEqual(
            self.client.patch(f"/api/users/{target['id']}", json={"enabled": False}, headers=h).status_code, 403
        )
        self.assertEqual(
            self.client.patch(f"/api/users/{target['id']}", json={"role_id": resetter["id"]}, headers=h).status_code, 403
        )

        editor = self.role("资料员", ["users.view", "users.edit"])
        self.user("editor", editor["id"])
        et = self.login("editor", "Secret123")
        self.assertEqual(
            self.client.patch(f"/api/users/{target['id']}", json={"name": "改名成功"}, headers=self.auth(et)).status_code,
            200,
        )
        # 没有 reset_password 权限不能重置密码
        self.assertEqual(
            self.client.patch(f"/api/users/{target['id']}", json={"password": "Another123"}, headers=self.auth(et)).status_code,
            403,
        )

    def test_app_publish_vs_edit_and_resource_actions(self):
        role = self.role("发布员", ["agents.view", "agents.publish", "agents.edit"])
        self.user("publisher", role["id"])
        pub = self.login("publisher", "Secret123")
        h = self.auth(pub)
        app = self.make_app_row("发布测试")

        # no resource grant yet → handler-level resource check fails
        denied = self.client.patch(f"/api/apps/{app['id']}", json={"published": True}, headers=h)
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.json()["error"]["code"], "resource_forbidden")

        g = self.grant(subject_type="role", subject_id=role["id"], resource_type="agent", resource_id=app["id"], actions=["agents.view", "agents.publish"])
        self.assertEqual(g["actions"], ["agents.view", "agents.publish"])
        # 发布动作被授予 → 可以发布
        self.assertEqual(self.client.patch(f"/api/apps/{app['id']}", json={"published": True}, headers=h).status_code, 200)
        # 编辑动作未被授予 → 修改名称 resource_forbidden
        edit = self.client.patch(f"/api/apps/{app['id']}", json={"name": "改名"}, headers=h)
        self.assertEqual(edit.status_code, 403)
        self.assertEqual(edit.json()["error"]["code"], "resource_forbidden")
        # 只给 edit 权限时仍不能发布
        upd = self.client.patch(f"/api/resource-grants/{g['id']}", json={"actions": ["agents.view", "agents.edit"]}, headers=self.auth(self.admin))
        self.assertEqual(upd.status_code, 200, upd.text)
        self.assertEqual(self.client.patch(f"/api/apps/{app['id']}", json={"name": "改名"}, headers=h).status_code, 200)
        unpub = self.client.patch(f"/api/apps/{app['id']}", json={"published": False}, headers=h)
        self.assertEqual(unpub.status_code, 403)
        # role has agents.publish but its resource grant no longer contains it
        self.assertEqual(unpub.json()["error"]["code"], "resource_forbidden")

    # ---------------------------------------------------------- grant actions
    def test_resource_grant_action_sets_and_validation(self):
        role = self.role("观察员", ["agents.view"])
        app = self.make_app_row("资源")
        g = self.grant(subject_type="role", subject_id=role["id"], resource_type="agent", resource_id=app["id"], actions=["agents.view", "agents.chat"])
        self.assertEqual(g["actions"], ["agents.view", "agents.chat"])
        self.assertEqual(g["level"], "view")

        bad = self.client.post(
            "/api/resource-grants",
            json={"subject_type": "role", "subject_id": role["id"], "resource_type": "agent", "resource_id": app["id"], "actions": ["knowledge.view"]},
            headers=self.auth(self.admin),
        )
        self.assertEqual(bad.status_code, 422)
        empty = self.client.post(
            "/api/resource-grants",
            json={"subject_type": "role", "subject_id": role["id"], "resource_type": "agent", "resource_id": app["id"], "actions": []},
            headers=self.auth(self.admin),
        )
        self.assertEqual(empty.status_code, 422)

        # legacy level input still works → default action set
        legacy = self.grant(subject_type="role", subject_id=role["id"], resource_type="agent", resource_id="*", level="view")
        self.assertEqual(legacy["actions"], ["agents.view", "agents.chat", "agents.conversations"])
        self.assertEqual(legacy["level"], "view")
        # PATCH level=manage → all agent actions
        up = self.client.patch(f"/api/resource-grants/{legacy['id']}", json={"level": "manage"}, headers=self.auth(self.admin))
        self.assertEqual(up.status_code, 200, up.text)
        self.assertEqual(len(up.json()["actions"]), 10)
        self.assertEqual(up.json()["level"], "manage")

    def test_legacy_level_grants_are_migrated_to_actions(self):
        role = self.role("老授权角色", ["agents.view"])
        app = self.make_app_row("老资源")
        g = self.grant(subject_type="role", subject_id=role["id"], resource_type="agent", resource_id=app["id"], level="view")
        with self.app.state.session_factory() as s:
            row = s.get(ResourceGrant, g["id"])
            row.actions = None  # simulate a pre-v0.21 row
            row.level = "view"
            s.commit()
            changed = rg.migrate_legacy_grants(s)
            self.assertGreaterEqual(changed, 1)
            s.refresh(row)
            self.assertEqual(row.actions, ["agents.view", "agents.chat", "agents.conversations"])
            self.assertEqual(row.level, "view")

    def test_write_only_grant_gets_view_baseline(self):
        # v0.24: any non-empty grant automatically includes the module's view action.
        role = self.role("写授权角色", ["agents.view", "agents.edit"])
        self.user("writer", role["id"])
        app = self.make_app_row("写授权资源")
        g = self.grant(subject_type="role", subject_id=role["id"], resource_type="agent", resource_id=app["id"], actions=["agents.edit"])
        self.assertEqual(g["actions"], ["agents.view", "agents.edit"])
        h = self.auth(self.login("writer", "Secret123"))
        self.assertEqual(self.client.get(f"/api/apps/{app['id']}", headers=h).status_code, 200)
        names = [a["name"] for a in self.client.get("/api/apps", headers=h).json()["items"]]
        self.assertIn("写授权资源", names)

    def test_permission_schema_migration_expands_v20_action_keys_once(self):
        with self.app.state.session_factory() as s:
            s.delete(s.get(SchemaMeta, auth_service.PERMISSION_SCHEMA_KEY))
            member = s.scalars(select(Role).where(Role.name == "普通成员")).one()
            member.permissions = ["agents.edit", "agents.chat", "knowledge.documents", "records.view"]
            s.commit()
            auth_service.ensure_bootstrap(s, admin_password="unused-password")
            s.refresh(member)
            perms = set(member.permissions)
            for key in (
                "agents.edit", "agents.publish", "agents.workflow",
                "agents.chat", "agents.conversations",
                "knowledge.document_upload", "knowledge.document_edit",
                "knowledge.document_delete", "knowledge.vectorize",
                "records.view",
            ):
                self.assertIn(key, perms)
            self.assertEqual(s.get(SchemaMeta, auth_service.PERMISSION_SCHEMA_KEY).value, auth_service.PERMISSION_SCHEMA_VERSION)


if __name__ == "__main__":
    unittest.main(verbosity=2)
