"""Narrow fallback for Grafana's own /api/ds/query on HTTP 403.

The browser identifies a saved panel, never the request executed by the reader.
Only a live Grafana session can request an approved result.
"""

import json
import re
import time
from urllib.parse import urlsplit

import requests
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.http import JsonResponse
from django.views.decorators.cache import never_cache

from . import conf, panels
from .client import UID, Grafana
from .models import Account
from .reading import FAILED, allowed_board
from .server import reader_client


def session_user(request, site):
    cookies = [
        c.strip().partition("=")[2]
        for c in request.headers.get("Cookie", "").split(";")
        if c.strip().partition("=")[0] == "grafana_session"
    ]
    if len(cookies) != 1 or not re.fullmatch(r"[a-zA-Z0-9_.-]{16,512}", cookies[0]):
        raise PermissionDenied
    with requests.Session() as client:
        client.trust_env = False
        client.cookies.set("grafana_session", cookies[0])
        response = client.get(
            conf.base_url(api=True) + "/api/user", allow_redirects=False, timeout=(2, 5)
        )
        if response.status_code != 200:
            raise PermissionDenied
        identity = response.json()
    if (
        identity.get("orgId") != site.org
        or identity.get("isGrafanaAdmin") is not False
        or identity.get("isDisabled") is not False
        or not identity.get("isExternallySynced")
        or identity.get("authLabels") != ["Generic OAuth"]
        or type(identity.get("id")) is not int
    ):
        raise PermissionDenied
    account = (
        Account.objects.select_related("user__profile")
        .filter(enabled=True, grafana_id=identity["id"], user__is_active=True)
        .first()
    )
    if not account or account.login != identity["login"] or account.email != identity["email"]:
        raise PermissionDenied
    return account.user


def check_targets(body, payload):
    """Reject changed filters. Browser-supplied SQL, options and dates never execute."""
    queries = body["queries"]
    if not isinstance(queries, list) or len(queries) != len(payload["queries"]):
        raise PermissionDenied
    by_ref = {q["refId"]: q for q in queries}
    time_sensitive = False
    for target in payload["queries"]:
        query = by_ref.get(target["refId"])
        if not query or query.get("datasource") != target["datasource"]:
            raise PermissionDenied
        for key in ("rawSql", "expr", "scenarioId", "csvContent"):
            if query.get(key) != target.get(key):
                raise PermissionDenied
        time_sensitive |= "expr" in target or "$__" in target.get("rawSql", "")
    if time_sensitive:
        # Never silently plot an approved period under another time picker selection.
        period = re.fullmatch(r"now-(\d{1,5})([smhdw])", payload["from"])
        if not period or payload["to"] != "now":
            raise PermissionDenied
        seconds = int(period[1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[period[2]]
        start, end = int(body["from"]), int(body["to"])
        if abs(end - time.time() * 1000) > 120000 or abs(end - start - seconds * 1000) > 1000:
            raise PermissionDenied


def execute(request):
    uid = request.headers.get("X-Dashboard-Uid", "")
    key = request.headers.get("X-Panel-Id", "")
    if (
        request.method != "POST"
        or request.path != "/api/ds/query"
        or request.content_type != "application/json"
        or "Authorization" in request.headers
        or not UID.fullmatch(uid)
        or not re.fullmatch(r"[0-9]{1,10}", key)
        or not 1 <= int(request.META.get("CONTENT_LENGTH") or "0") <= 1048576
    ):
        raise PermissionDenied
    site = conf.current_server()
    if not site or not site.sync or not site.reader or not site.approvals.get(uid, {}).get(key):
        raise PermissionDenied
    public = urlsplit(site.url)
    if request.headers.get("Origin") != f"{public.scheme}://{public.netloc}" or request.headers.get(
        "X-Grafana-Org-Id"
    ) != str(site.org):
        raise PermissionDenied
    user = session_user(request, site)
    api = Grafana()
    allowed_board(user, uid, api)
    items, _ = panels.fetch(api, uid)
    if key not in items or site.approvals[uid][key] != items[key]["digest"]:
        raise PermissionDenied
    payload = items[key]["payload"]
    check_targets(json.loads(request.body), payload)
    reader = reader_client(site)
    reader.check_org()
    if site.revision != getattr(conf.current_server(), "revision", None):
        raise PermissionDenied
    if not cache.add(f"grafana_connector:reader:{user.pk}:{uid}:{key}", 1, timeout=1):
        return JsonResponse({"message": "Panel refresh too frequent"}, status=429)
    response = reader.request("POST", "ds/query", json=payload)
    return JsonResponse(panels.frames(response, payload), json_dumps_params={"allow_nan": False})


@never_cache
def query(request):
    try:
        return execute(request)
    except PermissionDenied:
        return JsonResponse({"message": "Panel or selection not authorized"}, status=403)
    except (*FAILED, requests.RequestException, RecursionError, OverflowError):
        return JsonResponse({"message": "Cannot verify or load panel"}, status=503)
