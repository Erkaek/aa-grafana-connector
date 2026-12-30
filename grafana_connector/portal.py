from functools import wraps
from urllib.parse import urlencode

from django.contrib import admin, messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.db import IntegrityError
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from . import access, conf, preview
from .client import Grafana, GrafanaError
from .models import Account
from .sync import STATUS_KEY, reconcile


def managers_only(view):
    @never_cache
    @login_required
    @wraps(view)
    def protected(request, *args, **kwargs):
        if not access.manager(request.user):
            raise PermissionDenied
        return view(request, *args, **kwargs)

    return protected


@managers_only
@require_GET
def subjects(request):
    start = request.GET.get("offset", "0")
    if not start.isdecimal() or len(start) > 7:
        raise PermissionDenied
    found = access.search_subjects(
        request.GET.get("kind", "group"), request.GET.get("q", "").strip()[:150], int(start)
    )
    return JsonResponse({"items": found[:60], "more": len(found) > 60})


def live_catalog():
    if conf.offline():
        return {}, None
    try:
        return access.catalog(Grafana()), None
    except (GrafanaError, ImproperlyConfigured, ValidationError, KeyError, TypeError):
        return {}, _(
            "Cannot load Grafana. No changes were saved. Check the URL, token and organization."
        )


@never_cache
@login_required
@require_GET
def home(request):
    manager = access.manager(request.user)
    if not manager and not (conf.enabled() and conf.allowed(request.user)):
        raise PermissionDenied
    entries, error = live_catalog()
    access.summarize(entries, request.user)
    visible = (
        [row for row in entries.values() if row["effective"]]
        if conf.enabled() and conf.allowed(request.user)
        else []
    )
    return render(
        request,
        "grafana_connector/home.html",
        {
            "manager": manager,
            "offline": conf.offline(),
            "can_setup": bool(conf.configured_site() and request.user.is_superuser),
            "entries": visible,
            "error": error,
            "account": Account.objects.filter(user=request.user, enabled=True).first(),
            "available": conf.enabled() and conf.allowed(request.user),
        },
    )


def selection_fields(data):
    if (
        len(data.getlist("subject")) != 1
        or len(data.getlist("service")) > 1
        or data.get("service", "") not in ("", "on", "off")
    ):
        raise PermissionDenied
    changes = {}
    for name in data:
        if name.startswith("grant_"):
            if len(data.getlist(name)) != 1:
                raise PermissionDenied
            changes[name[6:]] = data[name]
    return (
        data.get("subject", ""),
        changes,
        {"on": True, "off": False, "": None}[data.get("service", "")],
        data.get("stamp", ""),
    )


@managers_only
@require_POST
def preview_assignment(request):
    entries, error = live_catalog()
    if not entries or error:
        raise PermissionDenied
    key, changes, service, stamp = selection_fields(request.POST)
    try:
        subject = access.validate(request.user, key, entries, changes, service, stamp)
        plan = preview.selection(key, subject, entries, changes, service)
    except ValidationError as exc:
        return JsonResponse({"error": exc.messages[0]}, status=409)
    return JsonResponse(
        {
            "members": plan["members"],
            "confirmation": preview.signed(request.user, "selection", plan),
        }
    )


