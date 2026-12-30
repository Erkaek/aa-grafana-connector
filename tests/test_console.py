from io import StringIO
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.contrib.auth.models import Group, Permission, User
from django.core.cache import cache
from django.core.management import call_command
from django.test import Client, RequestFactory, SimpleTestCase, override_settings
from django.urls import reverse

from grafana_connector import conf, native, panels
from grafana_connector.models import Account, Grant, Server
from grafana_connector.server import reader_client

from .base import PilotTestCase
from .test_access import rows

SITE = {
    "PUBLIC_URL": "https://graphs.example.org",
    "API_URL": "http://127.0.0.1:7777",
    "ORG_ID": 1,
    "TOKEN": "catalog-only",
    "READER_KEY": Fernet.generate_key(),
}


def target(sql="SELECT 42"):
    return {"refId": "A", "rawSql": sql, "datasource": {"uid": "shared", "type": "mysql"}}


def dashboard(sql="SELECT 42"):
    return {"uid": "a", "panels": [{"id": 7, "title": "Ore", "targets": [target(sql)]}]}


@override_settings(GRAFANA_CONNECTOR={"SETUP": SITE})
class AdminConsoleTests(PilotTestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("Administrator")
        from allianceauth.authentication.models import UserProfile
        from allianceauth.eveonline.models import EveCharacter

        main = EveCharacter.objects.create(character_name="Administrator", character_id=10005)
        UserProfile.objects.filter(user=self.admin).update(main_character=main)
        self.client.force_login(self.admin)
        self.setup = reverse("admin:grafana_connector_setup")
        self.manage = reverse("admin:grafana_connector_manage")
        self.review = reverse("admin:grafana_connector_review")
        self.data = {"revision": "", "url": SITE["PUBLIC_URL"], "org": "1", "action": "activate"}

    @patch("requests.Session.request", side_effect=AssertionError("unexpected network"))
    def test_initial_views_and_scheduler_are_offline(self, network):
        for url in (
            self.setup,
            self.manage,
            self.review,
            reverse("admin:grafana_connector_account_changelist"),
            reverse("admin:grafana_connector_grant_changelist"),
        ):
            page = self.client.get(url)
            self.assertContains(page, "gc-tabs")
            self.assertNotContains(page, "grafana_connector/catalog.css")
            self.assertNotContains(page, SITE["TOKEN"])
        self.assertRedirects(
            self.client.get(reverse("admin:grafana_connector_server_changelist")), self.setup
        )
        self.assertContains(
            self.client.get(reverse("admin:app_list", args=["grafana_connector"])),
            "Access and configuration",
        )
        self.assertRedirects(
            self.client.get(reverse("grafana_connector:manage")),
            reverse("admin:grafana_connector_server_changelist"),
            fetch_redirect_response=False,
        )
        self.assertEqual(self.client.post(reverse("grafana_connector:manage"), {}).status_code, 405)
        self.assertEqual(
            self.client.post(reverse("admin:grafana_connector_synchronize")).status_code, 403
        )
        call_command("grafana_sync", "--apply", "--if-connected", stdout=StringIO())
        self.assertFalse(conf.enabled())
        self.assertFalse(Server.objects.exists())
        network.assert_not_called()

    @patch("grafana_connector.server.Grafana")
    def test_activation_is_explicit_and_pinned(self, api):
        api.return_value.resources.side_effect = rows
        for changes in ({"url": "https://other.example.org"}, {"org": "2"}):
            self.client.post(self.setup, {**self.data, **changes})
        api.assert_not_called()
        response = self.client.post(self.setup, {**self.data, "action": "check", "sync": "yes"})
        self.assertContains(response, "Test successful")
        self.assertFalse(Server.objects.exists())
        self.client.post(self.setup, self.data)
        self.assertFalse(conf.offline())
        self.assertFalse(conf.enabled())
        self.assertEqual(conf.base_url(api=True), SITE["API_URL"])
        record = Server.objects.get()
        self.client.post(self.setup, {"action": "enable", "revision": str(record.revision)})
        self.assertTrue(conf.enabled())
        self.client.post(self.setup, {"action": "pause", "revision": str(record.revision)})
        self.assertTrue(conf.enabled())
        account = Account.objects.create(user=self.user, grafana_id=29)
        self.client.post(
            self.setup, {"action": "pause", "revision": str(Server.objects.get().revision)}
        )
        self.assertTrue(conf.offline())
        self.assertTrue(Account.objects.filter(pk=account.pk, enabled=True).exists())
        self.assertIsNone(conf.option("TOKEN"))
        self.assertEqual(self.client.get(self.setup).context["url"], "")

    @patch("grafana_connector.server.Grafana")
    def test_native_submit_buttons_identify_a_single_action(self, api):
        api.return_value.resources.side_effect = rows
        form = {k: v for k, v in self.data.items() if k != "action"}
        self.assertContains(
            self.client.post(self.setup, {**form, "_check": "Test"}), "Test successful"
        )
        self.assertEqual(
            self.client.post(
                self.setup, {**form, "_check": "Test", "_activate": "Save"}
            ).status_code,
            403,
        )
        self.assertFalse(Server.objects.exists())
        self.client.post(self.setup, {**form, "_activate": "Save"})
        self.assertFalse(conf.offline())
        self.assertFalse(conf.enabled())

    def test_superuser_boundary_and_csrf(self):
        member = self.fresh()
        member.is_staff = True
        member.save()
        member.user_permissions.add(Permission.objects.get(codename="manage_access"))
        self.client.force_login(member)
        self.assertEqual(self.client.get(self.manage).status_code, 200)
        for url in (self.setup, self.review):
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(self.client.post(url, self.data).status_code, 403)
        admin = Client(enforce_csrf_checks=True)
        admin.force_login(self.admin)
        self.assertEqual(admin.post(self.setup, self.data).status_code, 403)
        session = admin.session
        session["hijack_history"] = ["123"]
        session.save()
        self.assertEqual(admin.get(self.setup).status_code, 302)

    def test_reader_is_separate_encrypted_and_revocable(self):
        record = Server.objects.create(url=SITE["PUBLIC_URL"], org=1, active=True, sync=True)
        fields = {"action": "reader", "reader": "test-reader", "revision": str(record.revision)}
        with patch("grafana_connector.server.Grafana") as api:
            response = self.client.post(self.setup, {**fields, "reader": SITE["TOKEN"]})
            api.assert_not_called()
            self.assertNotContains(response, SITE["TOKEN"])
            api.return_value.request.return_value = {
                "datasources:query": ["*"],
                "dashboards:write": ["*"],
            }
            self.client.post(self.setup, fields)
            self.assertFalse(Server.objects.get().reader)
            api.return_value.request.return_value = {
                "datasources:query": ["datasources:uid:shared"]
            }
            self.client.post(self.setup, fields)
        record.refresh_from_db()
        self.assertNotIn("test-reader", record.reader)
        self.assertEqual(
            reader_client(record).session.headers["Authorization"], "Bearer test-reader"
        )
        self.assertNotContains(self.client.get(self.setup), "test-reader")
        record.approvals = {"a": {"7": "digest"}}
        record.save()
        self.client.post(self.setup, {"action": "forget_reader", "revision": str(record.revision)})
        record.refresh_from_db()
        self.assertFalse(record.reader or record.approvals)

    @patch("grafana_connector.server.Grafana")
    def test_viewer_with_default_grafana_alerting(self, api):
        server = Server.objects.create(url=SITE["PUBLIC_URL"], org=1, active=True, sync=True)
        client = api.return_value
        client.request.return_value = {
            "datasources:query": ["datasources:*", "datasources:uid:grafana"],
            "datasources:read": ["datasources:*"],
            "plugins.app:access": ["plugins:*"],
            "alert.notifications.receivers:list": [""],
            "notifications.alerting.grafana.app/configs:get": ["configs:*"],
            "notifications.alerting.grafana.app/routingtrees:get": [
                "notifications.alerting.grafana.app/routingtrees:uid:user-defined"
            ],
            "rules.alerting.grafana.app/configs:get": ["rules-configs:*"],
        }
        page = self.client.post(
            self.setup,
            {"revision": str(server.revision), "_reader": "Save", "reader": "viewer-test"},
        )
        self.assertRedirects(page, self.setup, fetch_redirect_response=False)
        server.refresh_from_db()
        self.assertTrue(server.reader)
        self.assertNotIn("viewer-test", server.reader)
        client.check_org.assert_called_once_with()
        client.request.assert_called_once_with("GET", "access-control/user/permissions")
        self.assertContains(self.client.get(self.setup), "Reader configured")

    @patch("grafana_connector.server.Grafana")
    def test_reader_rejects_writes_and_unknown_actions_without_changing_settings(self, api):
        existing = Server.objects.create(
            url=SITE["PUBLIC_URL"],
            org=1,
            active=True,
            sync=True,
            reader="previous",
            approvals={"a": {"7": "digest"}},
        )
        fields = {"revision": str(existing.revision), "_reader": "Save", "reader": "rejected-test"}
        for action in (
            "alert.notifications.receivers:create",
            "alert.notifications.receivers:delete",
            "alert.notifications.receivers:test",
            "notifications.alerting.grafana.app/configs:update",
            "rules.alerting.grafana.app/configs:patch",
            "unknown:get",
            "unknown:list",
            "datasources:write",
            "dashboards:write",
            "*",
        ):
            with self.subTest(action=action):
                api.return_value.request.return_value = {
                    "datasources:query": ["datasources:*"],
                    "alert.notifications.receivers:list": [""],
                    action: ["*"],
                }
                page = self.client.post(self.setup, fields)
                self.assertContains(page, "must have no write permissions")
                self.assertNotContains(page, fields["reader"])
        unchanged = Server.objects.get()
        self.assertEqual(unchanged.revision, existing.revision)
        self.assertEqual(unchanged.reader, existing.reader)
        self.assertEqual(unchanged.approvals, existing.approvals)

    @patch("grafana_connector.server.Grafana")
    def test_reader_requires_real_query_scopes(self, api):
        server = Server.objects.create(url=SITE["PUBLIC_URL"], org=1, active=True, sync=True)
        fields = {"revision": str(server.revision), "_reader": "Save", "reader": "invalid-test"}
        for scopes in (None, [], [" "], [None], True, "datasources:*", {"a": "b"}):
            with self.subTest(scopes=scopes):
                api.return_value.request.return_value = {
                    "datasources:query": scopes,
                    "alert.notifications.receivers:list": [""],
                }
                self.assertContains(
                    self.client.post(self.setup, fields), "must have no write permissions"
                )
        for rights in (None, [], {"alert.notifications.receivers:list": [""]}):
            api.return_value.request.return_value = rights
            self.assertContains(
                self.client.post(self.setup, fields), "must have no write permissions"
            )
        self.assertFalse(Server.objects.get().reader)

    @patch("grafana_connector.reading.Grafana")
    def test_review_binds_panel_definition_and_revision(self, api):
        record = Server.objects.create(
            url=SITE["PUBLIC_URL"], org=1, active=True, sync=True, reader="opaque"
        )
        api.return_value.org = 1
        api.return_value.resources.side_effect = rows
        api.return_value.request.return_value = {"dashboard": dashboard()}
        response = self.client.get(self.review, {"uid": "a"})
        self.assertContains(response, "grafana_connector/catalog.css")
        digest = response.context["panels"][0]["digest"]
        fields = {"uid": "a", "revision": str(record.revision), "allow": "7", "digest_7": digest}
        api.return_value.request.return_value = {"dashboard": dashboard("SELECT 43")}
        self.client.post(self.review, fields)
        self.assertFalse(Server.objects.get().approvals)
        api.return_value.request.return_value = {"dashboard": dashboard()}
        self.client.post(self.review, fields)
        self.assertEqual(Server.objects.get().approvals, {"a": {"7": digest}})
        self.client.post(self.review, {"uid": "a", "revision": str(record.revision)})
        self.assertEqual(Server.objects.get().approvals, {"a": {"7": digest}})


@override_settings(GRAFANA_CONNECTOR={"SETUP": SITE})
class ProtectedReadingTests(PilotTestCase):
    def setUp(self):
        cache.clear()
        self.client.force_login(self.user)
        self.account = Account.objects.create(user=self.user, grafana_id=24)
        self.profile.team_id = 9
        self.profile.save()
        self.grant = Grant.objects.create(profile=self.profile, kind="folder", uid="ops")
        self.group = Group.objects.create(name="Logistics")
        self.user.groups.add(self.group)
        self.group.permissions.add(self.access, self.profile.permission)
        self.item = panels.build("a", dashboard())[0]["7"]
        Server.objects.create(
            url=SITE["PUBLIC_URL"],
            org=1,
            active=True,
            sync=True,
            reader="opaque",
            approvals={"a": {"7": self.item["digest"]}, "b": {"7": "other"}},
        )
        self.headers = {
            "Origin": SITE["PUBLIC_URL"],
            "X-Grafana-Org-Id": "1",
            "X-Dashboard-Uid": "a",
            "X-Panel-Id": "7",
            "Cookie": "grafana_session=" + "a" * 32,
        }
        c = patch("requests.Session.get")
        self.addCleanup(c.stop)
        self.identity = c.start().return_value
        self.identity.status_code = 200
        self.identity.json.return_value = {
            "id": 24,
            "orgId": 1,
            "isGrafanaAdmin": False,
            "isDisabled": False,
            "isExternallySynced": True,
            "authLabels": ["Generic OAuth"],
            "email": self.account.email,
            "login": self.account.login,
        }
        a = patch("grafana_connector.native.Grafana")
        b = patch("grafana_connector.native.reader_client")
        self.addCleanup(a.stop)
        self.addCleanup(b.stop)
        self.api = a.start().return_value
        self.reader = b.start().return_value
        self.api.org = 1
        self.api.users.return_value = {
            self.account.login: {
                "login": self.account.login,
                "email": self.account.email,
                "role": "None",
                "userId": 24,
                "authLabels": ["Generic OAuth"],
                "isExternallySynced": True,
            }
        }
        self.api.level.return_value = "View"
        self.api.members.return_value = {24}
        self.api.resources.side_effect = rows
        self.api.request.return_value = {"dashboard": dashboard()}
        self.reader.request.return_value = {
            "results": {
                "A": {
                    "frames": [
                        {
                            "schema": {
                                "fields": [
                                    {
                                        "name": "Stock",
                                        "type": "number",
                                        "config": {"links": ["private"]},
                                    }
                                ],
                                "meta": {"executedQueryString": "private"},
                            },
                            "data": {"values": [[4123]]},
                        }
                    ]
                }
            }
        }

    def post(self, body=None, **headers):
        request = RequestFactory().post(
            "/api/ds/query",
            body or self.item["payload"],
            content_type="application/json",
            headers={**self.headers, **headers},
        )
        return native.query(request)

    def test_inheritance_and_immediate_revocation(self):
        response = self.post()
        self.assertContains(response, "4123")
        self.assertNotContains(response, "SELECT")
        self.assertNotContains(response, "private")
        self.assertIn("no-store", response["Cache-Control"])
        self.reader.request.assert_called_once_with("POST", "ds/query", json=self.item["payload"])
        self.group.permissions.remove(self.profile.permission)
        self.assertEqual(self.post().status_code, 403)
        self.assertEqual(self.reader.request.call_count, 1)

    def test_superuser_panel_access_requires_current_grant(self):
        self.user.is_superuser = True
        self.user.save()
        self.assertEqual(self.post().status_code, 200)
        self.group.permissions.remove(self.profile.permission)
        self.assertEqual(self.post().status_code, 403)
        self.reader.request.assert_called_once()

    def test_no_result_view_on_aa(self):
        self.assertEqual(self.client.get("/grafana-connector/results/a/").status_code, 404)
        self.assertEqual(self.client.post("/api/ds/query").status_code, 404)

    def test_unrelated_board_changed_query_and_altered_request_are_blocked(self):
        for headers in [
            {"X-Dashboard-Uid": "b"},
            {"X-Panel-Id": "9"},
            {"X-Panel-Id": "7,7"},
            {"Authorization": "Basic other"},
            {"X-Grafana-Org-Id": "2"},
            {"Cookie": ""},
            {"Origin": "https://other.example.org"},
            {"Cookie": self.headers["Cookie"] + "; " + self.headers["Cookie"]},
        ]:
            self.assertEqual(self.post(**headers).status_code, 403)
        for queries in (
            [target("SELECT 43")],
            [target(), target()],
            [{**target(), "datasource": {"uid": "other"}}],
        ):
            self.assertEqual(self.post({"queries": queries}).status_code, 403)
        self.api.request.return_value = {"dashboard": dashboard("SELECT 43")}
        self.assertEqual(self.post().status_code, 403)
        self.reader.request.assert_not_called()

    def test_fields_and_dates_from_browser_never_execute(self):
        body = {
            "queries": [{**target(), "maxDataPoints": 200000, "additional": "private"}],
            "from": "now-3y",
        }
        self.assertEqual(self.post(body).status_code, 200)
        self.reader.request.assert_called_once_with("POST", "ds/query", json=self.item["payload"])

    def test_authentication_and_server_switch(self):
        reference = self.identity.json.return_value
        for changes in (
            {"login": "another"},
            {"id": 21},
            {"orgId": 3},
            {"isDisabled": True},
            {"isGrafanaAdmin": True},
            {"authLabels": []},
        ):
            self.identity.json.return_value = {**reference, **changes}
            self.assertEqual(self.post().status_code, 403)
        self.identity.json.return_value = reference
        self.identity.status_code = 401
        self.assertEqual(self.post().status_code, 403)
        self.identity.status_code = 200
        Server.objects.update(active=False)
        self.assertEqual(self.post().status_code, 403)
        self.reader.request.assert_not_called()

    def test_membership_identity_and_service_are_required(self):
        for remote in (self.api.members, self.api.level, self.api.users):
            old = remote.return_value
            remote.return_value = {}
            self.assertEqual(self.post().status_code, 403)
            remote.return_value = old
        self.account.enabled = False
        self.account.save()
        self.assertEqual(self.post().status_code, 403)
        self.reader.request.assert_not_called()

    def test_reader_errors_do_not_leak_details(self):
        self.reader.request.return_value = {"results": {"A": {"status": 400, "error": "private"}}}
        self.assertNotContains(self.post(), "private", status_code=503)

    @patch("grafana_connector.native.time.time", return_value=1800000000)
    def test_time_filter_is_pinned(self, clock):
        from django.core.exceptions import PermissionDenied

        query = target("SELECT 1 WHERE $__timeFilter(date)")
        plan = {"queries": [query], "from": "now-1h", "to": "now"}
        body = {"queries": [query], "from": "1799996400000", "to": "1800000000000"}
        native.check_targets(body, plan)
        for changes in ({"from": "0"}, {"to": "1700000000000"}):
            with self.assertRaises(PermissionDenied):
                native.check_targets({**body, **changes}, plan)


class PlanTests(SimpleTestCase):
    def test_only_saved_values_and_explicit_sources(self):
        doc = dashboard("SELECT ${zone:sqlstring}")
        self.assertEqual(panels.build("a", doc), ({}, 1))
        doc["templating"] = {"list": [{"name": "zone", "current": {"value": "Alpha"}}]}
        self.assertEqual(
            panels.build("a", doc)[0]["7"]["payload"]["queries"][0]["rawSql"], "SELECT 'Alpha'"
        )
        doc["panels"][0]["targets"][0]["datasource"]["uid"] = "$other"
        self.assertEqual(panels.build("a", doc), ({}, 1))

    def test_v2_and_nested_row_are_equivalent(self):
        doc = dashboard()
        v2 = {
            "elements": {
                "panel-7": {
                    "kind": "Panel",
                    "spec": {
                        "id": 7,
                        "title": "Ore",
                        "data": {
                            "spec": {
                                "queries": [
                                    {
                                        "spec": {
                                            "refId": "A",
                                            "query": {
                                                "spec": {"rawSql": "SELECT 42"},
                                                "group": "mysql",
                                                "datasource": {"name": "shared"},
                                            },
                                        }
                                    }
                                ]
                            }
                        },
                    },
                }
            }
        }
        self.assertEqual(panels.build("a", v2), panels.build("a", {"panels": [doc]}))

    def test_unsupported_hidden_and_unbound_targets(self):
        doc = dashboard()
        for change in (
            {"datasource": {}},
            {"datasource": {"uid": "abc", "type": "other"}},
            {"rawSql": "UPDATE something"},
            {"rawSql": "SELECT $unknown"},
        ):
            doc["panels"][0]["targets"] = [{**target(), **change}]
            self.assertEqual(panels.build("a", doc), ({}, 1))
        doc["panels"][0]["targets"] = [{**target(), "hide": True}]
        self.assertEqual(panels.build("a", doc), ({}, 0))
