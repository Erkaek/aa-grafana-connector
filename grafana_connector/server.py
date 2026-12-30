"""Superuser-only, explicit activation for an operator-pinned Grafana installation."""

from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken
from django.contrib import admin, messages
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.exceptions import ImproperlyConfigured, PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods

from . import conf
from .client import Grafana, GrafanaError
from .models import Server
from .sync import STATUS_KEY

# Grafana Viewer includes four alerting reads without the usual ":read" suffix.
# Keep these exact names. A generic ":get" or ":list" rule would trust other APIs.
READER_ACTIONS = frozenset(
    {
        "datasources:query",
        "plugins.app:access",
        "alert.notifications.receivers:list",
        "notifications.alerting.grafana.app/configs:get",
        "notifications.alerting.grafana.app/routingtrees:get",
        "rules.alerting.grafana.app/configs:get",
    }
)


def reader_permissions_valid(rights):
    """Check effective permissions rather than trusting a role name."""
    if not isinstance(rights, dict):
        return False
    scopes = rights.get("datasources:query")
    return (
        isinstance(scopes, list)
        and bool(scopes)
        and all(isinstance(scope, str) and scope.strip() for scope in scopes)
        and all(
            isinstance(action, str) and (action.endswith(":read") or action in READER_ACTIONS)
            for action in rights
        )
    )


def require_superuser(user):
    if not (user.is_active and user.is_staff and user.is_superuser and conf.configured_site()):
        raise PermissionDenied


def record(actor, server, event):
    server.revision = uuid4()
    server.save()
    LogEntry.objects.log_actions(
        user_id=actor.pk, queryset=[server], action_flag=CHANGE, change_message=event
    )


def reader_client(server):
    if not (server.reader and server.active and server.sync and conf.site_matches(server)):
        raise PermissionDenied
    try:
        token = Fernet(conf.configured_site()["READER_KEY"]).decrypt(server.reader.encode())
        return Grafana(site=conf.configured_site(), token=token.decode())
    except (InvalidToken, KeyError, ValueError):
        raise GrafanaError("Reader unavailable") from None


def current_locked(revision):
    old = Server.objects.select_for_update().filter(pk=1).first()
    if revision != (str(old.revision) if old else "") or (old and not conf.site_matches(old)):
        raise ValidationError(_("Settings have changed. Reload the page."))
    return old


@sensitive_variables()
@transaction.atomic
def save_server(user, action, data):
    require_superuser(user)
    site = conf.configured_site()
    old = current_locked(data.get("revision"))
    if action == "enable":
        if not old or not old.active or old.sync:
            raise PermissionDenied
        Grafana(site=site).check_org()
        old.sync = True
        record(user, old, "Grafana · enable")
        return
    if action in ("pause", "forget_reader"):
        if not old or not old.active:
            raise PermissionDenied
        old.reader = ""
        old.approvals = {}
        if action == "pause":
            old.active = old.sync = False
        record(user, old, f"Grafana · {action}")
        transaction.on_commit(lambda: cache.delete(STATUS_KEY))
        return
    if action == "reader":
        if not (old and old.active and old.sync and site.get("READER_KEY")):
            raise PermissionDenied
        token = data.get("reader", "").strip()
        if not token or len(token) > 1024 or token == site["TOKEN"] or not token.isprintable():
            raise ValidationError(_("Use a separate read-only service token."))
        old.reader = Fernet(site["READER_KEY"]).encrypt(token.encode()).decode()
        api = reader_client(old)
        api.check_org()
        rights = api.request("GET", "access-control/user/permissions")
        if not reader_permissions_valid(rights):
            raise ValidationError(
                _("The reader needs query access and must have no write permissions.")
            )
        old.approvals = {}
        record(user, old, "Grafana · reader")
        return
    if action not in ("check", "activate"):
        raise PermissionDenied
    url = data.get("url", "").strip().rstrip("/")
    if not url or url != site["PUBLIC_URL"].rstrip("/") or data.get("org") != str(site["ORG_ID"]):
        raise ValidationError(
            _("The address or organization does not match the authorized server.")
        )
    conf.validate_url(url)
    api = Grafana(site=site)
    catalog = list(api.resources())
    result = (
        sum(r["kind"] == "dashboard" for r in catalog),
        sum(r["kind"] == "folder" for r in catalog),
    )
    if action == "check":
        return result
    if old and old.active:
        raise ValidationError(_("Pause the current connection before reconfiguring it."))
    server = old or Server(url=url, org=site["ORG_ID"])
    server.active = True
    server.sync = data.get("sync") == "yes"
    record(user, server, "Grafana · activate" if server.sync else "Grafana · catalog")
    transaction.on_commit(lambda: cache.delete(STATUS_KEY))
    return result


@never_cache
@login_required
@sensitive_post_parameters("reader")
@require_http_methods(["GET", "POST"])
def setup(request):
    require_superuser(request.user)
    site = conf.configured_site()
    stored = Server.objects.filter(pk=1).first()
    active = bool(stored and stored.active and conf.site_matches(stored))
    result = error = None
    if request.method == "POST":
        actions = request.POST.getlist("action") + [
            key for key in ("check", "activate", "enable", "reader") if "_" + key in request.POST
        ]
        if len(actions) != 1:
            raise PermissionDenied
        action = actions[0]
        try:
            result = save_server(request.user, action, request.POST)
        except ValidationError as exc:
            error = exc.messages[0]
        except (GrafanaError, ImproperlyConfigured, ValueError, TypeError, KeyError):
            error = _("Check the server, organization and service token. No changes were saved.")
        else:
            if action != "check":
                messages.success(request, _("Server settings saved."))
                return redirect("admin:grafana_connector_setup")
    return render(
        request,
        "grafana_connector/setup.html",
        {
            **admin.site.each_context(request),
            "title": _("Grafana server"),
            "tab": "setup",
            "can_setup": True,
            "offline": not active,
            "reader": bool(active and stored.reader),
            "stored": stored,
            "active": active,
            "result": result,
            "error": error,
            "reader_enabled": bool(site.get("READER_KEY")),
            "url": request.POST.get("url", "")[:400],
            "org": request.POST.get("org", "")[:8],
        },
    )
