from django.apps import AppConfig


class GrafanaConnectorConfig(AppConfig):
    name = "grafana_connector"
    verbose_name = "Grafana"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import signals  # noqa: F401
