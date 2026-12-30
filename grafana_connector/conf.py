from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

ACCESS = "grafana_connector.access_grafana"
SCOPE = "grafana"


def option(key, default=None):
    return getattr(settings, "GRAFANA_CONNECTOR", {}).get(key, default)


def enabled():
    return option("ENABLED") is True


def base_url(api=False):
    url = (option("API_URL") if api else None) or option("PUBLIC_URL", "")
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
