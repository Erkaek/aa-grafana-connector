from django.urls import include, path

from . import views

app_name = "grafana_connector"
routes = [
    path("connect/", views.connect, name="connect"),
    path("disconnect/", views.disconnect, name="disconnect"),
    path("authorize/", views.Authorize.as_view(), name="authorize"),
]
urlpatterns = [path("grafana-connector/", include((routes, app_name), namespace=app_name))]
