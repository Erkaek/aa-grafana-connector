"""Read-only comparison with Grafana. Observations never authorize a request."""

from collections import Counter, defaultdict

import requests
from django.contrib import admin
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET

from . import access, conf, panels, preview, rights
from .client import Grafana, GrafanaError
from .models import Account, Grant, Profile
from .portal import managers_only
from .reading import FAILED
from .sync import identity_matches

LEVELS = (*access.LEVELS, "Admin")


def source_rights(document):
    """Keep only source actions and scopes. Reject unrecognized response shapes."""
    if isinstance(document, dict):
        if not document or not all(isinstance(scopes, list) for scopes in document.values()):
            raise ValueError
        pairs = [
            (action, scope) for action, scopes in document.items() for scope in (scopes or [""])
        ]
    elif isinstance(document, list) and document:
        pairs = [(row["action"], row["scope"]) for row in document]
    else:
        raise ValueError
    found = set()
    for action, scope in pairs:
        if not isinstance(action, str) or not isinstance(scope, str):
            raise ValueError
        if action.startswith(("datasources:", "datasources.")) or action in ("*", "datasources:*"):
            found.add((action, scope or "*"))
    return sorted(found)


def observation_key(site, account):
    return f"grafana_connector:audit:{site.revision}:{account.user_id}:{account.identity}:{account.grafana_id}"


def observe(client, site, account):
    """Use only the already verified session. Keep no credential, query or result."""
    key = observation_key(site, account)
    try:
        if not cache.add(key + ":refresh", 1, timeout=60):
            return
        response = client.get(
            conf.base_url(api=True) + "/api/access-control/user/permissions",
            allow_redirects=False,
            timeout=(1, 2),
        )
        if response.status_code == 200:
            snapshot = {"at": timezone.now(), "rights": source_rights(response.json())}
            cache.set(key, snapshot, timeout=300)
    except (*FAILED, requests.RequestException, OSError):
        # A diagnostic outage must not change authorization or affect approved queries.
        return


def sources(api, site, account):
    try:
        document = api.request("GET", f"access-control/users/{account.grafana_id}/permissions")
        return {"live": True, "at": timezone.now(), "rights": source_rights(document)}
    except FAILED:
        return cache.get(observation_key(site, account)) if site else None


def approved_sources(api, site, uid):
    """Show only names, source identifiers and current approval counts to managers."""
    if not (site and site.sync and site.reader and site.approvals.get(uid)):
        return []
    try:
        items, _details = panels.review(api, uid, site.approvals)
    except FAILED:
        return None
    counts = Counter(
        (item["source"]["type"], item["source"]["uid"])
        for item in items.values()
        if item["approved"]
    )
    return [(kind, source, count) for (kind, source), count in sorted(counts.items())]


