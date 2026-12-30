"""Translate a resource assignment to an ordinary AA permission.

Direct rules belong to a resource, never to a user or group. The Django auth
tables remain the only record of who holds each permission.
"""

from collections import defaultdict
from hashlib import sha256

from allianceauth.authentication.models import State
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth.models import Group, Permission, User
from django.contrib.contenttypes.models import ContentType
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.utils.translation import gettext as _

from . import conf
from .models import Grant, Profile
from .tasks import schedule

LEVELS = ("", "View", "Edit")
SALT = "grafana_connector.access.v1"


def manager(user):
    return user.is_active and user.is_staff and user.has_perm("grafana_connector.manage_access")


def base_permission():
    return Permission.objects.get(
        content_type__app_label="grafana_connector", codename="access_grafana"
    )


def subject_for(key, *, lock=False):
    kind, sep, pk = key.partition(":")
    if kind not in ("group", "user") or not sep or not pk.isdecimal() or len(pk) > 10:
        raise PermissionDenied
    qs = Group.objects.all() if kind == "group" else User.objects.all()
    if lock:
        qs = qs.select_for_update()
    return get_object_or_404(qs, pk=int(pk))


def subject_label(obj):
    if isinstance(obj, Group):
        return obj.name
    main = getattr(getattr(obj, "profile", None), "main_character", None)
    if main and main.character_name != obj.username:
        return f"{main.character_name} ({obj.username})"
    return obj.username


def search_subjects(kind, phrase, offset=0):
    if kind == "group":
        qs = (
            Group.objects.filter(name__icontains=phrase)
            .annotate(size=Count("user"))
            .order_by("name")
        )
    elif kind == "user":
        qs = (
            User.objects.select_related("profile__main_character")
            .filter(
                Q(username__icontains=phrase)
                | Q(profile__main_character__character_name__icontains=phrase)
            )
            .order_by("username")
        )
    else:
        raise PermissionDenied
    return [
        {
            "key": f"{kind}:{obj.pk}",
            "label": subject_label(obj),
            "members": getattr(obj, "size", None),
            "active": getattr(obj, "is_active", True),
        }
        for obj in qs[offset : offset + 61]
    ]


def relation(subject):
    return subject.permissions if isinstance(subject, Group) else subject.user_permissions


def membership(subject):
    return set(
        relation(subject)
        .filter(content_type__app_label="grafana_connector")
        .values_list("pk", flat=True)
    )


def identifier(key, level):
    return sha256(f"{key}:{level}".encode()).hexdigest()


def direct_rules():
    result = {}
    for profile in (
        Profile.objects.filter(direct_key__isnull=False)
        .prefetch_related("grants")
        .select_related("permission")
    ):
        grants = list(profile.grants.all())
        if len(grants) != 1 or not profile.enabled or not grants[0].enabled:
            raise ValidationError(_("A managed rule has been modified outside the access page."))
        grant = grants[0]
        key = f"{grant.kind}:{grant.uid}"
        if (
            profile.direct_key != identifier(key, grant.level)
            or profile.permission.codename != profile.perm_name.split(".")[1]
        ):
            raise ValidationError(_("The managed permission no longer matches its resource."))
        result[key, grant.level] = profile.permission_id
    return result


def ensure_permission(item, level):
    digest = identifier(item["key"], level)
    label = f"{item['title'][:66]} · {level} · {digest[:10]}"
    profile, created = Profile.objects.get_or_create(direct_key=digest, defaults={"name": label})
    if created:
        Grant.objects.create(profile=profile, kind=item["kind"], uid=item["uid"], level=level)
    return profile.permission_id


def catalog(api):
    base = conf.base_url()
    entries = {item["key"]: item for item in api.resources()}
    for item in entries.values():
        parents = []
        uid = item["parent"]
        while uid:
            key = f"folder:{uid}"
            if key in parents or key == item["key"]:
                raise ValidationError(_("Circular folder hierarchy."))
            parents.append(key)
            uid = entries.get(key, {}).get("parent")
        item["ancestors"] = parents
        item["path"] = (
            " / ".join(entries[k]["title"] for k in reversed(parents) if k in entries)
            or item["parent_title"]
        )
        url = "/d/" if item["kind"] == "dashboard" else "/dashboards/f/"
        item["url"] = f"{base}{url}{item['uid']}?orgId={api.org}"
    return dict(
        sorted(
            entries.items(),
            key=lambda pair: (
                (pair[1]["path"] + "/" + pair[1]["title"]).strip("/").casefold(),
                pair[1]["kind"] != "folder",
                pair[1]["title"].casefold(),
                pair[0],
            ),
        )
    )


