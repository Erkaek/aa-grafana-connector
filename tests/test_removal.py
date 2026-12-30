from unittest.mock import Mock, patch

from django.contrib.admin.models import DELETION, LogEntry
from django.contrib.auth.models import Permission, User
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone
from oauth2_provider.models import get_access_token_model, get_application_model

from grafana_connector.models import Account, Server

from .base import PilotTestCase
from .test_console import SITE


def response(payload=None, status=200):
    obj = Mock(status_code=status)
    obj.json.return_value = payload
    return obj


@override_settings(GRAFANA_CONNECTOR={"SETUP": SITE})
class RemovalTests(PilotTestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("Operator")
        self.client.force_login(self.admin)
        self.account = Account.objects.create(user=self.user, grafana_id=1256)
        self.site = Server.objects.create(url=SITE["PUBLIC_URL"], org=1, active=True, sync=True)
        self.url = reverse("admin:grafana_connector_account_remove", args=[self.account.pk])
        self.change = reverse("admin:grafana_connector_account_change", args=[self.account.pk])
        self.remote = {
            "id": 1256,
            "orgId": 1,
            "login": self.account.login,
            "email": self.account.email,
            "isExternal": True,
            "isExternallySynced": True,
            "isProvisioned": False,
            "authLabels": ["Generic OAuth"],
            "isGrafanaAdmin": False,
        }
        self.actor = {"id": 2, "isGrafanaAdmin": True}
        self.org = {"orgId": 1, "role": "None"}
        self.network = patch("requests.Session.request")
        self.request = self.network.start()
        self.addCleanup(self.network.stop)
        self.mutex = patch("grafana_connector.removal.get_redis_client")
        self.lock = self.mutex.start().return_value.lock.return_value
        self.addCleanup(self.mutex.stop)

    def form(self):
        page = self.client.get(self.url)
        self.assertContains(page, self.account.login)
        return {
            "ticket": page.context["ticket"],
            "confirm": "1256",
            "admin_name": "server-admin",
            "admin_password": "temporary-private",
        }

    def test_native_account_actions_and_confirmation_need_no_custom_styles(self):
        page = self.client.get(self.change)
        self.assertTemplateUsed(page, "admin/grafana_connector/account/submit_line.html")
        self.assertContains(page, 'class="deletelink"')
        confirmation = self.client.get(self.url)
        self.assertTemplateUsed(confirmation, "admin/delete_confirmation.html")
        self.assertContains(confirmation, 'pattern="1256"')
        for view in (page, confirmation):
            self.assertNotContains(view, "grafana_connector/catalog.css")
            self.assertNotContains(view, "--gc-")

    def test_explicit_delete_revokes_only_this_client_and_keeps_user(self):
        model = get_access_token_model()
        for client_id in ("aa-grafana", "other"):
            app = get_application_model().objects.create(client_id=client_id, name=client_id)
            model.objects.create(
                user=self.user, application=app, token=client_id, expires=timezone.now()
            )
        self.assertContains(self.client.get(self.change), self.url)
        data = self.form()
        self.request.assert_not_called()
        self.request.side_effect = [
            response(self.actor),
            response([self.org]),
            response(self.remote),
            response(),
            response(status=404),
        ]
        page = self.client.post(self.url, data)
        self.assertRedirects(
            page,
            reverse("admin:grafana_connector_account_changelist"),
            fetch_redirect_response=False,
        )
        self.assertFalse(Account.objects.exists())
        self.assertTrue(self.fresh().is_active)
        self.assertEqual(
            list(model.objects.values_list("application__client_id", flat=True)), ["other"]
        )
        self.assertTrue(LogEntry.objects.filter(user=self.admin, action_flag=DELETION).exists())
        self.assertEqual(
            [x.args for x in self.request.call_args_list if x.args[0] == "DELETE"],
            [("DELETE", SITE["API_URL"] + "/api/admin/users/1256")],
        )
        self.assertTrue(
            all(call.kwargs["allow_redirects"] is False for call in self.request.call_args_list)
        )
        self.assertEqual(self.client.post(self.url, data).status_code, 404)

    def test_generic_and_bulk_delete_unavailable_and_access_is_restricted(self):
        self.assertEqual(
            self.client.get(self.change.replace("/change/", "/delete/")).status_code, 403
        )
        self.assertNotContains(
            self.client.get(reverse("admin:grafana_connector_account_changelist")),
            "delete_selected",
        )
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.admin)
        self.assertEqual(csrf.post(self.url, self.form()).status_code, 403)
        staff = User.objects.create_user(username="delegated", is_staff=True)
        staff.user_permissions.add(
            *Permission.objects.filter(
                codename__in=["view_account", "change_account", "manage_access"]
            )
        )
        self.client.force_login(staff)
        self.assertNotContains(self.client.get(self.change), self.url)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.client.post(self.url, {}).status_code, 403)
        self.assertTrue(Account.objects.exists())
        self.request.assert_not_called()

    def test_stale_or_altered_confirmation_and_lock(self):
        form = self.form()
        for change in ({"ticket": "edited"}, {"confirm": "1257"}, {"confirm": ["1256", "1256"]}):
            self.assertContains(
                self.client.post(self.url, {**form, **change}), "Deletion not confirmed"
            )
        self.lock.acquire.return_value = False
        self.assertContains(self.client.post(self.url, form), "Synchronization in progress")
        self.lock.acquire.return_value = True
        Account.objects.update(enabled=False)
        self.assertContains(self.client.post(self.url, form), "Deletion not confirmed")
        self.request.assert_not_called()
        self.assertTrue(Account.objects.exists())

    def test_hijacked_session_cannot_delete(self):
        data = self.form()
        session = self.client.session
        session["hijack_history"] = ["123"]
        session.save()
        self.assertEqual(self.client.post(self.url, data).status_code, 302)
        self.request.assert_not_called()

    def test_disconnected_or_unverified_account(self):
        data = self.form()
        Account.objects.update(grafana_id=None)
        self.assertNotContains(self.client.get(self.url), "admin_password")
        self.assertEqual(self.client.post(self.url, data).status_code, 403)
        Server.objects.update(active=False)
        Account.objects.update(grafana_id=1256)
        self.assertNotContains(self.client.get(self.url), "admin_password")
        self.assertEqual(self.client.post(self.url, data).status_code, 403)
        self.request.assert_not_called()

    def test_foreign_privileged_or_ambiguous_account_never_deleted(self):
        data = self.form()
        for change in (
            {"login": "existing"},
            {"email": "other"},
            {"isProvisioned": True},
            {"isExternal": False},
            {"id": 5},
            {"orgId": 2},
            {"isServiceAccount": True},
            {"isGrafanaAdmin": True},
            {"authLabels": ["LDAP"]},
        ):
            self.request.side_effect = [
                response(self.actor),
                response([self.org]),
                response({**self.remote, **change}),
            ]
            self.assertContains(self.client.post(self.url, data), "Deletion not confirmed")
        for orgs in ([], [self.org, self.org], [{**self.org, "role": "Admin"}]):
            self.request.side_effect = [response(self.actor), response(orgs)]
            self.assertContains(self.client.post(self.url, data), "Deletion not confirmed")
        self.assertTrue(Account.objects.exists())
        self.assertTrue(all(c.args[0] == "GET" for c in self.request.call_args_list))

    def test_remote_failure_retains_link_and_redacts_secrets(self):
        data = self.form()
        for replies in (
            [response(status=401)],
            [response({**self.actor, "isGrafanaAdmin": False})],
            [
                response(self.actor),
                response([self.org]),
                response(self.remote),
                response(status=403),
            ],
            [
                response(self.actor),
                response([self.org]),
                response(self.remote),
                response(),
                response(self.remote),
            ],
        ):
            self.request.side_effect = replies
            page = self.client.post(self.url, data)
            self.assertContains(page, "Deletion not confirmed")
            self.assertNotContains(page, data["admin_password"])
            self.assertTrue(Account.objects.exists())
            self.assertFalse(LogEntry.objects.filter(action_flag=DELETION).exists())
