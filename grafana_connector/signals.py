from allianceauth.authentication.models import State
from django.contrib.auth.models import Group, User
from django.db.models.signals import m2m_changed, post_save
from django.dispatch import receiver

from .models import Account, Grant, Profile
from .tasks import schedule


@receiver(m2m_changed, sender=Group.permissions.through)
@receiver(m2m_changed, sender=State.permissions.through)
@receiver(m2m_changed, sender=User.user_permissions.through)
def permissions_changed(sender, action, **kwargs):
    if action.startswith("post_"):
        schedule()


@receiver(post_save, sender=Profile)
@receiver(post_save, sender=Grant)
@receiver(post_save, sender=Account)
def mapping_changed(sender, raw, **kwargs):
    if not raw:
        schedule()
