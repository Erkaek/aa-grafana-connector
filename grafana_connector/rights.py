"""Explicit Alliance Auth grants. Administrative privileges never imply membership."""

from collections import defaultdict

from django.contrib.auth.models import Permission, User
from django.utils.translation import gettext as _


def service_id():
    return Permission.objects.get(
        content_type__app_label="grafana_connector", codename="access_grafana"
    ).pk


def eligible(user):
    return bool(
        user
        and user.is_active
        and getattr(getattr(user, "profile", None), "main_character_id", None)
    )


def assignments(user_ids):
    """Read only the connector's native assignments, with attribution, in three queries."""
    result = defaultdict(lambda: defaultdict(dict))
    qs = User.objects.filter(pk__in=user_ids)
    for path, prefix, label in [
        ("user_permissions", "user", _("Member")),
        ("groups__permissions", "group", _("Group")),
        ("profile__state__permissions", "state", _("State")),
    ]:
        owner = path.rpartition("__")[0]
        columns = [owner + "__pk", owner + "__name"] if owner else ["pk", "username"]
        for uid, permission, pk, name in qs.filter(
            **{path + "__content_type__app_label": "grafana_connector"}
        ).values_list("pk", path + "__pk", *columns):
            result[uid][permission][f"{prefix}:{pk}"] = f"{label} · {name}"
    return result


def for_user(user):
    return set(assignments([user.pk])[user.pk]) if eligible(user) else set()
