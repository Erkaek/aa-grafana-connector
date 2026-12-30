from celery import shared_task
from django.db import transaction

from . import conf


def schedule(delay=2):
    if conf.option("AUTO_SYNC") is True and conf.option("APPLY") is True:
        transaction.on_commit(lambda: sync.apply_async(countdown=delay), robust=True)


@shared_task(ignore_result=True)
def sync():
    from .sync import reconcile

    if conf.option("APPLY") is True:
        report = reconcile(apply=True)
        if report.errors:
            from .client import GrafanaError

            raise GrafanaError(" | ".join(report.errors))
