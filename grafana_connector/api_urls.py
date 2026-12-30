from django.urls import path

from . import views

app_name = "grafana_connector_api"
urlpatterns = [
    path("token/", views.Token.as_view(), name="token"),
    path("userinfo/", views.userinfo, name="userinfo"),
]
