from unittest.mock import Mock, patch

import requests
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from grafana_connector import conf
from grafana_connector.client import Grafana, GrafanaError
from grafana_connector.models import Account, Grant, Profile
from grafana_connector.sync import reconcile, run

from .base import PilotTestCase


class SyncTests(PilotTestCase):
    def setUp(self):
        self.user.user_permissions.add(self.profile.permission, self.access)
        self.account = Account.objects.create(user=self.user)
        self.grant = Grant.objects.create(profile=self.profile, kind="dashboard", uid="board-1")
        self.remote = {
            "email": self.account.email,
            "login": self.account.login,
            "role": "None",
            "userId": 41,
            "authLabels": ["Generic OAuth"],
            "isExternallySynced": True,
        }
        self.api = Mock(spec=Grafana)
        self.api.users.return_value = {self.account.login: self.remote}
        self.api.members.return_value = set()
        self.api.create_team.return_value = 23
        self.api.level.return_value = ""
        self.lock = Mock()
        self.lock.owned.return_value = True

    def sync(self, apply=True):
        return run(self.api, apply, self.lock)

    def test_preview_makes_no_remote_or_local_changes(self):
        self.assertEqual(len(self.sync(False).actions), 4)
        self.api.membership.assert_not_called()
        self.api.create_team.assert_not_called()
        self.api.set_level.assert_not_called()
        self.assertIsNone(Account.objects.get().grafana_id)
        self.assertIsNone(Profile.objects.get().team_id)
        with self.assertRaises(GrafanaError):
            reconcile(apply=True)

    def test_idempotence_and_revoke(self):
        self.assertFalse(self.sync().errors)
        self.api.membership.assert_called_once_with(23, 41, True)
        self.api.set_level.assert_called_once_with(self.grant, 23, "View")
        self.api.members.return_value = {41}
        self.api.level.return_value = "View"
        self.assertFalse(self.sync().actions)
        self.user.user_permissions.remove(self.profile.permission)
        self.sync()
        self.api.membership.assert_called_with(23, 41, False)
        self.api.set_level.assert_called_once()
        self.assertEqual(Account.objects.get().grafana_id, 41)

    def test_no_link_based_on_name_or_email(self):
        for key, value in [
            ("role", "Viewer"),
            ("email", self.user.email),
            ("isDisabled", True),
            ("isExternallySynced", False),
            ("authLabels", ["GitHub"]),
        ]:
            self.api.users.return_value = {self.account.login: {**self.remote, key: value}}
            self.assertTrue(self.sync().errors)
            self.api.membership.assert_not_called()
            self.assertIsNone(Account.objects.get().grafana_id)

    def test_lost_account_eligibility(self):
        self.sync()
        self.api.members.return_value = {41}
        self.api.level.return_value = "View"
        self.user.is_active = False
        self.user.save()
        self.sync()
        self.api.membership.assert_called_with(23, 41, False)
        self.api.membership.reset_mock()
        self.user.delete()
        self.sync()
        self.api.membership.assert_called_once_with(23, 41, False)

    def test_do_not_manage_foreign_members(self):
        self.api.members.return_value = {88}
        self.api.level.return_value = "Edit"
        self.assertTrue(self.sync().errors)
        self.api.membership.assert_not_called()
        self.api.set_level.assert_called_once_with(self.grant, 23, "")

    def test_disabled_profile_drops_grant_and_member(self):
        self.sync()
        Profile.objects.update(enabled=False)
        self.api.members.return_value = {41}
        self.api.level.return_value = "View"
        self.sync()
        self.api.membership.assert_called_with(23, 41, False)
        self.api.set_level.assert_called_with(self.grant, 23, "")

    def test_no_admission_on_failed_acl(self):
        self.api.set_level.side_effect = GrafanaError("offline")
        self.assertTrue(self.sync().errors)
        self.api.membership.assert_not_called()

    def test_unavailable_login_is_pending(self):
        self.api.users.return_value = {}
        self.assertEqual(self.sync().pending, 1)
        self.api.membership.assert_not_called()

    def test_lock_loss_stops_writes(self):
        self.lock.owned.return_value = False
        with self.assertRaises(GrafanaError):
            self.sync()
        self.api.create_team.assert_not_called()


