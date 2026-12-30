from allianceauth.authentication.models import UserProfile
from allianceauth.eveonline.models import EveCharacter
from django.contrib.auth.models import Permission, User
from django.test import TestCase

from grafana_connector.models import Profile


class PilotTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username="Test Pilot", email="pilot@example.org")
        main = EveCharacter.objects.create(character_name="Test Pilot", character_id=10001)
        UserProfile.objects.filter(user=cls.user).update(main_character=main)
        cls.access = Permission.objects.get(codename="access_grafana")
        cls.profile = Profile.objects.create(name="Logistics")

    def fresh(self):
        return User.objects.get(pk=self.user.pk)
