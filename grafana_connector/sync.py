"""Reconcile only accounts and teams created through this connector."""

from dataclasses import dataclass, field

from allianceauth.utils.cache import get_redis_client
from django.core.cache import cache
from django.utils import timezone

from . import conf
from .client import Grafana, GrafanaError
from .models import Account, Profile

STATUS_KEY = "grafana_connector:status:v1"


@dataclass
class Report:
    actions: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    pending: int = 0


def reconcile(*, apply=False):
    if apply and conf.option("APPLY") is not True:
        raise GrafanaError("Writes are disabled in GRAFANA_CONNECTOR")
    lock = get_redis_client().lock("grafana_connector:sync", timeout=600, blocking=False)
    if not lock.acquire():
        raise GrafanaError("Another synchronization is running")
    try:
        result = run(Grafana(), apply, lock)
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
    except Exception:
        if apply:
            cache.set(STATUS_KEY, {"at": timezone.now(), "errors": 1}, timeout=604800)
        raise
    finally:
        if lock.owned():
            lock.release()


def verified(account, remote):
    return (
        remote
        and remote["login"] == account.login
        and remote["email"] == account.email
        and remote["role"] == "None"
        and remote.get("isExternallySynced")
        and "Generic OAuth" in (remote.get("authLabels") or [])
        and not remote.get("isDisabled")
        and account.grafana_id in (None, remote["userId"])
    )


def run(api, apply, lock):
    report = Report()
    api.check_org()
    accounts = list(Account.objects.select_related("user__profile"))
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
            change(f"Bind connection {account.pk}", bind, account, uid)
            known.add(uid)
        if conf.enabled() and account.enabled and conf.allowed(account.user):
            eligible[uid] = account.user

    for profile in Profile.objects.prefetch_related("grants").order_by("pk"):
        grants = list(profile.grants.all())
        active = conf.enabled() and profile.enabled and any(g.enabled for g in grants)
        desired = {uid for uid, u in eligible.items() if active and u.has_perm(profile.perm_name)}
        try:
            if profile.team_id is None:
                if not active:
                    continue
                team_id = change(
                    f"Create team for {profile.name}", api.create_team, profile.team_name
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
                    f"Remove user {uid} from {profile.name}",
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
                    if before != level:
                        change(
                            f"{grant} → {level or 'revoke'}",
                            api.set_level,
                            grant,
                            profile.team_id,
                            level,
                        )
                except GrafanaError as exc:
                    report.errors.append(f"Grant {grant.pk}: {exc}")
                    failed = True
            if not failed:
                for uid in sorted(desired - current):
                    change(
                        f"Add user {uid} to {profile.name}",
                        api.membership,
                        profile.team_id,
                        uid,
                        True,
                    )
        except GrafanaError as exc:
            report.errors.append(f"Profile {profile.pk}: {exc}")
    return report


def bind(account, uid):
    Account.objects.filter(pk=account.pk, grafana_id=None).update(grafana_id=uid)