def inspect_member(api, account, site):
    entries = access.catalog(api)
    remote = api.users().get(account.login)
    if not account.grafana_id or not identity_matches(account, remote):
        raise GrafanaError("Unverified identity")
    role = remote["role"]
    if role not in ("None", "Viewer", "Editor", "Admin"):
        raise GrafanaError("Unknown role")
    uid = account.grafana_id
    source_check = sources(api, site, account)
    access.summarize(entries, account.user)
    explicit = rights.for_user(account.user)
    eligible = account.enabled and rights.service_id() in explicit
    managed = {
        (f"{g.kind}:{g.uid}", g.profile.team_id): (
            g.profile.team_name,
            g.level,
            g.profile.permission_id,
        )
        for g in Grant.objects.filter(
            enabled=True, profile__enabled=True, profile__team_id__isnull=False
        ).select_related("profile")
    }
    groups = {}
    teams = {p.team_id: p for p in Profile.objects.filter(team_id__isnull=False)}
    observed = defaultdict(list)
    unavailable = set()
    for key, item in entries.items():
        prefix = "dashboards/uid" if item["kind"] == "dashboard" else "folders"
        try:
            rows = api.request("GET", f"{prefix}/{item['uid']}/permissions")
            if not isinstance(rows, list):
                raise ValueError
            for row in rows:
                team = row.get("teamId")
                level = row["permissionName"]
                if level not in LEVELS[1:]:
                    raise ValueError
                extra = True
                if row.get("userId") == uid:
                    name = _("Direct Grafana permission")
                elif team:
                    if team in teams and team not in groups:
                        groups[team] = api.members(teams[team])
                    if team not in groups:
                        members = api.request("GET", f"teams/{int(team)}/members")
                        if not isinstance(members, list) or any(
                            m.get("orgId") != api.org or m.get("teamId") != team for m in members
                        ):
                            raise GrafanaError("Cannot verify team")
                        groups[team] = {m["userId"] for m in members}
                    if uid not in groups[team]:
                        continue
                    name = row.get("team") or f"#{team}"
                    rule = managed.get((key, team))
                    extra = not (
                        eligible and rule and rule[:2] == (name, level) and rule[2] in explicit
                    )
                    if (
                        row.get("inherited")
                        and all(parent in entries for parent in item["ancestors"])
                        and item["ancestors"]
                    ):
                        # Parent ACLs are read separately and expanded below.
                        continue
                elif row.get("role") and (
                    row["role"] == role or (role == "Editor" and row["role"] == "Viewer")
                ):
                    name = role
                else:
                    continue
                observed[key].append((level, name, extra))
        except FAILED:
            unavailable.add(key)
    results = []
    for key, item in entries.items():
        expected = item["effective"] if eligible else ""
        keys = [key, *item["ancestors"]]
        incomplete = any(source in unavailable or source not in entries for source in keys)
        paths = [
            (level, name if source == key else name + " / " + entries[source]["title"], extra)
            for source in keys
            if source in entries
            for level, name, extra in observed[source]
        ]
        if role == "Admin":
            paths.append(("Admin", role, True))
        actual = max((p[0] for p in paths), default="", key=LEVELS.index)
        if expected or actual or incomplete:
            protected = []
            if (
                item["kind"] == "dashboard"
                and expected
                and role == "None"
                and any(not extra for _level, _name, extra in paths)
            ):
                protected = approved_sources(api, site, item["uid"])
            results.append(
                {
                    "name": preview.label(item),
                    "protected": protected,
                    "unverified_panels": protected is None,
                    "expected": preview.level_name(expected),
                    "actual": preview.level_name(actual)
                    if actual or not incomplete
                    else _("Unknown"),
                    "other": sorted(
                        {
                            f"{name} · {preview.level_name(level)}"
                            for level, name, extra in paths
                            if extra
                        }
                    ),
                    "incomplete": incomplete,
                    "different": actual != expected,
                }
            )
    return {
        "role": role,
        "sources": source_check,
        "rows": results,
        "eligible": eligible,
        "broad": role != "None",
        "incomplete": bool(unavailable) or any(r["incomplete"] for r in results),
    }


@managers_only
@require_GET
def member(request, user_id):
    if conf.offline():
        raise PermissionDenied
    ctx = {
        **admin.site.each_context(request),
        "tab": "audit",
        "title": _("Check member access"),
        "can_setup": bool(conf.configured_site()),
        "user_id": user_id,
    }
    account = (
        Account.objects.select_related("user__profile__main_character")
        .filter(user_id=user_id)
        .first()
    )
    if not account or not account.grafana_id:
        ctx["error"] = _("No verified Grafana account yet.")
    else:
        ctx["member"] = access.subject_label(account.user)
        try:
            ctx.update(inspect_member(Grafana(), account, conf.current_server()))
        except FAILED:
            ctx["error"] = _(
                "Cannot verify the organization, account or catalog. No conclusion is possible."
            )
    return render(request, "grafana_connector/audit.html", ctx)
