"""One explicit, verified Grafana deletion at a time. Never triggered by sync."""

import requests
from allianceauth.utils.cache import get_redis_client
from django.contrib import admin, messages
from django.contrib.admin.models import DELETION, LogEntry
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods
from oauth2_provider.models import get_access_token_model, get_grant_model, get_refresh_token_model

from . import conf
from .client import GrafanaError
from .models import Account, Server
from .server import require_superuser

SALT = "grafana_connector.remove.v1"


def target(actor, account, site):
    return [
        actor.pk,
        account.pk,
        account.login,
        account.user_id,
        account.grafana_id,
        account.enabled,
        str(site.revision),
    ]


@sensitive_variables()
def remove_remote(account, site, name, password, lock):
    """Use only the pinned API and credentials supplied for this single operation."""
    uid = account.grafana_id
    if (
        not uid
        or not name
        or ":" in name
        or not password
        or len(name) > 254
        or len(password) > 1024
    ):
        raise PermissionDenied
    base = conf.validate_url(conf.configured_site().get("API_URL") or site.url) + "/api/"
    with requests.Session() as client:
        client.trust_env = False
        client.auth = (name, password)

        def call(method, path, expected=200):
            response = client.request(method, base + path, allow_redirects=False, timeout=(2, 5))
            if response.status_code != expected:
                raise GrafanaError("Cannot verify Grafana operation")
            if expected == 200 and method == "GET":
                return response.json()

        actor = call("GET", "user")
        if actor.get("isGrafanaAdmin") is not True or actor.get("id") == uid:
            raise PermissionDenied
        path = f"users/{uid}"
        orgs = call("GET", path + "/orgs")
        if len(orgs) != 1 or orgs[0].get("orgId") != site.org or orgs[0].get("role") != "None":
            raise PermissionDenied
        remote = call("GET", path)
        if (
            remote.get("id") != uid
            or remote.get("login") != account.login
            or remote.get("email") != account.email
            or remote.get("orgId") != site.org
            or remote.get("isGrafanaAdmin") is not False
            or remote.get("isServiceAccount")
            or remote.get("isProvisioned") is not False
            or remote.get("isExternal") is not True
            or remote.get("isExternallySynced") is not True
            or remote.get("authLabels") != ["Generic OAuth"]
            or not lock.owned()
        ):
            raise PermissionDenied
        call("DELETE", "admin/" + path)
        call("GET", path, 404)


@sensitive_variables()
@transaction.atomic
def remove_locked(actor, pk, data, lock):
    site = Server.objects.select_for_update().filter(pk=1, active=True, sync=True).first()
    account = get_object_or_404(Account.objects.select_for_update(), pk=pk)
    if (
        not conf.site_matches(site)
        or not account.grafana_id
        or signing.loads(data.get("ticket", ""), salt=SALT, max_age=300)
        != target(actor, account, site)
        or data.getlist("confirm") != [str(account.grafana_id)]
    ):
        raise PermissionDenied
    # Stage all local writes before the remote operation. A failed verification rolls them back.
    if account.user_id:
        for model in (get_grant_model(), get_refresh_token_model(), get_access_token_model()):
            model.objects.filter(
                user_id=account.user_id, application__client_id=conf.client_id()
            ).delete()
    LogEntry.objects.log_actions(
        user_id=actor.pk,
        queryset=[account],
        action_flag=DELETION,
        change_message=f"Grafana #{account.grafana_id}",
    )
    remove_remote(
        account, site, data.get("admin_name", "").strip(), data.get("admin_password", ""), lock
    )
    account.delete()


@sensitive_post_parameters("admin_password")
@require_http_methods(["GET", "POST"])
def remove(request, object_id):
    require_superuser(request.user)
    account = get_object_or_404(Account.objects.select_related("user"), pk=object_id)
    site = conf.current_server()
    ready = bool(site and site.sync and account.grafana_id)
    error = None
    if request.method == "POST":
        if not ready:
            raise PermissionDenied
        lock = get_redis_client().lock("grafana_connector:sync", timeout=120, blocking=False)
        if not lock.acquire():
            error = _("Synchronization in progress. Try again shortly.")
        else:
            try:
                remove_locked(request.user, object_id, request.POST, lock)
            except (
                PermissionDenied,
                signing.BadSignature,
                GrafanaError,
                requests.RequestException,
                TypeError,
                KeyError,
                ValueError,
                AttributeError,
            ):
                error = _(
                    "Deletion not confirmed. The link was kept. Check the ID, server administrator credentials and account in Grafana before trying again."
                )
            else:
                messages.success(
                    request,
                    _("Grafana account and link deleted. The Alliance Auth account was kept."),
                )
                return redirect("admin:grafana_connector_account_changelist")
            finally:
                if lock.owned():
                    lock.release()
    return render(
        request,
        "grafana_connector/remove.html",
        {
            **admin.site.each_context(request),
            "title": _("Delete Grafana account"),
            "opts": Account._meta,
            "account": account,
            "object": account,
            "can_setup": True,
            "ready": ready,
            "site": site,
            "error": error,
            "ticket": signing.dumps(target(request.user, account, site), salt=SALT)
            if ready
            else "",
        },
    )
