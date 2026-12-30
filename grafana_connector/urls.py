from django.urls import include, path
from django.views.generic import RedirectView

from . import portal, reading, views

app_name = "grafana_connector"
routes = [
    path("", portal.home, name="home"),
    path(
        "access/",
        RedirectView.as_view(
            pattern_name="admin:grafana_connector_server_changelist",
            http_method_names=["get", "head"],
        ),
        name="manage",
    ),
    path("results/<slug:uid>/", reading.results, name="results"),
    path("connect/", views.connect, name="connect"),
    path("disconnect/", views.disconnect, name="disconnect"),
    path("authorize/", views.Authorize.as_view(), name="authorize"),
]
urlpatterns = [path("grafana-connector/", include((routes, app_name), namespace=app_name))]
