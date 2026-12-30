from allianceauth import hooks
from allianceauth.menu.hooks import MenuItemHook
from allianceauth.services.hooks import ServicesHook, UrlHook
from django.template.loader import render_to_string

from . import api_urls, conf, rights
from .access import manager
from .models import Account, Profile
from .tasks import schedule
from .urls import urlpatterns


class GrafanaService(ServicesHook):
    def __init__(self):
        super().__init__()
        self.name = "grafana"
        self.urlpatterns = urlpatterns
        self.access_perm = conf.ACCESS
        self.service_ctrl_template = "grafana_connector/service.html"

    def service_active_for_user(self, user):
        return conf.enabled() and conf.allowed(user)

    def show_service_ctrl(self, user):
        if conf.offline():
            return False
        return (
            self.service_active_for_user(user)
            or Account.objects.filter(user=user, enabled=True).exists()
        )

    def render_services_ctrl(self, request):
        account = Account.objects.filter(user=request.user, enabled=True).first()
        access = self.service_active_for_user(request.user)
        granted = rights.for_user(request.user) if access else set()
        profiles = (
            [
                p
                for p in Profile.objects.filter(enabled=True, direct_key__isnull=True).order_by(
                    "name"
                )
                if p.permission_id in granted
            ]
            if access
            else []
        )
        return render_to_string(
            self.service_ctrl_template,
            {
                "account": account,
                "access": access,
                "profiles": profiles,
                "username": request.user.username if account else "",
            },
            request=request,
        )

    def delete_user(self, user, notify_user=False):
        changed = Account.objects.filter(user=user, enabled=True).update(enabled=False)
        if changed:
            schedule()
        return bool(changed)

    def validate_user(self, user):
        if user.pk and Account.objects.filter(user=user).exists():
            schedule()

    update_groups = validate_user

    def update_all_groups(self):
        schedule()


@hooks.register("services_hook")
def register_service():
    return GrafanaService()


@hooks.register("url_hook")
def oauth_endpoints():
    return UrlHook(
        api_urls,
        api_urls.app_name,
        r"^grafana-connector/oauth/",
        excluded_views=["grafana_connector.views.Token", "grafana_connector.views.UserInfo"],
    )


class GrafanaMenu(MenuItemHook):
    def render(self, request):
        if manager(request.user) or (conf.enabled() and conf.allowed(request.user)):
            return super().render(request)
        return ""


@hooks.register("menu_item_hook")
def grafana_menu():
    return GrafanaMenu(
        "Grafana",
        "fa-solid fa-chart-line",
        "grafana_connector:home",
        order=1500,
        navactive=["admin:grafana_connector_manage"],
    )
