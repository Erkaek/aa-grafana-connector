"""Member data requests use the same AA grants and verified Grafana team membership."""

from urllib.parse import urlencode

from django.contrib import admin, messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST

from . import access, conf, panels, rights
from .client import Grafana, GrafanaError
from .models import Account, Grant
from .server import (
    current_locked,
    reader_client,
    reader_permissions_valid,
    record,
    require_superuser,
)
from .sync import verified

FAILED = (
    GrafanaError,
    ImproperlyConfigured,
    KeyError,
    AttributeError,
    TypeError,
    ValueError,
    ValidationError,
)


@transaction.atomic
def approve(actor, data, uid, available):
    require_superuser(actor)
    server = current_locked(data.get("revision"))
    if not server or not server.reader or not server.active or not server.sync:
        raise PermissionDenied
    selected = {}
    for key in data.getlist("allow"):
        if key not in available or data.getlist("digest_" + key) != [available[key]["digest"]]:
            raise ValidationError(_("The panel has changed. Check its queries again."))
        selected[key] = available[key]["digest"]
    if selected:
        server.approvals[uid] = selected
    else:
        server.approvals.pop(uid, None)
    record(actor, server, f"Grafana · {uid} · {len(selected)} panels")


@never_cache
@login_required
@require_http_methods(["GET", "POST"])
def review(request):
    require_superuser(request.user)
    site = conf.current_server()
    ready = bool(site and site.sync and site.reader)
    data = request.POST if request.method == "POST" else request.GET
    uid = data.get("uid", "")
    ctx = {
        **admin.site.each_context(request),
        "title": _("Data sources"),
        "tab": "review",
        "can_setup": True,
        "offline": not site,
        "stored": site,
        "ready": ready,
        "uid": uid,
    }
    if not ready and request.method == "POST":
        raise PermissionDenied
    if not site:
        return render(request, "grafana_connector/review.html", ctx)
    try:
        api = Grafana()
        entries = access.catalog(api)
        boards = [i for i in entries.values() if i["kind"] == "dashboard"]
        ctx["boards"] = boards
        if uid or request.method == "POST":
            board = entries.get("dashboard:" + uid)
            if not board:
                raise PermissionDenied
            items, details = panels.review(api, uid, site.approvals)
            if request.method == "POST":
                approve(request.user, data, uid, items)
                messages.success(
                    request, _("Panel selection saved. Access follows dashboard assignments.")
                )
                return redirect(
                    reverse("admin:grafana_connector_review") + "?" + urlencode({"uid": uid})
                )
            ctx.update(board=board, panels=list(items.values()), **details)
    except FAILED:
        ctx["error"] = _("Cannot verify the latest panel definitions. Reload before saving.")
    return render(request, "grafana_connector/review.html", ctx)


@never_cache
@login_required
@require_POST
def test_panel(request):
    """Run exactly one approved plan and return only column names and row counts."""
    require_superuser(request.user)
    site = conf.current_server()
    uid, key = request.POST.get("uid", ""), request.POST.get("panel", "")
    if not (
        site
        and site.sync
        and site.reader
        and str(site.revision) == request.POST.get("revision")
        and site.approvals.get(uid, {}).get(key)
    ):
        raise PermissionDenied
    try:
        api = Grafana()
        api.check_org()
        items, _skipped = panels.fetch(api, uid)
        if key not in items or items[key]["digest"] != site.approvals[uid][key]:
            raise PermissionDenied
        payload = items[key]["payload"]
        reader = reader_client(site)
        reader.check_org()
        if not reader_permissions_valid(reader.request("GET", "access-control/user/permissions")):
            raise GrafanaError("Reader permissions changed")
        if getattr(conf.current_server(), "revision", None) != site.revision:
            raise PermissionDenied
        results = panels.frames(reader.request("POST", "ds/query", json=payload), payload)[
            "results"
        ]
        frames = [frame for result in results.values() for frame in result["frames"]]
        columns = sorted({field["name"] for frame in frames for field in frame["schema"]["fields"]})
        count = sum(len(frame["data"]["values"][0]) for frame in frames)
        return JsonResponse({"rows": count, "columns": columns})
    except (*FAILED, OverflowError, RecursionError):
        return JsonResponse(
            {"error": _("Test failed. Check the reader, source and query.")}, status=502
        )


def allowed_board(user, uid, api):
    explicit = rights.for_user(user)
    if rights.service_id() not in explicit:
        raise PermissionDenied
    account = Account.objects.filter(user=user, enabled=True, grafana_id__isnull=False).first()
    if not account:
        raise PermissionDenied
    board = access.catalog(api).get("dashboard:" + uid)
    if not board:
        raise PermissionDenied
    keys = {board["key"], *board["ancestors"]}
    possible = [
        g
        for g in Grant.objects.filter(
            enabled=True, profile__enabled=True, profile__team_id__isnull=False
        ).select_related("profile")
        if f"{g.kind}:{g.uid}" in keys and g.profile.permission_id in explicit
    ]
    if not possible or not verified(account, api.users().get(account.login)):
        raise PermissionDenied
    for grant in possible:
        team = grant.profile
        if account.grafana_id in api.members(team) and api.level(grant, team.team_id) in (
            "View",
            "Edit",
        ):
            return board
    raise PermissionDenied
