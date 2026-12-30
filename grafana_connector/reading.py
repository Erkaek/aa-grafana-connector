"""Member data requests use the same AA grants and verified Grafana team membership."""

from urllib.parse import urlencode

from allianceauth.impersonate.decorators import not_while_impersonating
from django.contrib import admin, messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from . import access, conf, panels
from .client import Grafana, GrafanaError
from .models import Account, Grant
from .server import current_locked, reader_client, record, require_superuser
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
    if not ready:
        if request.method == "POST":
            raise PermissionDenied
        return render(request, "grafana_connector/review.html", ctx)
    try:
        api = Grafana()
        entries = access.catalog(api)
        boards = [i for i in entries.values() if i["kind"] == "dashboard"]
        for item in boards:
            item["approved"] = len(site.approvals.get(item["uid"], {}))
        ctx["boards"] = boards
        if uid or request.method == "POST":
            board = entries.get("dashboard:" + uid)
            if not board:
                raise PermissionDenied
            items, skipped = panels.fetch(api, uid)
            if request.method == "POST":
                approve(request.user, data, uid, items)
                messages.success(
                    request, _("Panel selection saved. Access follows dashboard assignments.")
                )
                return redirect(
                    reverse("admin:grafana_connector_review") + "?" + urlencode({"uid": uid})
                )
            for key, row in items.items():
                previous = site.approvals.get(uid, {}).get(key)
                row["approved"] = previous == row["digest"]
                row["changed"] = bool(previous and not row["approved"])
            ctx.update(board=board, panels=list(items.values()), skipped=skipped)
    except FAILED:
        ctx["error"] = _("Cannot verify the latest panel definitions. Reload before saving.")
    return render(request, "grafana_connector/review.html", ctx)


def allowed_board(user, uid, api):
    if not conf.allowed(user):
        raise PermissionDenied
    account = Account.objects.filter(user=user, enabled=True, grafana_id__isnull=False).first()
    if not account:
        raise PermissionDenied
    board = access.catalog(api).get("dashboard:" + uid)
    if not board:
        raise PermissionDenied
    # Ask the native AA permission backend, including state and group inheritance.
    keys = {board["key"], *board["ancestors"]}
    possible = [
        g
        for g in Grant.objects.filter(
            enabled=True, profile__enabled=True, profile__team_id__isnull=False
        ).select_related("profile")
        if f"{g.kind}:{g.uid}" in keys and user.has_perm(g.profile.perm_name)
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


@never_cache
@login_required
@not_while_impersonating
@require_http_methods(["GET", "POST"])
def results(request, uid):
    site = conf.current_server()
    if not site or not site.sync or not site.reader or not site.approvals.get(uid):
        raise PermissionDenied
    if request.GET or (
        request.method == "POST"
        and (
            set(request.POST) - {"csrfmiddlewaretoken", "panel"}
            or len(request.POST.getlist("panel")) != 1
        )
    ):
        raise PermissionDenied
    ctx = {}
    try:
        api = Grafana()
        board = allowed_board(request.user, uid, api)
        items, _skipped = panels.fetch(api, uid)
        saved = site.approvals[uid]
        available = {k: v for k, v in items.items() if saved.get(k) == v["digest"]}
        ctx.update(
            board=board, panels=list(available.values()), changed=len(available) != len(saved)
        )
        if request.method == "POST":
            key = request.POST["panel"]
            if key not in available:
                raise PermissionDenied
            if not cache.add(
                f"grafana_connector:reader:{request.user.pk}:{uid}:{key}", 1, timeout=5
            ):
                ctx["error"] = _("Wait a few seconds before refreshing this panel.")
                return render(request, "grafana_connector/results.html", ctx, status=429)
            chosen = available[key]
            reader = reader_client(site)
            reader.check_org()
            if site.revision != getattr(conf.current_server(), "revision", None):
                raise PermissionDenied
            response = reader.request("POST", "ds/query", json=chosen["payload"])
            ctx.update(selected=chosen, frames=panels.frames(response, chosen["payload"]))
    except FAILED:
        ctx["error"] = _("Cannot verify access or load this panel. Try again later.")
        return render(request, "grafana_connector/results.html", ctx, status=503)
    return render(request, "grafana_connector/results.html", ctx)
