"""Reconcile only accounts and teams created through this connector."""

from dataclasses import dataclass, field

from allianceauth.utils.cache import get_redis_client
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import gettext as _

from . import access, conf, preview, rights
from .client import Grafana, GrafanaError
from .models import Account, Profile

STATUS_KEY = "grafana_connector:status:v1"


@dataclass
class Report:
    actions: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    pending: int = 0
    members: list[dict] = field(default_factory=list)
    snapshot: str = ""


def reconcile(*, apply=False, preview_for=None, confirmation=""):
    """Recheck a manual plan under the same lock used by scheduled reconciliation."""
    if apply and conf.option("APPLY") is not True:
        raise GrafanaError("Writes are disabled in GRAFANA_CONNECTOR")
    lock = get_redis_client().lock("grafana_connector:sync", timeout=600, blocking=False)
    if not lock.acquire():
        raise GrafanaError("Another synchronization is running")
    try:
        api = Grafana()
        if preview_for is not None:
            plan = run(api, False, lock, simulate=True)
            if not apply:
                return plan
            preview.verify(preview_for, "sync", plan.snapshot, confirmation)
            if plan.errors or conf.option("APPLY") is not True:
                raise GrafanaError("Synchronization blocked")
        result = run(api, apply, lock)
        if apply:
            cache.set(
                STATUS_KEY,
                {
                    "at": timezone.now(),
                    "errors": len(result.errors),
                    "pending": result.pending,
                    "actions": len(result.actions),
                },
                timeout=604800,
            )
        return result
    except ValidationError:
        raise
    except Exception:
        if apply:
            cache.set(STATUS_KEY, {"at": timezone.now(), "errors": 1}, timeout=604800)
        raise
    finally:
        if lock.owned():
            lock.release()


def verified(account, remote):
    return identity_matches(account, remote) and remote["role"] == "None"


def identity_matches(account, remote):
    return (
        remote
        and remote["login"] == account.login
        and remote["email"] == account.email
        and remote.get("isExternallySynced")
        and "Generic OAuth" in (remote.get("authLabels") or [])
        and not remote.get("isDisabled")
        and account.grafana_id in (None, remote["userId"])
    )


def run(api, apply, lock, *, simulate=False):
    if simulate and apply:
        raise GrafanaError("Invalid simulation")
    report = Report()
    api.check_org()
    enabled = simulate or conf.enabled()
    accounts = list(Account.objects.select_related("user__profile__main_character").order_by("pk"))
    explicit = rights.assignments([a.user_id for a in accounts if a.user_id])
    service = rights.service_id()
    teams, names = [], {}
    entries = access.catalog(api) if simulate else {}
    users = api.users() if accounts else {}
    known = {a.grafana_id for a in accounts if a.grafana_id}
    eligible = {}

    def change(description, operation, *args):
        report.actions.append(description)
        if apply:
            if not lock.owned():
                raise GrafanaError("Synchronization lock expired")
            return operation(*args)
        return None

    for account in accounts:
        if account.grafana_id and account.user:
            names[account.grafana_id] = access.subject_label(account.user)
        remote = users.get(account.login)
        if not verified(account, remote):
            if remote or account.grafana_id:
                report.errors.append(f"Connection {account.pk}: identity unavailable or changed")
            elif account.enabled and account.user_id:
                report.pending += 1
            continue
        uid = remote["userId"]
        if account.grafana_id is None:
            if uid in known:
                report.errors.append(f"Connection {account.pk}: identity already bound")
                continue
            change(_("Link account #%(id)s") % {"id": account.pk}, bind, account, uid)
            known.add(uid)
        if account.user:
            names[uid] = access.subject_label(account.user)
        if (
            enabled
            and account.enabled
            and rights.eligible(account.user)
            and service in explicit[account.user_id]
        ):
            eligible[uid] = explicit[account.user_id]

    for profile in Profile.objects.prefetch_related("grants").order_by("pk"):
        grants = sorted(profile.grants.all(), key=lambda g: g.pk)
        active = enabled and profile.enabled and any(g.enabled for g in grants)
        desired = {
            uid
            for uid, assigned in eligible.items()
            if active and profile.permission_id in assigned
        }
        levels = []
        try:
            if profile.team_id is None:
                if not active:
                    continue
                team_id = change(
                    _("Create team for %(profile)s") % {"profile": profile.name},
                    api.create_team,
                    profile.team_name,
                )
                if apply:
                    Profile.objects.filter(pk=profile.pk).update(team_id=team_id)
                profile.team_id = team_id
            current = api.members(profile) if profile.team_id else set()
            foreign = current - known
            if foreign:
                report.errors.append(
                    f"Profile {profile.pk}: unexpected team member, grants suspended"
                )
                active = False
                desired.clear()
            for uid in sorted((current & known) - desired):
                change(
                    _("Remove #%(id)s from %(profile)s") % {"id": uid, "profile": profile.name},
                    api.membership,
                    profile.team_id,
                    uid,
                    False,
                )
            # Do not admit members while a stale permission is still present.
            failed = False
            for grant in sorted(grants, key=lambda g: g.enabled):
                level = grant.level if active and grant.enabled else ""
                try:
                    before = api.level(grant, profile.team_id) if profile.team_id else ""
                    if simulate:
                        key = f"{grant.kind}:{grant.uid}"
                        if (before or level) and (
                            key not in entries or before not in access.LEVELS
                        ):
                            raise GrafanaError("Missing resource or unexpected permission")
                        levels.append((key, before, level))
                    if before != level:
                        change(
                            f"{grant} → {preview.level_name(level)}",
                            api.set_level,
                            grant,
                            profile.team_id,
                            level,
                        )
                except GrafanaError as exc:
                    report.errors.append(f"Grant {grant.pk}: {exc}")
                    failed = True
            if simulate:
                paths = {}
                for uid in desired:
                    owners = sorted(eligible[uid][profile.permission_id].values())
                    paths[uid] = ", ".join(owners)
                    if not profile.direct_key:
                        paths[uid] += " / " + profile.name
                teams.append(
                    (
                        profile.name,
                        sorted(current),
                        sorted(desired if not failed else current & desired),
                        levels,
                        paths,
                    )
                )
            if not failed:
                for uid in sorted(desired - current):
                    change(
                        _("Add #%(id)s to %(profile)s") % {"id": uid, "profile": profile.name},
                        api.membership,
                        profile.team_id,
                        uid,
                        True,
                    )
        except GrafanaError as exc:
            report.errors.append(f"Profile {profile.pk}: {exc}")
    if simulate:
        report.members = list(preview.managed_changes(entries, names, teams))
        report.snapshot = preview.fingerprint(
            [
                report.actions,
                report.errors,
                report.pending,
                report.members,
                teams,
                str(getattr(conf.current_server(), "revision", "")),
                conf.option("APPLY") is True,
            ]
        )
    return report


def bind(account, uid):
    Account.objects.filter(pk=account.pk, grafana_id=None).update(grafana_id=uid)
