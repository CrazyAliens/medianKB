"""v0.22: protected 系统管理员 role + password-confirmed transfer."""

from __future__ import annotations

import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from mediankb import create_app
from mediankb.config import Settings
from mediankb.models import User
from mediankb.services import auth as auth_service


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


class SystemAdminProtectionTests(unittest.TestCase):
    def setUp(self):
        auth_service.reset_login_throttle()
        self.addCleanup(auth_service.reset_login_throttle)
        self.app = make_app()
        self.client = TestClient(self.app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)
        self.admin = self.login("admin", "first-pass")
        self.roles = self.client.get("/api/roles", headers=self.auth(self.admin["token"])).json()["items"]
        self.admin_role = next(r for r in self.roles if r["name"] == "系统管理员")
        self.member_role = next(r for r in self.roles if r["name"] == "普通成员")

    def login(self, username, password):
        r = self.client.post("/api/auth/login", json={"username": username, "password": password})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def auth(self, token):
        return {"Authorization": f"Bearer {token}"}

    def make_user(self, username, role_id=None):
        payload = {"username": username, "password": "Secret123"}
        if role_id:
            payload["role_id"] = role_id
        r = self.client.post("/api/users", json=payload, headers=self.auth(self.admin["token"]))
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    def make_role(self, name, perms):
        r = self.client.post("/api/roles", json={"name": name, "permissions": perms}, headers=self.auth(self.admin["token"]))
        self.assertEqual(r.status_code, 201, r.text)
        return r.json()

    # ------------------------------------------------------------ protection
    def test_system_admin_role_is_immutable_and_undeletable(self):
        ah = self.auth(self.admin["token"])
        rid = self.admin_role["id"]
        for body in ({"permissions": ["knowledge.view"]}, {"name": "超级管理员"}, {"description": "x"}):
            r = self.client.patch(f"/api/roles/{rid}", json=body, headers=ah)
            self.assertEqual(r.status_code, 422, r.text)
            self.assertEqual(r.json()["error"]["code"], "system_role_immutable")
        r = self.client.delete(f"/api/roles/{rid}", headers=ah)
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["error"]["code"], "system_role_immutable")

        # The admin role cannot be handed out / taken away through the user APIs.
        r = self.client.post(
            "/api/users", json={"username": "newadmin", "password": "Secret123", "role_id": rid}, headers=ah
        )
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["error"]["code"], "system_role_protected")
        bob = self.make_user("bob")
        r = self.client.patch(f"/api/users/{bob['id']}", json={"role_id": rid}, headers=ah)
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["error"]["code"], "system_role_protected")
        r = self.client.patch(
            f"/api/users/{self.admin['user']['id']}", json={"role_id": self.member_role["id"]}, headers=ah
        )
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.json()["error"]["code"], "system_role_protected")
        # Deleting the admin account is refused as well.
        r = self.client.delete(f"/api/users/{self.admin['user']['id']}", headers=ah)
        self.assertEqual(r.status_code, 422)

    # ------------------------------------------------------------- transfer
    def test_transfer_requires_password_and_swaps_the_admin(self):
        ah = self.auth(self.admin["token"])
        bob = self.make_user("bob")
        wrong = self.client.post(
            "/api/system-admin/transfer", json={"user_id": bob["id"], "password": "WrongPass1"}, headers=ah
        )
        self.assertEqual(wrong.status_code, 422)
        self.assertEqual(wrong.json()["error"]["code"], "invalid_password")

        self_target = self.client.post(
            "/api/system-admin/transfer", json={"user_id": self.admin["user"]["id"], "password": "first-pass"}, headers=ah
        )
        self.assertEqual(self_target.status_code, 422)
        self.assertEqual(self_target.json()["error"]["code"], "already_system_admin")

        ok = self.client.post("/api/system-admin/transfer", json={"user_id": bob["id"], "password": "first-pass"}, headers=ah)
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(ok.json()["user"]["username"], "bob")
        self.assertEqual(ok.json()["user"]["role_name"], "系统管理员")

        # old admin loses system permissions immediately (same token)
        self.assertEqual(self.client.get("/api/users", headers=ah).status_code, 403)
        me_old = self.client.get("/api/auth/me", headers=ah)
        self.assertEqual(me_old.status_code, 200)
        self.assertEqual(me_old.json()["user"]["role_name"], "普通成员")
        # v0.24: the demoted admin's display name "系统管理员" becomes the username
        self.assertEqual(me_old.json()["user"]["name"], "admin")

        # the new admin can log in and manage users / roles
        bob_login = self.login("bob", "Secret123")
        self.assertEqual(bob_login["user"]["role_name"], "系统管理员")
        bh = self.auth(bob_login["token"])
        self.assertEqual(self.client.get("/api/users", headers=bh).status_code, 200)
        roles = self.client.get("/api/roles", headers=bh).json()["items"]
        counts = {r["name"]: r["user_count"] for r in roles}
        self.assertEqual(counts["系统管理员"], 1)
        self.assertEqual(counts["普通成员"], 1)

        # old admin can no longer call transfer (handler-level admin check)
        again = self.client.post(
            "/api/system-admin/transfer", json={"user_id": self.admin["user"]["id"], "password": "first-pass"}, headers=ah
        )
        self.assertEqual(again.status_code, 403)

        # audited
        logs = self.client.get("/api/audit-logs?action=admin_transfer", headers=bh).json()["items"]
        self.assertEqual(len(logs), 1)
        self.assertIn("bob", logs[0]["summary"])

    def test_non_admin_with_roles_edit_cannot_transfer(self):
        role = self.make_role("角色管理员", ["roles.edit", "users.view"])
        self.make_user("rolemanager", role["id"])
        rm = self.login("rolemanager", "Secret123")
        bob = self.make_user("charlie")
        r = self.client.post(
            "/api/system-admin/transfer",
            json={"user_id": bob["id"], "password": "Secret123"},
            headers=self.auth(rm["token"]),
        )
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.json()["error"]["code"], "system_admin_required")

    # -------------------------------------------------- single admin account
    def test_only_one_account_may_hold_the_system_admin_role(self):
        bob = self.make_user("bob")  # 普通成员
        with self.app.state.session_factory() as s:
            bob_row = s.get(User, bob["id"])
            bob_row.role_id = self.admin_role["id"]  # simulate legacy data / manual DB edit
            s.commit()
        with self.app.state.session_factory() as s:
            auth_service.ensure_bootstrap(s, admin_password="unused")
        roles = self.client.get("/api/roles", headers=self.auth(self.admin["token"])).json()["items"]
        counts = {r["name"]: r["user_count"] for r in roles}
        self.assertEqual(counts["系统管理员"], 1)
        self.assertEqual(counts["普通成员"], 1)
        users = self.client.get("/api/users", headers=self.auth(self.admin["token"])).json()["items"]
        by_name = {u["username"]: u["role_name"] for u in users}
        self.assertEqual(by_name["admin"], "系统管理员")
        self.assertEqual(by_name["bob"], "普通成员")

    def test_legacy_data_without_any_admin_holder_self_heals(self):
        # simulate legacy/manual data: the admin account was moved to 普通成员
        with self.app.state.session_factory() as s:
            admin_row = s.get(User, self.admin["user"]["id"])
            admin_row.role_id = self.member_role["id"]
            s.commit()
        with self.app.state.session_factory() as s:
            auth_service.ensure_bootstrap(s, admin_password="unused")
        me = self.client.get("/api/auth/me", headers=self.auth(self.admin["token"])).json()
        self.assertEqual(me["user"]["role_name"], "系统管理员")
        roles = self.client.get("/api/roles", headers=self.auth(self.admin["token"])).json()["items"]
        self.assertEqual(next(r for r in roles if r["name"] == "系统管理员")["user_count"], 1)

    def test_member_role_with_all_permissions_stays_editable(self):
        # v0.24 / N-01: is_system_admin_role is an explicit flag, not a full-perm heuristic.
        ah = self.auth(self.admin["token"])
        r = self.client.patch(
            f"/api/roles/{self.member_role['id']}", json={"permissions": auth_service.PERMISSION_KEYS}, headers=ah
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(len(r.json()["permissions"]), 48)
        back = self.client.patch(f"/api/roles/{self.member_role['id']}", json={"permissions": ["records.view"]}, headers=ah)
        self.assertEqual(back.status_code, 200, back.text)
        self.assertEqual(back.json()["permissions"], ["records.view"])

    def test_transfer_password_failures_are_throttled_and_audited(self):
        bob = self.make_user("bob")
        ah = self.auth(self.admin["token"])
        for i in range(4):
            r = self.client.post("/api/system-admin/transfer", json={"user_id": bob["id"], "password": "WrongPass1"}, headers=ah)
            self.assertEqual(r.status_code, 422, (i, r.text))
        fifth = self.client.post("/api/system-admin/transfer", json={"user_id": bob["id"], "password": "WrongPass1"}, headers=ah)
        self.assertEqual(fifth.status_code, 429)
        self.assertEqual(fifth.json()["error"]["code"], "too_many_attempts")
        # even the correct password is refused while throttled
        locked = self.client.post("/api/system-admin/transfer", json={"user_id": bob["id"], "password": "first-pass"}, headers=ah)
        self.assertEqual(locked.status_code, 429)
        logs = self.client.get("/api/audit-logs?action=admin_transfer_failed", headers=ah).json()["items"]
        self.assertEqual(len(logs), 5)
        auth_service.reset_login_throttle()
        ok = self.client.post("/api/system-admin/transfer", json={"user_id": bob["id"], "password": "first-pass"}, headers=ah)
        self.assertEqual(ok.status_code, 200, ok.text)

    # ------------------------------------------- self password change (old pwd)
    def test_admin_self_password_change_requires_old_password(self):
        ah = self.auth(self.admin["token"])
        me_id = self.admin["user"]["id"]
        second_session = self.auth(self.login("admin", "first-pass")["token"])

        missing = self.client.patch(f"/api/users/{me_id}", json={"password": "NewAdminPass1"}, headers=ah)
        self.assertEqual(missing.status_code, 422)
        self.assertEqual(missing.json()["error"]["code"], "old_password_required")
        wrong = self.client.patch(
            f"/api/users/{me_id}", json={"password": "NewAdminPass1", "old_password": "WrongPass1"}, headers=ah
        )
        self.assertEqual(wrong.status_code, 422)
        self.assertEqual(wrong.json()["error"]["code"], "invalid_old_password")

        ok = self.client.patch(
            f"/api/users/{me_id}", json={"password": "NewAdminPass1", "old_password": "first-pass"}, headers=ah
        )
        self.assertEqual(ok.status_code, 200, ok.text)
        # current session is kept, other sessions are revoked
        self.assertEqual(self.client.get("/api/auth/me", headers=ah).status_code, 200)
        self.assertEqual(self.client.get("/api/auth/me", headers=second_session).status_code, 401)
        # old password no longer works; new one does
        self.assertEqual(
            self.client.post("/api/auth/login", json={"username": "admin", "password": "first-pass"}).status_code, 401
        )
        self.assertEqual(
            self.client.post("/api/auth/login", json={"username": "admin", "password": "NewAdminPass1"}).status_code, 200
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
