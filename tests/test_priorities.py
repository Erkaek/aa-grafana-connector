from unittest.mock import Mock, patch
from uuid import uuid4

from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.test import Client, override_settings
from django.urls import reverse

from grafana_connector import audit, conf, panels, rights
from grafana_connector.client import Grafana, GrafanaError
from grafana_connector.models import Account, Grant, Profile, Server
from grafana_connector.sync import run

from .base import PilotTestCase
from .test_access import rows
from .test_console import SITE, dashboard, target


def url(name, *args):
    return reverse("admin:grafana_connector_" + name, args=args)


def resources():
    folder, child, other = rows()
    child["parent"] = "inner"
    return [
        folder,
        {**folder, "key": "folder:inner", "uid": "inner", "title": "Nested", "parent": "ops"},
        child,
        other,
    ]


class AssignmentTests(PilotTestCase):
    def setUp(self):
        cache.clear()
        self.user = self.fresh()
        self.user.is_superuser = self.user.is_staff = True
        self.user.save()
        self.client.force_login(self.user)
        self.group = Group.objects.create(name="Pilots")
        self.key = f"group:{self.group.pk}"
        self.user_key = f"user:{self.user.pk}"
        self.account = Account.objects.create(user=self.user, grafana_id=71)
        self.remote = {
            "email": self.account.email,
            "login": self.account.login,
            "role": "None",
            "userId": 71,
            "isExternallySynced": True,
            "authLabels": ["Generic OAuth"],
        }
        self.api = Mock(spec=Grafana)
        self.api.org = 1
        self.api.users.return_value = {self.account.login: self.remote}
        self.api.resources.side_effect = resources
        self.api.members.return_value = set()
        self.api.level.return_value = ""
        self.api.create_team.return_value = 12
        for scope in ("portal", "sync", "audit"):
            p = patch("grafana_connector." + scope + ".Grafana", return_value=self.api)
            p.start()
            self.addCleanup(p.stop)

    def form(self, key, **fields):
        stamp = self.client.get(url("manage"), {"subject": key}).context["stamp"]
        return {"subject": key, "stamp": stamp, **fields}

    def preview(self, data):
        r = self.client.post(url("preview"), data)
        self.assertEqual(r.status_code, 200)
        data["confirmation"] = r.json()["confirmation"]
        return r.json()["members"]

    def assign(self, data):
        self.preview(data)
        self.assertEqual(self.client.post(url("manage"), data).status_code, 302)

    def test_superuser_can_manage_but_does_not_inherit_grants(self):
        self.assertTrue(self.user.has_perm(conf.ACCESS))
        self.assertFalse(conf.allowed(self.user))
        self.assertEqual(self.client.post(reverse("grafana_connector:connect")).status_code, 403)
        self.assertContains(
            self.client.get(url("manage"), {"subject": self.user_key}),
            "AA administration grants no Grafana access",
        )
        data = self.form(self.key, service="on", **{"grant_folder:ops": "View"})
        self.assertEqual(self.preview(data), [])
        self.client.post(url("manage"), data)
        self.assertFalse(conf.allowed(self.user))
        run(self.api, True, Mock())
        self.api.membership.assert_not_called()
        self.assertNotContains(self.client.get(reverse("grafana_connector:home")), "Production")
        self.group.user_set.add(self.user)
        self.assertTrue(conf.allowed(self.user))
        run(self.api, True, Mock())
        self.api.membership.assert_called_once_with(12, 71, True)
        self.api.members.return_value = {71}
        self.api.level.return_value = "View"
        self.group.user_set.remove(self.user)
        run(self.api, True, Mock())
        self.api.membership.assert_called_with(12, 71, False)
        self.assertFalse(conf.allowed(self.user))
        self.assertTrue(Account.objects.get().enabled)

    def test_superuser_direct_and_state_permissions_are_respected(self):
        self.assign(self.form(self.user_key, service="on", **{"grant_dashboard:a": "Edit"}))
        self.assertTrue(conf.allowed(self.user))
        self.assertIn(Grant.objects.get().profile.permission_id, rights.for_user(self.user))
        self.user.profile.state.permissions.add(self.access.pk, self.profile.permission_id)
        self.assign(self.form(self.user_key, service="off", **{"grant_dashboard:a": ""}))
        self.assertEqual(rights.for_user(self.user), {self.access.pk, self.profile.permission_id})
        self.user.profile.state.permissions.remove(self.access.pk, self.profile.permission_id)
        self.assertFalse(conf.allowed(self.user))

    def test_preview_is_read_only_and_rejects_membership_drift(self):
        self.group.user_set.add(self.user)
        data = self.form(self.key, service="on", **{"grant_folder:ops": "View"})
        (row,) = self.preview(data)
        self.assertEqual(row["name"], self.user.username)
        self.assertIn("Operations / Nested / Production", [x["resource"] for x in row["changes"]])
        self.assertEqual(Profile.objects.count(), 1)
        self.assertFalse(Grant.objects.exists())
        self.assertFalse(self.group.permissions.exists())
        self.api.create_team.assert_not_called()
        self.group.user_set.remove(self.user)
        self.assertContains(
            self.client.post(url("manage"), data, follow=True), "preview changed or expired"
        )
        self.assertFalse(Grant.objects.exists())

    def test_missing_and_modified_confirmation_do_not_write(self):
        data = self.form(self.key, service="on", **{"grant_folder:ops": "View"})
        self.client.post(url("manage"), data)
        self.preview(data)
        self.client.post(url("manage"), {**data, "grant_folder:ops": "Edit"})
        self.assertFalse(Grant.objects.exists())
        self.assertFalse(self.group.permissions.exists())

    def test_service_unlocks_existing_grants_and_inheritance_is_preserved(self):
        self.group.user_set.add(self.user)
        self.assign(self.form(self.key, **{"grant_folder:ops": "View"}))
        decision = self.form(self.user_key, service="on")
        (row,) = self.preview(decision)
        self.assertEqual(len(row["changes"]), 3)
        self.client.post(url("manage"), decision)
        self.assign(self.form(self.user_key, **{"grant_dashboard:a": "Edit"}))
        (row,) = self.preview(self.form(self.user_key, **{"grant_dashboard:a": ""}))
        (change,) = row["changes"]
        self.assertEqual((change["before"], change["after"]), ("Can edit", "Read only"))
        self.assertIn("Pilots", change["paths"][0])
        self.assign(self.form(self.user_key, **{"grant_dashboard:a": "View"}))
        (row,) = self.preview(self.form(self.user_key, **{"grant_dashboard:a": ""}))
        self.assertTrue(row["changes"][0]["kept"])

    def grant(self):
        self.profile.team_id = 12
        self.profile.save()
        self.user.user_permissions.add(self.profile.permission, self.access)
        Grant.objects.create(profile=self.profile, kind="folder", uid="ops")

    @override_settings(GRAFANA_CONNECTOR={"SETUP": SITE})
    def test_catalog_mode_previews_activation_without_writes(self):
        Server.objects.create(url=SITE["PUBLIC_URL"], org=1, active=True, sync=False)
        self.grant()
        result = self.client.post(url("synchronize"))
        self.assertContains(result, "Simulation after activation")
        self.assertContains(result, "Operations / Nested / Production")
        self.assertNotContains(result, "Confirm synchronization")
        self.assertEqual(
            self.client.post(
                url("synchronize"), {"confirmation": result.context["confirmation"]}
            ).status_code,
            403,
        )
        self.api.membership.assert_not_called()
        self.api.set_level.assert_not_called()

    @override_settings(GRAFANA_CONNECTOR={"SETUP": SITE})
    def test_global_confirmation_requires_unchanged_plan(self):
        Server.objects.create(url=SITE["PUBLIC_URL"], org=1, active=True, sync=True)
        self.grant()
        response = self.client.post(url("synchronize"))
        self.assertContains(response, "Test Pilot")
        self.assertContains(response, "Confirm synchronization")
        self.api.membership.assert_not_called()
        self.api.members.return_value = {71}
        self.api.level.return_value = "View"
        self.user.user_permissions.clear()
        stale = self.client.post(
            url("synchronize"), {"confirmation": response.context["confirmation"]}, follow=True
        )
        self.assertContains(stale, "preview changed or expired")
        self.api.membership.assert_not_called()
        plan = self.client.post(url("synchronize"))
        self.assertContains(plan, "No access")
        self.client.post(url("synchronize"), {"confirmation": plan.context["confirmation"]})
        self.api.membership.assert_called_once_with(12, 71, False)

    def test_audit_flags_sources_and_independent_grants(self):
        self.grant()
        self.api.members.return_value = {71}
        replies = {
            "access-control/users/71/permissions": [
                {"action": "datasources:query", "scope": "datasources:uid:ore"}
            ],
            "folders/ops/permissions": [
                {"teamId": 12, "permissionName": "View", "team": self.profile.team_name}
            ],
            "folders/inner/permissions": [],
            "teams/12/members": [{"userId": 71, "teamId": 12, "orgId": 1}],
            "dashboards/uid/a/permissions": [{"userId": 71, "permissionName": "View"}],
            "dashboards/uid/b/permissions": [
                {"teamId": 18, "team": "Other team", "permissionName": "Edit"}
            ],
            "teams/18/members": [{"userId": 71, "teamId": 18, "orgId": 1}],
        }
        self.api.request.side_effect = lambda method, path: replies[path]
        page = self.client.get(url("member", self.user.pk))
        self.assertContains(page, "datasources:uid:ore")
        self.assertContains(page, "Direct Grafana permission")
        self.assertContains(page, "Other team")
        self.assertContains(page, "Operations / Nested / Production")
        self.assertNotContains(page, self.profile.team_name)
        self.assertFalse(page.context["incomplete"])
        self.assertTrue(all(c.args[0] == "GET" for c in self.api.request.call_args_list))

    @override_settings(GRAFANA_CONNECTOR={"SETUP": SITE})
    def test_audit_summarizes_matching_approved_panels_without_sql(self):
        self.grant()
        digest = panels.build("a", dashboard())[0]["7"]["digest"]
        Server.objects.create(
            url=SITE["PUBLIC_URL"],
            org=1,
            active=True,
            sync=True,
            reader="opaque",
            approvals={"a": {"7": digest}},
        )
        self.api.members.return_value = {71}
        replies = {
            "access-control/users/71/permissions": {"folders:read": ["folders:uid:ops"]},
            "folders/ops/permissions": [
                {"teamId": 12, "permissionName": "View", "team": self.profile.team_name}
            ],
            "folders/inner/permissions": [],
            "dashboards/uid/a/permissions": [],
            "dashboards/uid/b/permissions": [],
            "dashboards/uid/a": {"dashboard": dashboard()},
        }
        self.api.request.side_effect = lambda method, path: replies[path]
        page = self.client.get(url("member", self.user.pk))
        self.assertContains(page, "mysql · shared")
        self.assertNotContains(page, "SELECT 42")
        replies["dashboards/uid/a"] = {"dashboard": dashboard("SELECT 17")}
        self.assertNotContains(self.client.get(url("member", self.user.pk)), "mysql · shared")

    def test_audit_unavailable_is_not_a_clean_report(self):
        self.remote["role"] = "Viewer"
        self.api.request.side_effect = GrafanaError("unavailable")
        result = self.client.get(url("member", self.user.pk))
        self.assertContains(result, "permissions could not be verified")
        self.assertContains(result, "This role can allow direct queries")
        self.assertContains(result, "comparison is incomplete")
        self.assertNotContains(result, "No direct source permission")
        self.remote["email"] = "different@example.org"
        self.api.request.reset_mock()
        self.assertContains(
            self.client.get(url("member", self.user.pk)), "No conclusion is possible"
        )
        self.api.request.assert_not_called()

    @override_settings(GRAFANA_CONNECTOR={"SETUP": SITE})
    def test_session_snapshot_is_short_lived_and_scoped(self):
        site = Server.objects.create(url=SITE["PUBLIC_URL"], org=1, active=True, sync=True)
        self.api.request.side_effect = GrafanaError("unlicensed")
        client = Mock()
        client.get.return_value.status_code = 200
        client.get.return_value.json.return_value = {
            "dashboards:read": ["private"],
            "datasources:query": ["datasources:*"],
        }
        audit.observe(client, site, self.account)
        audit.observe(client, site, self.account)
        client.get.assert_called_once()
        key = audit.observation_key(site, self.account)
        self.assertNotIn("private", repr(cache.get(key)))
        result = self.client.get(url("member", self.user.pk))
        self.assertContains(result, "Last verified panel session")
        self.assertContains(result, "datasources:*")
        site.revision = uuid4()
        self.assertIsNone(audit.sources(self.api, site, self.account))

    def test_restricted_tools_and_csrf(self):
        secure = Client(enforce_csrf_checks=True)
        secure.force_login(self.user)
        for endpoint in ("preview", "synchronize", "test_panel"):
            self.assertEqual(secure.post(url(endpoint)).status_code, 403)
        self.user.is_superuser = False
        self.user.save()
        self.assertEqual(self.client.get(url("member", self.user.pk)).status_code, 403)
        self.assertEqual(self.client.post(url("preview")).status_code, 403)
        self.api.users.assert_not_called()

    @override_settings(GRAFANA_CONNECTOR={"SETUP": SITE})
    @patch("requests.Session.request", side_effect=AssertionError("network"))
    def test_offline_guards(self, network):
        self.assertEqual(self.client.get(url("member", self.user.pk)).status_code, 403)
        for endpoint in ("preview", "test_panel", "synchronize"):
            self.assertEqual(self.client.post(url(endpoint)).status_code, 403)
        network.assert_not_called()
        self.api.resources.assert_not_called()


