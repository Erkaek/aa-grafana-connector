from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

ACCESS = "grafana_connector.access_grafana"
SCOPE = "grafana"


def configured_site():
    return getattr(settings, "GRAFANA_CONNECTOR", {}).get("SETUP")


def site_matches(server):
    site = configured_site()
    return bool(
        server
        and site
        and server.url == site["PUBLIC_URL"].rstrip("/")
        and server.org == site["ORG_ID"]
    )


def current_server():
    from .models import Server

    if not configured_site():
        return None
    server = Server.objects.filter(pk=1, active=True).first()
    return server if site_matches(server) else None


def offline():
    return bool(configured_site()) and current_server() is None


def option(key, default=None):
    raw = getattr(settings, "GRAFANA_CONNECTOR", {})
    if configured_site() and key in {
        "PUBLIC_URL",
        "API_URL",
        "ORG_ID",
        "TOKEN",
        "ENABLED",
        "APPLY",
    }:
        server = current_server()
        if not server:
            return default
        if key in {"ENABLED", "APPLY"}:
            return server.sync
        return configured_site().get(key, default)
    return raw.get(key, default)


def enabled():
    return option("ENABLED") is True


def base_url(api=False):
    url = (option("API_URL") if api else None) or option("PUBLIC_URL", "")
    return validate_url(url)


def validate_url(url):
    parsed = urlsplit(url)
    local = parsed.hostname in ("127.0.0.1", "::1", "localhost")
    if (
        not parsed.hostname
        or parsed.username is not None
        or parsed.query
        or parsed.fragment
        or (parsed.scheme != "https" and not (local and parsed.scheme == "http"))
    ):
        raise ImproperlyConfigured("Set a valid HTTPS Grafana URL (HTTP only for loopback).")
    return url.rstrip("/")


def callback():
    return base_url() + "/login/generic_oauth"


def client_id():
    return option("CLIENT_ID", "aa-grafana")


def allowed(user):
    return bool(
        user
        and user.is_active
        and getattr(getattr(user, "profile", None), "main_character_id", None)
        and user.has_perm(ACCESS)
    )
