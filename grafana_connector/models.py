import uuid

from django.conf import settings
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.core.validators import RegexValidator
from django.db import models, transaction
from django.utils.translation import gettext_lazy as _


class Account(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name="grafana_account",
        null=True,
        editable=False,
        verbose_name=_("User"),
    )
    identity = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    grafana_id = models.PositiveBigIntegerField(unique=True, null=True, editable=False)
    enabled = models.BooleanField(_("Enabled"), default=True)

    class Meta:
        verbose_name = _("Service connection")
        verbose_name_plural = _("Service connections")
        permissions = (("access_grafana", "Can connect to Grafana"),)
        default_permissions = ("view", "change")

    @property
    def login(self):
        return f"aa-{self.identity.hex}"

    @property
    def email(self):
        return f"{self.login}@grafana.invalid"

    def __str__(self):
        return self.login


class Profile(models.Model):
    # A direct assignment reuses the same AA permission and Grafana team for all
    # subjects with the same resource and level. Custom profiles keep a NULL key.
    direct_key = models.CharField(max_length=64, unique=True, null=True, editable=False)

    name = models.CharField(_("Access profile"), max_length=100, unique=True)
    identity = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    permission = models.OneToOneField(
        Permission,
        on_delete=models.PROTECT,
        editable=False,
        verbose_name=_("Alliance Auth permission"),
    )
    team_id = models.PositiveBigIntegerField(unique=True, null=True, editable=False)
    enabled = models.BooleanField(_("Enabled"), default=True)

    class Meta:
        permissions = (("manage_access", "Can manage Grafana assignments"),)
        verbose_name = _("Access profile")
        verbose_name_plural = _("Access profiles")
        default_permissions = ("add", "view", "change")

    @property
    def team_name(self):
        return f"AA-{self.identity.hex}"

    @property
    def perm_name(self):
        return f"grafana_connector.grant_{self.identity.hex}"

    @transaction.atomic
    def save(self, *args, **kwargs):
        label = f"Grafana | {self.name}"
        if self._state.adding:
            self.permission = Permission.objects.create(
                content_type=ContentType.objects.get_for_model(Profile),
                codename=self.perm_name.split(".")[1],
                name=label,
            )
        elif not kwargs.get("update_fields") or "name" in kwargs["update_fields"]:
            Permission.objects.filter(pk=self.permission_id).update(name=label)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Grant(models.Model):
    class Kind(models.TextChoices):
        DASHBOARD = "dashboard", _("Dashboard")
        FOLDER = "folder", _("Folder")

    class Level(models.TextChoices):
        VIEW = "View", _("View")
        EDIT = "Edit", _("Edit")

    profile = models.ForeignKey(
        Profile, on_delete=models.PROTECT, related_name="grants", verbose_name=_("Access profile")
    )
    kind = models.CharField(_("Resource type"), choices=Kind.choices, max_length=10)
    uid = models.CharField("UID", max_length=80, validators=[RegexValidator(r"\A[A-Za-z0-9_-]+\Z")])
    level = models.CharField(_("Access"), max_length=4, choices=Level.choices, default=Level.VIEW)
    enabled = models.BooleanField(
        _("Enabled"), default=True, help_text=_("Disable to revoke this grant at the next sync.")
    )

    class Meta:
        verbose_name = _("Dashboard or folder access")
        verbose_name_plural = _("Dashboard and folder access")
        default_permissions = ("add", "view", "change")
        constraints = [
            models.UniqueConstraint(fields=["profile", "kind", "uid"], name="gc_unique_grant")
        ]

    def __str__(self):
        return f"{self.profile} · {self.get_kind_display()} · {self.uid}"


class Server(models.Model):
    """Single optional site switch. Secrets and allowed endpoints stay in local settings."""

    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    url = models.URLField(max_length=400)
    org = models.PositiveIntegerField()
    active = models.BooleanField(default=False)
    sync = models.BooleanField(default=False)
    reader = models.TextField(blank=True, editable=False)
    # Query fingerprints only. No dashboard copy, user list or member-level ACL.
    approvals = models.JSONField(default=dict, editable=False)
    revision = models.UUIDField(default=uuid.uuid4, editable=False)

    class Meta:
        default_permissions = ()
        verbose_name_plural = _("Access and configuration")
        constraints = [models.CheckConstraint(condition=models.Q(id=1), name="gc_one_server")]
