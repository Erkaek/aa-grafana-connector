from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import redirect
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from oauth2_provider.models import get_grant_model
from oauth2_provider.views import AuthorizationView, ScopedProtectedResourceView, TokenView

from . import conf
from .models import Account
from .tasks import schedule


def connection(user):
    if conf.enabled() and conf.allowed(user):
        return Account.objects.filter(user=user, enabled=True).first()
    return None


@login_required
@require_POST
def connect(request):
    if not conf.enabled() or not conf.allowed(request.user):
        return HttpResponseForbidden()
    Account.objects.update_or_create(user=request.user, defaults={"enabled": True})
    return redirect(conf.callback())


@login_required
@require_POST
def disconnect(request):
    Account.objects.filter(user=request.user).update(enabled=False)
    schedule()
    messages.success(request, _("Disconnected. Managed access will be removed on the next sync."))
    return redirect("services:services")


class Authorize(AuthorizationView):
    """AA's service hook also enforces a main character and forbids impersonation."""

    http_method_names = ["get", "post"]

    def dispatch(self, request, *args, **kwargs):
        if not connection(request.user):
            return HttpResponseForbidden()
        params = request.POST if request.method == "POST" else request.GET
        required = {
            "client_id": conf.client_id(),
            "response_type": "code",
            "scope": conf.SCOPE,
            "redirect_uri": conf.callback(),
            "code_challenge_method": "S256",
        }
        if not params.get("code_challenge") or any(
            params.getlist(k) != [v] for k, v in required.items()
        ):
            return HttpResponseForbidden()
        return super().dispatch(request, *args, **kwargs)


class Token(TokenView):
    """Only accept a bound authorization code. DOT verifies credentials and PKCE."""

    def post(self, request, *args, **kwargs):
        data = request.POST
        if (
            not conf.enabled()
            or data.getlist("grant_type") != ["authorization_code"]
            or len(data.getlist("code")) != 1
            or not data.get("code_verifier")
            or data.getlist("redirect_uri") != [conf.callback()]
        ):
            return HttpResponseForbidden()
        grant = (
            get_grant_model()
            .objects.select_related("user")
            .filter(
                code=data["code"],
                application__client_id=conf.client_id(),
                code_challenge_method="S256",
                scope=conf.SCOPE,
            )
            .first()
        )
        if not grant or not connection(grant.user):
            return HttpResponseForbidden()
        return super().post(request, *args, **kwargs)


class UserInfo(ScopedProtectedResourceView):
    required_scopes = [conf.SCOPE]
    http_method_names = ["get"]

    def verify_request(self, request):
        if request.GET or not request.headers.get("Authorization", "").lower().startswith(
            "bearer "
        ):
            return False, None
        valid, oauth = super().verify_request(request)
        return bool(valid and oauth.client and oauth.client.client_id == conf.client_id()), oauth

    def get(self, request):
        account = connection(request.resource_owner)
        if not account:
            return HttpResponseForbidden()
        schedule(delay=5)
        return JsonResponse(
            {
                "sub": account.login,
                "id": account.login,
                "login": account.login,
                "email": account.email,
                "name": request.resource_owner.username,
                "role": "None",
            }
        )


userinfo = never_cache(UserInfo.as_view())
