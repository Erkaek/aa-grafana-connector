# AA Grafana Connector

Give Alliance Auth members a **Grafana** card in **Services**. Admins can group dashboards and folders under a named access profile and assign one native Alliance Auth permission to a group, a state or an individual.

[Guide en français](docs/guide-fr.md) · [Security and limitations](SECURITY.md) · [Changelog](CHANGELOG.md)

## Manage access in Alliance Auth administration

Open **Administration → Grafana → Access and configuration** at `/admin/grafana_connector/server/`. The access page requires active staff with `grafana_connector.manage_access` or a staff superuser. The connector blocks impersonation on the console. The former management URL redirects to the console. Ordinary members keep their personal dashboard list and the Services card.

**Server** and **Sources** are reserved for superusers in [interactive setup](#interactive-setup). **Access** handles assignments. **Accounts**, **Profiles** and **Rules** open the corresponding native admin screens when the operator has permission.

1. Choose **Groups** or **Members**, then search for a group, username or main character.
2. Select **Allow sign-in** if this principal should receive the service permission. This unlocks any existing profile assignments too. Leaving it unchanged is the default.
3. Filter the live catalog and choose **Read only**, **Can edit** or **No direct grant**. Bulk changes apply only to checked visible rows. Changes already made to hidden rows are included in the review.
4. **Review changes** lists affected members, sign-in changes, inherited permissions and overlapping access paths before saving. A selection expires after five minutes. Saving makes changes available to automatic synchronization immediately.
5. **Preview sync** compares Grafana team membership and permissions with all managed profiles. In catalog mode it simulates activation. If writes are enabled, check the plan and choose **Confirm synchronization**. Changed or incomplete plans must be reviewed again.

The catalog follows the configured Grafana organization and the service account's visibility. Opening it does not create profiles, teams or grants. New dashboards appear on refresh. Access details list source identifiers and the permission rows reported by Grafana. They do not prove that the selected member can query the source. The main table describes AA assignments and distinguishes direct rights from other groups, states, folders and custom profiles.

An assignment creates a reusable managed profile and AA permission per resource and level on first use. These rules are read-only in the advanced admin. Removing the last assignment keeps the permission and team for later use. The page records changes in the Django admin log and rejects stale edits. **My dashboards** shows resources assigned through AA. Manually assigned Grafana rights remain separate.

### Check a member and validate panels

Open **Access → Members → Check member access** or the linked account in **Accounts**. Compare AA assignments with the dashboard, folder, role and team permissions visible to the catalog account. Review unexpected rights in Grafana. The check never removes them.

The [Grafana user permissions API](https://grafana.com/docs/grafana/latest/developer-resources/api-reference/http-api/api-legacy/access_control/) can report effective source scopes where permitted. If unavailable, the private reader can record a verified user's source scopes for five minutes in the shared Django cache. The screen identifies the observation time or marks the result unverified. A direct query accepted by Grafana can bypass the reader entirely.

In **Sources**, select a dashboard to check current definitions, including incompatible, changed and removed panels. This works in catalog mode. With the reader enabled, **Test approved panels** runs the saved plans sequentially and reports column names and row counts. It excludes changed or unapproved plans. A successful reader test does not verify a particular member's browser session.

### Interactive setup

This optional mode starts disconnected. Existing static configurations keep their behavior. Set up OAuth and run the migrations in [Installation](#installation) first. Then replace only the connector block using the example below. Create a separate private Fernet key once using the cryptography library and file mode 0600. Keep it outside the database. Omit the reader key to disable protected reading.

```python
GRAFANA_CONNECTOR = {
    "CLIENT_ID": "aa-grafana",
    "AUTO_SYNC": False,
    "SETUP": {
        "PUBLIC_URL": "https://grafana.example.org",
        "API_URL": "http://127.0.0.1:3000",
        "ORG_ID": 1,
        "TOKEN": Path("/etc/allianceauth/grafana.token").read_text().strip(),
        "READER_KEY": Path("/etc/allianceauth/grafana-reader.key").read_bytes().strip(),
    },
}
```

Schedule `python manage.py grafana_sync --apply --if-connected` once a minute. It exits without a Grafana request while paused or in catalog-only mode. Enter the pinned public URL and organization in **Server**. **Test connection** reads the catalog without saving. **Connect server** defaults to catalog only. Enable member login and synchronization explicitly. Pausing erases the stored reader credential and approvals, while leaving existing Grafana ACLs and sessions in place.

### Protected reading

Use a separate [service account](https://grafana.com/docs/grafana/latest/administration/service-accounts/) with organization read and source query permissions and no write access. Grafana 13.3.1's default **Viewer** role works for this service account, including with default alerting. Keep member roles at **None** and restrict the reader to the required sources where supported. Generate the reader token in Grafana. Enter it under **Server**, then review the saved queries per dashboard in **Sources**. Select only results safe for every assigned reader, including raw columns hidden by Grafana. A changed request requires approval again. No user or group receives a source grant.

Members open the original dashboard in Grafana. Install the [private query fallback](docs/native.md) on the Grafana reverse proxy. It handles denied panel queries only. It checks the Grafana session, AA grants, team membership and saved query before returning native frames. Saved filters and time restrictions apply. Direct data-source access stays disabled for the member. Read [security and limitations](SECURITY.md) before enabling it.

### Delete a managed account

With interactive setup active and synchronized, an AA superuser opens **Accounts → account → Delete Grafana account**. Confirm the numeric Grafana ID and enter Grafana server administrator credentials for this operation. The connector does not save these credentials. The [Grafana Admin API](https://grafana.com/docs/grafana/latest/developer-resources/api-reference/http-api/api-legacy/admin/) requires Basic authentication. A service token is insufficient.

The connector checks the bound OAuth identity, single organization and unprivileged role, deletes the remote account and checks that it is gone before removing the link and its dedicated OAuth credentials. Failed checks retain the link. The AA user and assignments remain. Revoke the service permission as well to prevent a new opt-in. No bulk deletion or automatic account deletion occurs.

### Upgrade from 0.1, 0.2 or 0.3

Back up the AA database and configuration, install the new package, run `python manage.py migrate grafana_connector` and `python manage.py collectstatic --noinput`, then reload the AA web and task processes. For 0.3 installations, install the private query fallback before switching away from the previous AA reader. Existing profiles stay available. No grant is created by the migration. On a clean installation, follow the full setup below.

## Access model

| In Alliance Auth | In Grafana |
| --- | --- |
| Can connect to Grafana | The member can opt in from Services and sign in through Generic OAuth with PKCE. |
| Access profile, for example Logistics | A dedicated team, created on the first write sync with an enabled rule. |
| Dashboard or folder rule | View or Edit permission for that team only. |
| Permission removed | Membership is removed on reconciliation if no other assignment provides it. |
| Service disconnected or AA user deleted | Sign-in through the connector stops. Reconciliation removes managed memberships and retains the Grafana account. |

The connector reads the native permissions assigned to the member, their groups and their AA state. This applies equally to superusers. Administration alone never grants sign-in or dashboard access. No group or dashboard database is copied. A generated opaque identifier and a synthetic `@grafana.invalid` address keep identities separate from local logins. Existing Grafana accounts are **never matched by character name or real email**, even if they belong to the same person. When upgrading, review existing superuser assignments before the next sync. It revokes memberships that depended solely on implicit superuser permissions.

**Scope matters.** A new user receives the organization role `None`. A dashboard permission does not automatically allow queries against its data sources. Use the [private query fallback](docs/native.md) for approved panels on shared sources. Check [Grafana data source security](https://grafana.com/docs/grafana/latest/administration/data-source-management/) before rolling out. This connector never grants the Viewer organization role, permissions to data sources or server admin rights.

## Installation

This release candidate targets self-hosted **Alliance Auth 5.7**, Django 5.2, Redis and Grafana with the individual team permission API. Integration tested on Python 3.12, AA 5.7.1, Django 5.2.20 and Grafana 13.3.1. Use one organization and a **dedicated** Generic OAuth provider. Back up your settings and databases. Keep a working local Grafana administrator session in a separate browser.

1. In the Alliance Auth virtual environment, install a reviewed Git revision. For production, replace `main` with a commit SHA.

```sh
python -m pip install "aa-grafana-connector @ git+https://github.com/Erkaek/aa-grafana-connector.git@main"
```

2. Create a dedicated Grafana service account in the target organization and store its token in a file readable only by the AA service. See [the required actions](SECURITY.md). Do not use a personal login. Set the following in `local.py`. If Django OAuth Toolkit is already configured, add the new scope to the current configuration and preserve settings for existing clients. Register each app once.

```python
from pathlib import Path

INSTALLED_APPS += ["oauth2_provider", "grafana_connector"]
APPS_WITH_PUBLIC_VIEWS = [*globals().get("APPS_WITH_PUBLIC_VIEWS", []), "grafana_connector_api"]
OAUTH2_PROVIDER = {
    "SCOPES": {"grafana": "Connect to Grafana"},
    "PKCE_REQUIRED": True,
    "ACCESS_TOKEN_EXPIRE_SECONDS": 300,
    "REFRESH_TOKEN_EXPIRE_SECONDS": 600,
}
GRAFANA_CONNECTOR = {
    "PUBLIC_URL": "https://grafana.example.org",
    "API_URL": "https://grafana.example.org",
    "ORG_ID": 1,
    "CLIENT_ID": "aa-grafana",
    "TOKEN": Path("/etc/allianceauth/grafana.token").read_text().strip(),
    "ENABLED": False,
    "APPLY": False,
    "AUTO_SYNC": False,
}
```

Only the two OAuth machine endpoints are excluded from AA browser login. They still require a valid OAuth grant or bearer token. Use HTTPS. Plain HTTP is accepted only on loopback. Keep the public URL identical to Grafana's root URL without its trailing slash. The optional API URL can point to the local listener.

3. Run these commands from the AA project directory. The private file must be new. Copy its contents to the Grafana server through a protected channel. DOT hashes the database copy at creation.

```sh
python manage.py check
python manage.py migrate oauth2_provider
python manage.py migrate grafana_connector
python manage.py collectstatic --noinput
python manage.py grafana_setup --secret-file /secure/path/new-client.secret
python manage.py grafana_sync
```

4. Configure [Grafana Generic OAuth](https://grafana.com/docs/grafana/latest/setup-grafana/configure-access/configure-authentication/generic-oauth/). Adapt the public URLs and secret path. Preserve the existing local login and leave insecure email lookup disabled. The example uses the default organization, ID 1. The token, auto-assigned organization and connector must all point to the same organization.

```ini
[server]
root_url = https://grafana.example.org/

[auth.generic_oauth]
enabled = true
name = Alliance Auth
allow_sign_up = true
auto_login = false
client_id = aa-grafana
client_secret = $__file{/secure/path/new-client.secret}
scopes = grafana
use_pkce = true
use_refresh_token = false
auth_url = https://auth.example.org/grafana-connector/authorize/
token_url = https://auth.example.org/grafana-connector/oauth/token/
api_url = https://auth.example.org/grafana-connector/oauth/userinfo/
login_attribute_path = login
name_attribute_path = name
email_attribute_path = email
role_attribute_path = role
role_attribute_strict = true
allow_assign_grafana_admin = false
```

5. Reload Grafana and AA using your normal deployment procedure. Confirm the local administrator can still log in. Set `ENABLED=True` to allow sign-in. Keep `APPLY=False` for preview. Enabling OAuth allows account creation even in preview. Set `APPLY=True` only after reviewing `python manage.py grafana_sync`. Reload AA processes when settings change.

6. **Schedule reconciliation**. Either run `python manage.py grafana_sync --apply` every minute as the AA user or use Celery Beat with the following entry in `local.py`. For Celery, set `AUTO_SYNC=True` to request earlier updates on service and permission changes. Restart web, workers and Beat. Schedule `python manage.py cleartokens` daily with retention agreed for all DOT clients.

```python
CELERYBEAT_SCHEDULE["grafana_connector_sync"] = {
    "task": "grafana_connector.tasks.sync",
    "schedule": 60.0,
}
```

## Optional advanced profiles

1. Open **Admin → Grafana → Access profiles** and create *Logistics*. This creates a permission named *Grafana | Logistics*.
2. Open **Dashboard and folder access**. Choose the profile, a resource from the live catalog and **View**. Add a second rule for any resource needing **Edit**.
3. In the regular AA group, user or state editor, grant **Can connect to Grafana** and **Grafana | Logistics**. Use an ordinary pilot for testing. Profiles are additive and folder rights are inherited.
4. Sign in as that pilot in a separate browser, open **Services → Grafana → Connect**, then wait for the next sync and refresh Grafana. Check an allowed dashboard, a forbidden one and a real panel query. Remove the profile permission and verify access disappears.
5. To change the target, disable the old rule and create another. Reuse disabled rules for the same pair. The connector keeps references for safe revocation. Never repurpose its teams manually.

## Maintenance and removal

Monitor command exit status or Celery errors. A failed request can leave earlier grants in place until the next successful run. On an incident, prevent new sign-ins, remove the affected managed team access in Grafana if necessary and verify effective rights. Revocation does not close an existing Grafana session.

To retire the service, set `ENABLED=False`, keep `APPLY=True` temporarily, reload AA and run `grafana_sync --apply` followed by `grafana_sync`. Verify no remaining actions or errors. Disable the scheduler and the dedicated OAuth provider, revoke the service token and remove the app from settings. Preserve the mapping tables for recovery. Never uninstall a shared OAuth provider used by other services.

## Development

```sh
python -m pip install -e '.[test]'
python -m django test tests --settings=tests.settings
python -m django makemigrations grafana_connector --check --dry-run --settings=tests.settings
ruff check .
ruff format --check .
python -m build
```

Tests use an isolated SQLite database, in-memory broker and mocked external APIs. The implementation uses [AA service hooks](https://allianceauth.readthedocs.io/en/latest/development/custom/integrating-services.html), Django permissions and [Django OAuth Toolkit](https://django-oauth-toolkit.readthedocs.io/). The package is distributed under the MIT license.
