from unittest.mock import patch

from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Group, Permission, User
from django.test import Client
from django.urls import reverse

from grafana_connector import access
from grafana_connector.client import Grafana, GrafanaError
from grafana_connector.models import Grant, Profile
from grafana_connector.portal import find_sources

from .base import PilotTestCase


def rows():
    return [
        {
            "kind": "folder",
            "key": "folder:ops",
            "uid": "ops",
            "title": "Operations",
            "parent": "",
            "parent_title": "",
        },
        {
            "kind": "dashboard",
            "key": "dashboard:a",
            "uid": "a",
            "title": "Production",
            "parent": "ops",
            "parent_title": "Operations",
        },
        {
            "kind": "dashboard",
            "key": "dashboard:b",
            "uid": "b",
            "title": "Finances",
            "parent": "",
            "parent_title": "",
        },
    ]


class PortalTests(PilotTestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("Admin")
        from allianceauth.authentication.models import UserProfile
        from allianceauth.eveonline.models import EveCharacter

        ch = EveCharacter.objects.create(character_name="Administrator", character_id=10005)
        UserProfile.objects.filter(user=self.admin).update(main_character=ch)
        self.client.force_login(self.admin)
        self.group = Group.objects.create(name="Industry")
        self.group.user_set.add(self.user)
        self.group_key = f"group:{self.group.pk}"
        self.user_key = f"user:{self.user.pk}"
        self.url = reverse("admin:grafana_connector_manage")
        self.api = patch("grafana_connector.portal.Grafana", autospec=True)
        self.remote = self.api.start().return_value
        self.addCleanup(self.api.stop)
        self.remote.org = 1
        self.remote.resources.side_effect = rows

    def snapshot(self, key):
        page = self.client.get(self.url, {"subject": key})
        self.assertEqual(page.status_code, 200)
        return page.context["stamp"]

    def assign(self, key, changes, service="", stamp=None):
        data = {"subject": key, "stamp": stamp or self.snapshot(key), "service": service}
        data.update({"grant_" + k: v for k, v in changes.items()})
        preview = self.client.post(reverse("admin:grafana_connector_preview"), data)
        if preview.status_code == 200:
            data["confirmation"] = preview.json()["confirmation"]
        return self.client.post(self.url, data, follow=True)

    def test_listing_does_not_create_grants_or_teams(self):
        result = self.client.get(self.url)
        self.assertContains(result, "Production")
        self.assertContains(result, "Operations")
        self.assertContains(result, "Finances")
        self.assertEqual(result.context["boards"], 2)
        self.assertEqual(result.context["folders"], 1)
        self.assertFalse(Grant.objects.exists())
        self.remote.create_team.assert_not_called()
        self.assertContains(
            self.client.get(reverse("admin:grafana_connector_subjects"), {"q": "indu"}), "Industry"
        )
        people = self.client.get(
            reverse("admin:grafana_connector_subjects"), {"kind": "user", "q": "Pilot"}
        ).json()["items"]
        self.assertEqual([x["key"] for x in people], [self.user_key])

    def test_subject_pagination_and_search(self):
        Group.objects.bulk_create([Group(name=f"Demo {n:03}") for n in range(75)])
        url = reverse("admin:grafana_connector_subjects")
        first = self.client.get(url, {"q": "Demo"}).json()
        last = self.client.get(url, {"q": "Demo", "offset": 60}).json()
        self.assertTrue(first["more"])
        self.assertFalse(last["more"])
        self.assertEqual(len({record["key"] for record in first["items"] + last["items"]}), 75)
        self.assertEqual(self.client.get(url, {"offset": "-1"}).status_code, 403)

    def test_group_user_overlap_and_revoke(self):
        self.assign(self.group_key, {"folder:ops": "View"}, "on")
        self.assertTrue(self.fresh().has_perm("grafana_connector.access_grafana"))
        self.assign(self.user_key, {"dashboard:a": "Edit"})
        response = self.client.get(self.url, {"subject": self.user_key})
        entry = next(i for i in response.context["entries"] if i["key"] == "dashboard:a")
        self.assertEqual(entry["direct"], "Edit")
        self.assertEqual(entry["owners"][0]["via"], "Operations")
        self.assertEqual(entry["owners"][0]["name"], "Industry")
        self.assign(self.user_key, {"dashboard:a": ""})
        self.client.force_login(self.user)
        page = self.client.get(reverse("grafana_connector:home"))
        self.assertContains(page, "Production")
        self.assertNotContains(page, "Finances")
        self.assertContains(page, "Industry")
        self.client.force_login(self.admin)
        self.assign(self.group_key, {"folder:ops": ""}, "off")
        self.assertFalse(self.fresh().has_perm("grafana_connector.access_grafana"))
        self.assertFalse(self.group.permissions.exists())
        self.assertEqual(LogEntry.objects.filter(user=self.admin).count(), 4)

    def test_direct_and_group_share_one_permission(self):
        self.assign(self.group_key, {"dashboard:a": "View", "dashboard:b": "Edit"}, "on")
        self.assign(self.user_key, {"dashboard:a": "View"})
        self.assertEqual(Profile.objects.exclude(direct_key=None).count(), 2)
        self.assertEqual(Grant.objects.count(), 2)
        self.assign(self.group_key, {"dashboard:a": "Edit"})
        self.assertEqual(self.group.permissions.filter(codename__startswith="grant").count(), 2)
        self.assertTrue(
            self.user.user_permissions.filter(
                pk=Grant.objects.get(uid="a", level="View").profile.permission_id
            ).exists()
        )
        self.assertTrue(self.group.permissions.filter(pk=self.access.pk).exists())

    def test_edit_is_atomic_and_ignores_forged_ids(self):
        self.assign(self.group_key, {"dashboard:a": "View", "dashboard:unknown": "Edit"}, "on")
        self.assign(self.group_key, {"dashboard:b": "Admin"})
        self.assertFalse(self.group.permissions.exists())
        self.assertFalse(Grant.objects.exists())

    def test_no_lost_update_or_subject_substitution(self):
        token = self.snapshot(self.group_key)
        self.assign(self.group_key, {"dashboard:a": "View"}, stamp=token)
        self.assign(self.group_key, {"dashboard:a": "Edit"}, stamp=token)
        self.assign(self.user_key, {"dashboard:b": "Edit"}, stamp=token)
        self.assertEqual(Grant.objects.get().level, "View")
        self.assertFalse(self.user.user_permissions.exists())

    def test_privilege_and_csrf_guards(self):
        self.user.is_staff = True
        self.user.save()
        self.client.force_login(self.user)
        for endpoint in ("manage", "subjects", "inspect"):
            self.assertEqual(
                self.client.get(reverse("admin:grafana_connector_" + endpoint)).status_code, 403
            )
        self.assertEqual(
            self.client.post(reverse("admin:grafana_connector_synchronize")).status_code, 403
        )
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.user.user_permissions.add(Permission.objects.get(codename="manage_access"))
        self.assertEqual(self.client.get(self.url).status_code, 200)
        secure = Client(enforce_csrf_checks=True)
        secure.force_login(self.admin)
        self.assertEqual(secure.post(self.url, {}).status_code, 403)
        self.assertEqual(
            self.client.get(reverse("admin:grafana_connector_synchronize")).status_code, 405
        )

    def test_regular_profile_and_state_are_preserved(self):
        Grant.objects.create(profile=self.profile, uid="a", kind="dashboard", level="View")
        self.fresh().profile.state.permissions.add(self.profile.permission_id)
        self.assign(self.user_key, {"dashboard:a": "Edit"})
        self.assign(self.user_key, {"dashboard:a": ""})
        self.assertTrue(self.fresh().has_perm(self.profile.perm_name))
        page = self.client.get(self.url, {"subject": self.user_key})
        self.assertContains(page, "Logistics")

    def test_autorules_are_protected_in_admin(self):
        self.assign(self.group_key, {"dashboard:a": "View"})
        grant = Grant.objects.get()
        for model, pk in [("profile", grant.profile_id), ("grant", grant.pk)]:
            url = reverse("admin:grafana_connector_" + model + "_change", args=[pk])
            self.assertEqual(self.client.get(url).status_code, 200)
            self.assertEqual(self.client.post(url, {"enabled": ""}).status_code, 403)
        with patch("grafana_connector.admin.Grafana") as api:
            api.return_value.catalog.return_value = [("dashboard", "b", "Finances")]
            self.client.post(
                reverse("admin:grafana_connector_grant_add"),
                {
                    "profile": grant.profile_id,
                    "resource": "dashboard:b",
                    "level": "View",
                    "enabled": "on",
                },
            )
        self.assertFalse(Grant.objects.filter(uid="b").exists())

    def test_outage_and_details(self):
        self.remote.request.side_effect = [
            [{"permissionName": "View", "role": "Viewer", "userEmail": "private"}],
            {
                "dashboard": {
                    "panels": [
                        {"datasource": {"uid": "source", "type": "mysql"}, "rawSql": "private"}
                    ]
                }
            },
        ]
        result = self.client.get(
            reverse("admin:grafana_connector_inspect"), {"resource": "dashboard:a"}
        )
        self.assertContains(result, "mysql")
        self.assertNotContains(result, "private")
        self.remote.resources.side_effect = GrafanaError("offline")
        self.assertContains(self.client.get(self.url), "Cannot load Grafana")
        self.assertEqual(
            self.client.post(self.url, {"subject": self.group_key, "service": "on"}).status_code,
            403,
        )
        self.assertFalse(self.group.permissions.exists())

    def test_sources_nested_panels(self):
        found = set()
        find_sources(
            {
                "panels": [
                    {"panels": [{"targets": [{"datasource": {"uid": "foo", "type": "mysql"}}]}]}
                ]
            },
            found,
        )
        self.assertEqual(found, {"mysql · foo"})

    def test_paginated_catalog_and_org_guard(self):
        api = Grafana()
        with patch.object(
            api,
            "request",
            side_effect=[
                {"id": 1},
                [],
                [{"uid": str(i), "title": str(i)} for i in range(500)],
                [{"uid": "more", "title": "more"}],
            ],
        ):
            self.assertEqual(len(access.catalog(api)), 501)
        with (
            patch.object(
                api,
                "request",
                side_effect=[{"id": 1}, [], [{"uid": "other", "title": "Other", "orgId": 8}]],
            ),
            self.assertRaises(GrafanaError),
        ):
            access.catalog(api)
