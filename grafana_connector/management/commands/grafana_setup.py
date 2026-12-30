import os
import secrets

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from oauth2_provider.models import get_application_model

from grafana_connector import conf


class Command(BaseCommand):
    help = "Create a dedicated OAuth client and write its secret to a new private file."

    def add_arguments(self, parser):
        parser.add_argument("--secret-file", required=True)

    @transaction.atomic
    def handle(self, *args, **options):
        app = get_application_model()
        if app.objects.filter(client_id=conf.client_id()).exists():
            raise CommandError("Client already exists. No credentials were changed.")
        secret = secrets.token_urlsafe(48)
        app.objects.create(
            client_id=conf.client_id(),
            client_secret=secret,
            name="Grafana · Alliance Auth",
            client_type=app.CLIENT_CONFIDENTIAL,
            authorization_grant_type=app.GRANT_AUTHORIZATION_CODE,
            redirect_uris=conf.callback(),
            skip_authorization=True,
        )
        try:
            fd = os.open(options["secret_file"], os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "w") as stream:
                stream.write(secret)
        except OSError as exc:
            raise CommandError("Cannot create new private file") from exc
        self.stdout.write(self.style.SUCCESS("OAuth client created. Keep the secret file private."))
