from allianceauth.impersonate.decorators import not_while_impersonating
from django import forms
from django.contrib import admin
from django.core.exceptions import ImproperlyConfigured, PermissionDenied
from django.shortcuts import redirect
from django.urls import path
from django.utils.translation import gettext_lazy as _

from . import access, audit, conf, portal, reading, removal, server
from .client import Grafana, GrafanaError
from .models import Account, Grant, Profile, Server


class RetainedAdmin(admin.ModelAdmin):
    change_list_template = "grafana_connector/admin_list.html"
    change_form_template = "grafana_connector/admin_form.html"

    def changelist_view(self, request, extra_context=None):
        return super().changelist_view(
            request, {**(extra_context or {}), "gc_configurable": bool(conf.configured_site())}
        )

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        return super().changeform_view(
            request,
            object_id,
            form_url,
            {
                **(extra_context or {}),
                "gc_configurable": bool(conf.configured_site()),
                "gc_connected": self.model is Account and not conf.offline(),
            },
        )

    def has_delete_permission(self, request, obj=None):
        # Keep identifiers available for revocation, including after AA user deletion.
        return False


@admin.register(Account)
class AccountAdmin(RetainedAdmin):
    list_display = ("user", "login", "grafana_id", "enabled")
    list_filter = ("enabled",)
    search_fields = ("user__username", "=grafana_id")
    list_select_related = ("user",)
    readonly_fields = ("user", "login", "grafana_id")
    fields = (*readonly_fields, "enabled")

    def get_urls(self):
        return [
            path(
                "<int:object_id>/remove/",
                self.admin_site.admin_view(not_while_impersonating(removal.remove)),
                name="grafana_connector_account_remove",
            ),
            *super().get_urls(),
        ]

    def has_add_permission(self, request):
        return False


@admin.register(Profile)
class ProfileAdmin(RetainedAdmin):
    def has_change_permission(self, request, obj=None):
        return not (obj and obj.direct_key) and super().has_change_permission(request, obj)

    list_display = ("name", "permission", "team_id", "enabled")
    list_select_related = ("permission",)
    search_fields = ("name",)
    list_filter = ("enabled",)
    readonly_fields = ("permission", "team_name", "team_id")
    fieldsets = (
        (
            None,
            {
                "fields": ("name", "enabled"),
                "description": _(
                    "Assign this profile and Can connect to Grafana to users, groups or states. "
                    "Choose dashboards and folders under Dashboard and folder access."
                ),
            },
        ),
        (_("Synchronization"), {"fields": readonly_fields, "classes": ("collapse",)}),
    )


class GrantForm(forms.ModelForm):
    resource = forms.ChoiceField(label=_("Dashboard or folder"), required=True)

    class Meta:
        model = Grant
        fields = ("profile", "resource", "level", "enabled")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "profile" not in self.fields:
            self.fields.pop("resource", None)
            return
        self.fields["profile"].queryset = Profile.objects.filter(direct_key__isnull=True)
        field = self.fields["resource"]
        if self.instance.pk:
            key = f"{self.instance.kind}:{self.instance.uid}"
            field.choices = [(key, str(self.instance))]
            field.initial = key
            field.disabled = True
            self.fields["profile"].disabled = True
        else:
            try:
                labels = dict(Grant.Kind.choices)
                options = [
                    (f"{kind}:{uid}", f"{labels[kind]} · {title} ({uid})")
                    for kind, uid, title in Grafana().catalog()
                ]
                field.choices = [("", "---------"), *sorted(options, key=lambda pair: pair[1])]
            except (GrafanaError, ImproperlyConfigured):
                field.choices = []
                field.help_text = _(
                    "Grafana catalog unavailable. Check the URL, token and organization."
                )

    def clean(self):
        data = super().clean()
        if data.get("profile") and data.get("resource"):
            kind, uid = data["resource"].split(":", 1)
            if (
                Grant.objects.filter(profile=data["profile"], kind=kind, uid=uid)
                .exclude(pk=self.instance.pk)
                .exists()
            ):
                self.add_error("resource", _("This rule already exists. Edit or reactivate it."))
            self.instance.kind = kind
            self.instance.uid = uid
        return data


@admin.register(Grant)
class GrantAdmin(RetainedAdmin):
    def has_change_permission(self, request, obj=None):
        return not (obj and obj.profile.direct_key) and super().has_change_permission(request, obj)

    form = GrantForm
    fields = ("profile", "resource", "level", "enabled")
    list_display = ("resource_label", "profile", "level", "enabled")
    list_select_related = ("profile",)
    list_filter = ("enabled", "kind", "level", "profile")
    search_fields = ("uid", "profile__name")

    def get_fields(self, request, obj=None):
        if obj and not self.has_change_permission(request, obj):
            return ("profile", "kind", "uid", "level", "enabled")
        return self.fields

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        return qs.order_by("profile__name", "kind", "uid")

    def get_list_display(self, request):
        # Cache the catalog on this request only. Existing rules remain editable offline.
        if not hasattr(request, "grafana_labels"):
            try:
                request.grafana_labels = {(k, u): t for k, u, t in Grafana().catalog()}
            except (GrafanaError, ImproperlyConfigured):
                request.grafana_labels = {}

        @admin.display(description=_("Dashboard or folder"))
        def label(obj):
            title = request.grafana_labels.get((obj.kind, obj.uid), obj.uid)
            return f"{obj.get_kind_display()} · {title}"

        return (label, "profile", "level", "enabled")

    def resource_label(self, obj):
        return str(obj)


@admin.register(Server)
class ControlCenter(admin.ModelAdmin):
    """Expose the connector's screens using the host admin's staff/CSRF checks."""

    def has_view_permission(self, request, obj=None):
        return access.manager(request.user)

    def has_module_permission(self, request):
        return self.has_view_permission(request)

    def has_change_permission(self, request, obj=None):
        return False

    has_add_permission = has_change_permission
    has_delete_permission = has_change_permission

    def get_urls(self):
        def route(pattern, view, name):
            return path(
                pattern,
                self.admin_site.admin_view(not_while_impersonating(view)),
                name="grafana_connector_" + name,
            )

        return [
            route("", self.start, "server_changelist"),
            route("settings/", server.setup, "setup"),
            route("access/", portal.manage, "manage"),
            route("access/subjects/", portal.subjects, "subjects"),
            route("access/inspect/", portal.inspect_resource, "inspect"),
            route("access/member/<int:user_id>/", audit.member, "member"),
            route("access/preview/", portal.preview_assignment, "preview"),
            route("access/sync/", portal.synchronize, "synchronize"),
            route("data/", reading.review, "review"),
            route("data/test/", reading.test_panel, "test_panel"),
        ]

    def start(self, request):
        if not access.manager(request.user):
            raise PermissionDenied
        if request.user.is_superuser and conf.offline():
            return redirect("admin:grafana_connector_setup")
        return redirect("admin:grafana_connector_manage")