def sources(subject=None):
    """Native direct, group and state assignments, with their provenance."""
    by_perm = defaultdict(list)
    filters = {"permissions__content_type__app_label": "grafana_connector"}
    u = User.objects.all()
    g = Group.objects.all()
    states = State.objects.all()
    if isinstance(subject, Group):
        g = g.filter(pk=subject.pk)
        states = states.none()
        u = u.none()
    elif subject:
        u = u.filter(pk=subject.pk)
        g = subject.groups.all()
        states = states.filter(pk=getattr(getattr(subject, "profile", None), "state_id", None))
    for obj in g.filter(**filters).values_list("permissions__pk", "name", "pk"):
        by_perm[obj[0]].append(("group", obj[1], f"group:{obj[2]}"))
    for perm, name, pk in u.filter(
        user_permissions__content_type__app_label="grafana_connector"
    ).values_list("user_permissions__pk", "username", "pk"):
        by_perm[perm].append(("user", name, f"user:{pk}"))
    for perm, name in states.filter(**filters).values_list("permissions__pk", "name"):
        by_perm[perm].append(("state", name, ""))
    return by_perm


def summarize(entries, subject=None):
    owners = sources(subject)
    direct = membership(subject) if subject else set()
    mapping = defaultdict(list)
    for grant in Grant.objects.filter(enabled=True, profile__enabled=True).select_related(
        "profile"
    ):
        key = f"{grant.kind}:{grant.uid}"
        profile = grant.profile
        if getattr(subject, "is_superuser", False):
            mapping[key].append(
                {
                    "subject": "",
                    "kind": "admin",
                    "name": _("AA superuser"),
                    "level": grant.level,
                    "profile": "" if profile.direct_key else profile.name,
                }
            )
        for kind, name, obj_key in owners[profile.permission_id]:
            mapping[key].append(
                {
                    "subject": obj_key,
                    "kind": kind,
                    "name": name,
                    "level": grant.level,
                    "profile": "" if profile.direct_key else profile.name,
                }
            )
    for key, item in entries.items():
        item["owners"] = []
        item["effective"] = ""
        item["direct"] = ""
        for source in [key, *item["ancestors"]]:
            for row in mapping[source]:
                direct_here = (
                    subject
                    and not row["profile"]
                    and source == key
                    and row["subject"]
                    == ("group:" if isinstance(subject, Group) else "user:") + str(subject.pk)
                )
                if direct_here:
                    item["direct"] = max((row["level"], item["direct"]), key=LEVELS.index)
                else:
                    item["owners"].append(
                        {
                            **row,
                            "via": entries.get(source, {}).get("title", "")
                            if source != key
                            else "",
                        }
                    )
                item["effective"] = max((row["level"], item["effective"]), key=LEVELS.index)
    base = base_permission()
    return {
        "service": base.pk in direct,
        "service_sources": owners[base.pk],
        "superuser": bool(getattr(subject, "is_superuser", False)),
    }


def stamp(actor, key, subject, entries):
    """Detect another admin changing the selected principal or moving a folder."""
    state = (
        actor.pk,
        key,
        sorted(membership(subject)),
        sorted((k, r["parent"], r["title"]) for k, r in entries.items()),
    )
    return sha256(repr(state).encode()).hexdigest()


def issue(actor, key, subject, entries):
    return signing.dumps(stamp(actor, key, subject, entries), salt=SALT)


@transaction.atomic
def assign(actor, key, entries, changes, service, token):
    if not manager(actor):
        raise PermissionDenied
    subject = subject_for(key, lock=True)
    if getattr(subject, "is_superuser", False):
        raise ValidationError(_("Superusers already have every permission."))
    try:
        version = signing.loads(token, salt=SALT, max_age=1800)
    except signing.BadSignature:
        version = None
    if version != stamp(actor, key, subject, entries):
        raise ValidationError(_("The selection changed or expired. Reload and review it."))
    if not changes and service is None:
        raise ValidationError(_("Select at least one change."))
    if any(k not in entries or v not in LEVELS for k, v in changes.items()):
        raise ValidationError(_("Unknown resource or access level."))
    rules = direct_rules()
    current = membership(subject)
    add, remove = set(), set()
    log = []
    for resource, level in changes.items():
        prior = {v for (k, v), pk in rules.items() if k == resource and pk in current}
        if prior == ({level} if level else set()):
            continue
        remove.update(rules[resource, v] for v in prior)
        if level:
            add.add(rules.get((resource, level)) or ensure_permission(entries[resource], level))
        log.append(
            f"{entries[resource]['title']} [{resource}] {','.join(sorted(prior)) or '—'} → {level or '—'}"
        )
    base = base_permission()
    if service is not None and (base.pk in current) != service:
        (add if service else remove).add(base.pk)
        log.append("Grafana " + ("+" if service else "−"))
    if not log:
        return 0
    rel = relation(subject)
    if remove - add:
        rel.remove(*(remove - add))
    if add - current:
        rel.add(*(add - current))
    LogEntry.objects.log_actions(
        user_id=actor.pk,
        queryset=[subject],
        action_flag=CHANGE,
        change_message="Grafana Connector · " + " | ".join(log),
    )
    schedule()
    return len(log)


def history():
    return (
        LogEntry.objects.filter(
            content_type__in=ContentType.objects.get_for_models(Group, User).values(),
            change_message__startswith="Grafana Connector · ",
        )
        .select_related("user")
        .order_by("-action_time")[:25]
    )
