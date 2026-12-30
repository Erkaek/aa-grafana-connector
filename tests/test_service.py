import base64
import hashlib
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth.models import Group
from django.core.management import CommandError, call_command
from django.test import Client, override_settings
from django.urls import reverse
from oauth2_provider.models import get_application_model

from grafana_connector import conf
from grafana_connector.auth_hooks import GrafanaService
from grafana_connector.models import Account, Profile

from .base import PilotTestCase


class ServiceTests(PilotTestCase):
    def setUp(self):
        self.client.force_login(self.user)
        self.connect = reverse("grafana_connector:connect")
        self.disconnect = reverse("grafana_connector:disconnect")
        self.services = reverse("services:services")

    def test_native_service_requires_permission_and_post(self):
        self.assertNotContains(self.client.get(self.services), self.connect)
        self.assertEqual(self.client.post(self.connect).status_code, 403)
        self.user.user_permissions.add(self.access)
        self.assertContains(self.client.get(self.services), self.connect)
        self.assertEqual(self.client.get(self.connect).status_code, 405)
        self.assertFalse(Account.objects.exists())
        self.assertRedirects(
            self.client.post(self.connect), conf.callback(), fetch_redirect_response=False
        )
        account = Account.objects.get()
        self.assertNotEqual(account.email, self.user.email)
        self.assertContains(self.client.get(self.services), self.disconnect)
        self.assertEqual(self.client.get(self.disconnect).status_code, 405)
        self.assertRedirects(
            self.client.post(self.disconnect), self.services, fetch_redirect_response=False
        )
        self.assertFalse(Account.objects.get().enabled)
        self.client.post(self.connect)
        self.assertEqual(account.login, Account.objects.get().login)

    def test_disconnect_keeps_mapping(self):
        account = Account.objects.create(user=self.user, grafana_id=56)
        self.assertTrue(GrafanaService().delete_user(self.user))
        account.refresh_from_db()
        self.assertFalse(account.enabled)
        self.assertEqual(account.grafana_id, 56)
        self.user.delete()
        account.refresh_from_db()
        self.assertIsNone(account.user_id)

    def test_direct_group_and_state_permissions(self):
        name = self.profile.perm_name
        group = Group.objects.create(name="Pilots")
        self.user.groups.add(group)
        group.permissions.add(self.profile.permission)
        self.assertTrue(self.fresh().has_perm(name))
        group.permissions.remove(self.profile.permission)
        self.assertFalse(self.fresh().has_perm(name))
        self.user.user_permissions.add(self.profile.permission)
        self.assertTrue(self.fresh().has_perm(name))
        self.user.user_permissions.remove(self.profile.permission)
        self.fresh().profile.state.permissions.add(self.profile.permission_id)
        self.assertTrue(self.fresh().has_perm(name))
        self.profile.name = "Mining"
        self.profile.save()
        self.assertEqual(Profile.objects.get().permission.name, "Grafana | Mining")
        self.assertTrue(self.fresh().has_perm(name))

    @override_settings(GRAFANA_CONNECTOR={})
    def test_fresh_install_is_disabled(self):
        self.user.user_permissions.add(self.access)
        self.assertEqual(self.client.post(self.connect).status_code, 403)
        self.assertNotContains(self.client.get(self.services), self.connect)

    def test_csrf(self):
        c = Client(enforce_csrf_checks=True)
        c.force_login(self.user)
        self.user.user_permissions.add(self.access)
        self.assertEqual(c.post(self.connect).status_code, 403)


class OAuthTests(PilotTestCase):
    def setUp(self):
        self.client.force_login(self.user)
        self.user.user_permissions.add(self.access)
        self.account = Account.objects.create(user=self.user)
        self.auth_url = reverse("grafana_connector:authorize")
        self.token_url = reverse("grafana_connector_api:token")
        self.info_url = reverse("grafana_connector_api:userinfo")
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "secret"
            call_command("grafana_setup", secret_file=str(path), verbosity=0)
            self.secret = path.read_text()
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.verifier = secrets.token_urlsafe(48)
        digest = hashlib.sha256(self.verifier.encode()).digest()
        self.params = {
            "client_id": conf.client_id(),
            "scope": "grafana",
            "response_type": "code",
            "redirect_uri": conf.callback(),
            "state": "sample",
            "code_challenge": base64.urlsafe_b64encode(digest).decode().rstrip("="),
            "code_challenge_method": "S256",
        }

    def code(self):
        response = self.client.get(self.auth_url, self.params)
        self.assertEqual(response.status_code, 302)
        query = parse_qs(urlsplit(response.url).query)
        self.assertEqual(query["state"], ["sample"])
        return query["code"][0]

    def exchange(self, code, **extra):
        data = {
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": self.verifier,
            "redirect_uri": conf.callback(),
            "client_id": conf.client_id(),
            "client_secret": self.secret,
        }
        return self.exchange_form({**data, **extra})

    def exchange_form(self, data):
        from urllib.parse import urlencode

        return Client(enforce_csrf_checks=True).post(
            self.token_url, urlencode(data), content_type="application/x-www-form-urlencoded"
        )

    def test_code_pkce_identity_and_disconnect(self):
        code = self.code()
        response = self.exchange(code)
        self.assertEqual(response.status_code, 200)
        token = response.json()["access_token"]
        self.assertNotEqual(self.exchange(code).status_code, 200)
        headers = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
        info = Client().get(self.info_url, **headers)
        self.assertEqual(info.status_code, 200)
        self.assertEqual(info.json()["role"], "None")
        self.assertEqual(info.json()["login"], self.account.login)
        self.assertNotContains(info, self.user.email)
        self.assertIn("no-store", info["Cache-Control"])
        self.assertEqual(Client().get(self.info_url, {"access_token": token}).status_code, 403)
        self.client.post(reverse("grafana_connector:disconnect"))
        self.assertEqual(Client().get(self.info_url, **headers).status_code, 403)

    def test_bad_pkce_and_wrong_client(self):
        self.assertNotEqual(self.exchange(self.code(), code_verifier="x" * 64).status_code, 200)
        self.assertNotEqual(self.exchange(self.code(), client_secret="wrong").status_code, 200)
        for key, value in [
            ("redirect_uri", "https://other.example.org"),
            ("client_id", "other"),
            ("code_challenge_method", "plain"),
            ("scope", "write"),
            ("code_challenge", ""),
        ]:
            self.assertEqual(
                self.client.get(self.auth_url, {**self.params, key: value}).status_code, 403
            )
        self.assertEqual(Client().get(self.info_url).status_code, 403)

    def test_revocation_before_code_exchange(self):
        code = self.code()
        self.user.user_permissions.clear()
        self.assertEqual(self.exchange(code).status_code, 403)
        self.assertEqual(self.client.get(self.auth_url, self.params).status_code, 403)

    def test_no_client_overwrite(self):
        with self.assertRaises(CommandError):
            call_command("grafana_setup", secret_file="unused")
        self.assertNotEqual(get_application_model().objects.get().client_secret, self.secret)


class LocaleTests(PilotTestCase):
    def test_fr(self):
        from django.utils.translation import override

        with override("fr-fr"):
            self.assertEqual(str(Profile._meta.verbose_name_plural), "Profils d’accès")