class ClientTests(SimpleTestCase):
    def setUp(self):
        self.api = Grafana()
        self.api.request = Mock()

    def test_no_mass_acl_update(self):
        grant = Grant(kind="folder", uid="a-b")
        self.api.request.side_effect = [
            {},
            [{"teamId": 15, "permissionName": "View"}, {"teamId": 99, "permissionName": "Edit"}],
        ]
        self.api.set_level(grant, 15, "View")
        self.api.request.assert_any_call(
            "POST", "access-control/folders/a-b/teams/15", json={"permission": "View"}
        )
        self.assertEqual(self.api.request.call_count, 2)

    def test_inherited_permissions_are_not_overwritten(self):
        self.api.request.return_value = [{"teamId": 5, "permissionName": "View", "inherited": True}]
        self.assertEqual(self.api.level(Grant(kind="dashboard", uid="d"), 5), "")

    def test_no_redirections_and_no_secret_in_error(self):
        api = Grafana()
        api.session.request = Mock(side_effect=requests.ConnectionError("private-information"))
        with self.assertRaises(GrafanaError) as error:
            api.check_org()
        self.assertNotIn("private-information", str(error.exception))
        self.assertFalse(api.session.request.call_args.kwargs["allow_redirects"])

    def test_org_and_team_guards(self):
        self.api.request.return_value = {"id": 3}
        with self.assertRaises(GrafanaError):
            self.api.check_org()
        self.api.request.return_value = {"id": 3, "name": "Other", "orgId": 1}
        with self.assertRaises(GrafanaError):
            self.api.members(Profile(team_id=3))

    def test_invalid_uid(self):
        with self.assertRaises(GrafanaError):
            self.api.set_level(Grant(kind="folder", uid="../admin"), 5, "View")
        self.api.request.assert_not_called()

    @override_settings(GRAFANA_CONNECTOR={"PUBLIC_URL": "http://example.org"})
    def test_requires_tls(self):
        with self.assertRaises(ImproperlyConfigured):
            conf.base_url()


@patch("grafana_connector.admin.Grafana")
class AdminTests(PilotTestCase):
    def setUp(self):
        self.user.is_superuser = True
        self.user.is_staff = True
        self.user.save()
        self.client.force_login(self.user)

    def test_catalog_and_immutable_mapping(self, client):
        client.return_value.catalog.return_value = [
            ("dashboard", "board-1", "Industry / Mining"),
            ("folder", "f", "Finance"),
        ]
        url = reverse("admin:grafana_connector_grant_add")
        self.assertContains(self.client.get(url), "Industry / Mining")
        data = {
            "profile": self.profile.pk,
            "resource": "dashboard:board-1",
            "level": "View",
            "enabled": "on",
        }
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertContains(self.client.post(url, data), "already exists")
        grant = Grant.objects.get()
        edit = reverse("admin:grafana_connector_grant_change", args=[grant.pk])
        self.assertEqual(
            self.client.post(edit, {"level": "Edit", "resource": "folder:f"}).status_code, 302
        )
        grant.refresh_from_db()
        self.assertFalse(grant.enabled)
        self.assertEqual(grant.uid, "board-1")
        self.assertEqual(grant.level, "Edit")
        self.assertContains(
            self.client.get(reverse("admin:grafana_connector_grant_changelist")),
            "Industry / Mining",
        )

    def test_admin_can_create_profile(self, client):
        url = reverse("admin:grafana_connector_profile_add")
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(
            self.client.post(url, {"name": "Operations", "enabled": "on"}).status_code, 302
        )
        self.assertEqual(
            Profile.objects.get(name="Operations").permission.name, "Grafana | Operations"
        )

    def test_catalog_failure(self, client):
        client.return_value.catalog.side_effect = GrafanaError("offline")
        url = reverse("admin:grafana_connector_grant_add")
        self.assertContains(self.client.get(url), "catalog unavailable")
