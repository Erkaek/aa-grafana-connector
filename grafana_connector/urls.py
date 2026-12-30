from django.urls import include, path

from . import portal, views

app_name = "grafana_connector"
routes = [
    path("", portal.home, name="home"),
    path("access/", portal.manage, name="manage"),
    path("access/subjects/", portal.subjects, name="subjects"),
    path("access/inspect/", portal.inspect_resource, name="inspect"),
    path("access/sync/", portal.synchronize, name="synchronize"),
    path("connect/", views.connect, name="connect"),
    path("disconnect/", views.disconnect, name="disconnect"),
    path("authorize/", views.Authorize.as_view(), name="authorize"),
]
urlpatterns = [path("grafana-connector/", include((routes, app_name), namespace=app_name))]
