from allianceauth.project_template.project_name.settings.base import *

INSTALLED_APPS = [*INSTALLED_APPS, "oauth2_provider", "grafana_connector"]
APPS_WITH_PUBLIC_VIEWS = ["grafana_connector_api"]
ALLOWED_HOSTS = ["testserver", "127.0.0.1"]
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
ESI_SSO_CLIENT_ID = "test"
ESI_SSO_CLIENT_SECRET = "test"
ESI_SSO_CALLBACK_URL = "https://example.org/sso/callback"
ESI_USER_AGENT_CONTACT_EMAIL = "test@example.org"
CELERY_BROKER_URL = BROKER_URL = "memory://"
CELERY_RESULT_BACKEND = "cache+memory://"
OAUTH2_PROVIDER = {"SCOPES": {"grafana": "Connect to Grafana"}, "PKCE_REQUIRED": True}
GRAFANA_CONNECTOR = {
    "PUBLIC_URL": "https://graphs.example.org",
    "CLIENT_ID": "aa-grafana",
    "ENABLED": True,
    "TOKEN": "test",
}
from celery import current_app  # noqa: E402

current_app.conf.update(broker_url="memory://", result_backend="cache+memory://")
from unittest.mock import patch  # noqa: E402

patch("allianceauth.utils.cache.get_redis_client").start()
SITE_URL = "https://auth.example.org"
CSRF_TRUSTED_ORIGINS = [SITE_URL]
ESI_USER_CONTACT_EMAIL = "test@example.org"
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "root": {"level": "WARNING", "handlers": []},
}
STORAGES["staticfiles"] = {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}