@override_settings(GRAFANA_CONNECTOR={"SETUP": SITE})
class ValidationTests(PilotTestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("Operator")
        self.client.force_login(self.admin)
        self.board = dashboard()
        self.item = panels.build("a", self.board)[0]["7"]
        self.site = Server.objects.create(
            url=SITE["PUBLIC_URL"],
            org=1,
            active=True,
            sync=True,
            reader="opaque",
            approvals={"a": {"7": self.item["digest"], "8": "old", "10": "gone"}},
        )
        self.data = {"uid": "a", "panel": "7", "revision": str(self.site.revision)}
        for path, attr in [("Grafana", "api"), ("reader_client", "reader")]:
            p = patch("grafana_connector.reading." + path)
            setattr(self, attr, p.start().return_value)
            self.addCleanup(p.stop)
        self.api.org = 1
        self.api.resources.side_effect = resources
        self.api.request.return_value = {"dashboard": self.board}

    def test_live_classification_and_unavailable_queries(self):
        self.board["panels"].extend(
            [
                {"id": 8, "targets": [target("SELECT 24")]},
                {"id": 9, "targets": [target("")]},
                {"id": 11, "targets": [target()]},
                {"id": 12, "targets": []},
            ]
        )
        response = self.client.get(url("review"), {"uid": "a"})
        self.assertEqual(
            response.context["counts"], dict(approved=1, changed=1, pending=1, skipped=1)
        )
        self.assertEqual(response.context["removed"], ["10"])
        self.assertContains(response, "Empty SQL query")
        self.assertContains(response, "No visible query")
        self.reader.request.assert_not_called()

    def test_no_reader_can_inspect_but_never_execute(self):
        Server.objects.update(sync=False, reader="", approvals={})
        response = self.client.get(url("review"), {"uid": "a"})
        self.assertContains(response, "Needs approval")
        self.assertNotContains(response, "Save selection")
        self.assertEqual(self.client.post(url("test_panel"), self.data).status_code, 403)
        self.reader.request.assert_not_called()

    def test_time_sensitive_range_matches_native_guard(self):
        doc = dashboard("SELECT $__timeFrom()")
        doc["time"] = {"from": "now-1M", "to": "now"}
        self.assertEqual(panels.build("a", doc), ({}, 1))

    def test_diagnostics_return_column_names_and_counts_only(self):
        frame = {
            "schema": {"fields": [{"name": "Ore", "type": "number"}]},
            "data": {"values": [[741293]]},
        }
        self.reader.request.side_effect = [
            {"datasources:query": ["datasources:*"]},
            {"results": {"A": {"frames": [frame]}}},
        ]
        result = self.client.post(url("test_panel"), {**self.data, "rawSql": "private"})
        self.assertEqual(result.json(), {"columns": ["Ore"], "rows": 1})
        self.assertNotContains(result, "741293")
        self.reader.request.assert_called_with("POST", "ds/query", json=self.item["payload"])

    def test_bad_reader_or_changed_plan_never_runs(self):
        self.reader.request.return_value = {"datasources:query": ["*"], "dashboards:write": ["*"]}
        self.assertEqual(self.client.post(url("test_panel"), self.data).status_code, 502)
        self.reader.request.reset_mock()
        self.api.request.return_value = {"dashboard": dashboard("SELECT 43")}
        for fields in ({}, {"panel": "3"}, {"revision": "unexpected"}):
            self.assertEqual(
                self.client.post(url("test_panel"), {**self.data, **fields}).status_code, 403
            )
        self.reader.request.assert_not_called()
        self.user.is_staff = True
        self.user.save()
        self.client.force_login(self.user)
        self.assertEqual(self.client.post(url("test_panel"), self.data).status_code, 403)
