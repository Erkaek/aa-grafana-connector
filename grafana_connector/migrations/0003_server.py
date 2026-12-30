import uuid
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("grafana_connector", "0002_alter_profile_options_profile_direct_key"),
    ]

    operations = [
        migrations.CreateModel(
            name="Server",
            fields=[
                (
                    "id",
                    models.PositiveSmallIntegerField(
                        default=1, editable=False, primary_key=True, serialize=False
                    ),
                ),
                ("url", models.URLField(max_length=400)),
                ("org", models.PositiveIntegerField()),
                ("active", models.BooleanField(default=False)),
                ("sync", models.BooleanField(default=False)),
                ("reader", models.TextField(blank=True, editable=False)),
                ("approvals", models.JSONField(default=dict, editable=False)),
                ("revision", models.UUIDField(default=uuid.uuid4, editable=False)),
            ],
            options={
                "default_permissions": (),
                "verbose_name_plural": "Access and configuration",
                "constraints": [
                    models.CheckConstraint(condition=models.Q(("id", 1)), name="gc_one_server")
                ],
            },
        ),
    ]
