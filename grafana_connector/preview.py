"""Compute proposed AA assignments and managed Grafana access without writing."""

import json
from collections import defaultdict
from hashlib import sha256

from django.contrib.auth.models import Group, User
from django.core import signing
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

from . import access, conf, rights
from .models import Grant


def fingerprint(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def signed(actor, purpose, value):
    return signing.dumps([actor.pk, fingerprint(value)], salt="grafana_connector." + purpose)


def verify(actor, purpose, value, token):
    try:
        if signing.loads(token, salt="grafana_connector." + purpose, max_age=300) == [
            actor.pk,
            fingerprint(value),
        ]:
            return
    except signing.BadSignature:
        pass
    raise ValidationError(_("The preview changed or expired. Review the changes again."))


def label(item):
    return " / ".join(filter(None, (item["path"], item["title"])))


def level_name(level):
    return {
        "": _("No access"),
        "View": _("Read only"),
        "Edit": _("Can edit"),
        "Admin": _("Administrator"),
    }[level]


def effective(entries, rules):
    """Expand enabled grants to descendants, preserving each contributing path."""
    result = {}
    for key, entry in entries.items():
        paths = []
        for source in (key, *entry["ancestors"]):
            for level, via in rules.get(source, ()):
                if source != key:
                    via += " / " + entries.get(source, {}).get("title", source)
                paths.append((level, via))
        if paths:
            result[key] = (
                max((level for level, _via in paths), key=access.LEVELS.index),
                sorted(set(paths)),
            )
    return result


def compare(entries, old, new):
    for key in entries:
        before, previous = old.get(key, ("", []))
        after, paths = new.get(key, ("", []))
        if (before, previous) != (after, paths):
            yield {
                "resource": label(entries[key]),
                "before": level_name(before),
                "after": level_name(after),
                "kept": before == after,
                "paths": [f"{name} ({level_name(level)})" for level, name in paths],
            }


def proposed(subject, key, entries, changes, service):
    group = isinstance(subject, Group)
    members = list(
        (subject.user_set.all() if group else User.objects.filter(pk=subject.pk))
        .select_related("profile__main_character", "grafana_account")
        .order_by("username", "pk")
    )
    permissions = rights.assignments([u.pk for u in members])
    base = rights.service_id()
    access.direct_rules()  # Reject inconsistent generated profiles before simulating.
    grants = list(
        Grant.objects.filter(enabled=True, profile__enabled=True).select_related("profile")
    )
    selected = (
        (_("Group") if group else _("Member"))
        + " · "
        + (subject.name if group else subject.username)
    )
    rows = []
    for user in members:
        assigned = permissions[user.pk]
        account = getattr(user, "grafana_account", None)
        prior_service = assigned.get(base, {})
        future_service = dict(prior_service)
        if service is True:
            future_service[key] = selected
        elif service is False:
            future_service.pop(key, None)
        eligible = rights.eligible(user)
        before, after = defaultdict(list), defaultdict(list)
        for grant in grants:
            resource = f"{grant.kind}:{grant.uid}"
            profile = grant.profile
            for source, name in assigned.get(profile.permission_id, {}).items():
                description = name if profile.direct_key else f"{name} / {profile.name}"
                before[resource].append((grant.level, description))
                if source == key and resource in changes and profile.direct_key:
                    continue
                after[resource].append((grant.level, description))
        for resource, level in changes.items():
            if level:
                after[resource].append((level, selected))
        old = effective(entries, before) if eligible and prior_service else {}
        new = effective(entries, after) if eligible and future_service else {}
        if not eligible:
            status = _("Inactive or no main character")
        elif not future_service:
            status = _("Sign-in unavailable")
        elif not account or not account.enabled or not account.grafana_id:
            status = _("Waiting for connection or verification")
        else:
            status = _("Linked account")
        rows.append(
            {
                "id": user.pk,
                "name": access.subject_label(user),
                "status": status,
                "signin_before": bool(eligible and prior_service),
                "signin_after": bool(eligible and future_service),
                "via": sorted(future_service.values()),
                "changes": list(compare(entries, old, new)),
            }
        )
    return rows


def selection(key, subject, entries, changes, service):
    rows = proposed(subject, key, entries, changes, service)
    return {
        "subject": key,
        "changes": changes,
        "service": service,
        "members": rows,
        "enabled": conf.enabled(),
        "revision": str(getattr(conf.current_server(), "revision", "")),
    }


def check_selection(actor, key, subject, entries, changes, service, token):
    verify(actor, "selection", selection(key, subject, entries, changes, service), token)


def managed_changes(entries, accounts, teams):
    """Compare actual and proposed team access, including overlap between profiles."""
    before, after = defaultdict(lambda: defaultdict(list)), defaultdict(lambda: defaultdict(list))
    for name, current, desired, levels, paths in teams:
        for resource, old, new in levels:
            if old:
                for uid in current:
                    before[uid][resource].append((old, paths.get(uid, name)))
            if new:
                for uid in desired:
                    after[uid][resource].append((new, paths[uid]))
    for uid in sorted(set(before) | set(after)):
        changes = list(
            compare(entries, effective(entries, before[uid]), effective(entries, after[uid]))
        )
        if changes:
            yield {"id": uid, "name": accounts.get(uid) or f"Grafana #{uid}", "changes": changes}