@managers_only
@require_http_methods(["GET", "POST"])
def manage(request):
    data = request.POST if request.method == "POST" else request.GET
    key = data.get("subject", "")
    subject = access.subject_for(key) if key else None
    entries, error = live_catalog()
    if request.method == "POST":
        if not subject or not key or not entries or error:
            raise PermissionDenied
        try:
            key, changes, service, stamp = selection_fields(data)
            count = access.assign(
                request.user, key, entries, changes, service, stamp, data.get("confirmation", "")
            )
        except ValidationError as exc:
            messages.error(request, exc.messages[0])
        except IntegrityError:
            messages.error(request, _("Another edit was saved at the same time. Review and retry."))
        else:
            if count:
                messages.success(
                    request, _("Changes saved. Managed teams update on the next sync.")
                )
            else:
                messages.info(request, _("No changes to save."))
        return redirect(
            reverse("admin:grafana_connector_manage") + "?" + urlencode({"subject": key})
        )
    info = access.summarize(entries, subject)
    site = conf.current_server()
    profile_count = sum(bool(item["owners"]) for item in entries.values())
    boards = sum(r["kind"] == "dashboard" for r in entries.values())
    return render(
        request,
        "grafana_connector/manage.html",
        {
            **admin.site.each_context(request),
            "tab": "manage",
            "title": _("Manage Grafana access"),
            "entries": list(entries.values()),
            "offline": conf.offline(),
            "can_setup": bool(conf.configured_site() and request.user.is_superuser),
            "reader": bool(site),
            "error": error,
            "boards": boards,
            "folders": len(entries) - boards,
            "configured": profile_count,
            "subject_key": key,
            "subject_name": access.subject_label(subject) if subject else "",
            "group": key.startswith("group:") or not key,
            "subject": subject,
            "stamp": access.issue(request.user, key, subject, entries) if subject else "",
            "sync": cache.get(STATUS_KEY) if conf.enabled() else None,
            "writes": conf.option("APPLY") is True,
            "enabled": conf.enabled(),
            "log": access.history(),
            **info,
        },
    )


@managers_only
@require_POST
def synchronize(request):
    if conf.offline():
        raise PermissionDenied
    writes = conf.option("APPLY") is True
    apply = "confirmation" in request.POST
    if apply and not writes:
        raise PermissionDenied
    try:
        result = reconcile(
            apply=apply, preview_for=request.user, confirmation=request.POST.get("confirmation", "")
        )
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
    except (GrafanaError, ImproperlyConfigured, ValueError, KeyError, TypeError):
        messages.error(
            request, _("Synchronization unavailable or already running. Check the service log.")
        )
    else:
        if not apply:
            return render(
                request,
                "grafana_connector/sync.html",
                {
                    **admin.site.each_context(request),
                    "title": _("Preview sync"),
                    "tab": "sync",
                    "can_setup": bool(conf.configured_site()),
                    "report": result,
                    "writes": writes,
                    "confirmation": preview.signed(request.user, "sync", result.snapshot),
                },
            )
        if result.errors:
            messages.error(request, _("Synchronization incomplete. Check the service log."))
        else:
            messages.success(request, _("Synchronization completed."))
    return redirect("admin:grafana_connector_manage")


@managers_only
@require_GET
def inspect_resource(request):
    """Return only type information and permission labels. Never forward a dashboard or SQL."""
    key = request.GET.get("resource", "")
    entries, error = live_catalog()
    if error or key not in entries:
        return JsonResponse({"error": _("Resource unavailable.")}, status=404)
    item = entries[key]
    try:
        api = Grafana()
        prefix = "dashboards/uid/" if item["kind"] == "dashboard" else "folders/"
        uri = prefix + item["uid"]
        perms = api.request("GET", uri + "/permissions")
        rows = []
        for p in perms:
            if p.get("permissionName"):
                rows.append(
                    {
                        "name": p.get("team") or p.get("userLogin") or p.get("role") or "—",
                        "level": p["permissionName"],
                        "inherited": bool(p.get("inherited")),
                    }
                )
        sources = set()
        if item["kind"] == "dashboard":
            find_sources(api.request("GET", uri)["dashboard"], sources)
        return JsonResponse({"permissions": rows, "sources": sorted(sources)})
    except (GrafanaError, ImproperlyConfigured, KeyError, TypeError):
        return JsonResponse({"error": _("Grafana cannot return this information.")}, status=502)


def find_sources(obj, found):
    if isinstance(obj, dict):
        src = obj.get("datasource")
        if isinstance(src, dict):
            name = src.get("uid") or src.get("name")
            if name:
                found.add(f"{src.get('type') or 'Grafana'} · {name}")
        elif isinstance(src, str) and src:
            found.add(src)
        for value in obj.values():
            find_sources(value, found)
    elif isinstance(obj, list):
        for value in obj:
            find_sources(value, found)
