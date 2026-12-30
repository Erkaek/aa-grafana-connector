from django.core.management.base import BaseCommand, CommandError

from grafana_connector.client import GrafanaError
from grafana_connector.sync import reconcile


class Command(BaseCommand):
    help = "Preview managed Grafana changes, or apply with --apply and APPLY=True."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        try:
            report = reconcile(apply=options["apply"])
        except GrafanaError as exc:
            raise CommandError(str(exc)) from exc
        for line in report.actions:
            self.stdout.write(line)
        mode = "Apply" if options["apply"] else "Preview"
        self.stdout.write(f"{mode}: {len(report.actions)} actions, {report.pending} pending")
        if report.errors:
            raise CommandError("\n".join(report.errors))
