# Security and deployment boundaries

Use a dedicated service account and a private token for a single Grafana organization. Keep secrets out of source control, URLs, screenshots and logs. Rotate keys through the Grafana service account UI. Never send tokens in public issues.

## Grafana API permissions

The integration was exercised with these actions on Grafana 13.3.1. Scope dashboard and folder actions to the intended catalog where possible. Individual actions depend on Grafana edition and deployment.

| Actions | Scope |
| --- | --- |
| `orgs:read` | Current organization |
| `org.users:read` | `users:*` |
| `teams:create` | Current organization |
| `teams:read`, `teams.permissions:read`, `teams.permissions:write` | Connector teams, including newly created ones |
| `dashboards:read`, `dashboards.permissions:read`, `dashboards.permissions:write` | Managed dashboard UIDs |
| `folders:read`, `folders.permissions:read`, `folders.permissions:write` | Managed folders and required parents |

Grafana editions without custom RBAC may require an organization administrator token for these operations. Such a token has substantially broader powers than the code uses. Consider an isolated organization or a restricted API gateway. Never configure a permanent server administrator credential. For manual deletion only, a superuser supplies server administrator credentials once over HTTPS. Disable form-body logging, tracing and debug pages. The connector sends them only to the pinned API without redirects. The connector uses the targeted team permission endpoint. A missing endpoint or an unexpected team name is an error. It never falls back to replacing an entire permissions list.

## Access diagnostics

The optional per-member [Grafana permissions API](https://grafana.com/docs/grafana/latest/developer-resources/api-reference/http-api/api-legacy/access_control/) requires the appropriate license and `users.permissions:read` for the selected user. Extra team checks require reading the relevant team memberships. Missing visibility must be treated as an incomplete audit. A verified panel session can supply a dated fallback using its own current-user permissions endpoint. Configure a shared private Django cache for the web and reader processes. Only source actions and scopes are retained for up to five minutes, keyed to the server revision and bound identity. These observations are never used to authorize a request. Queries accepted directly by Grafana do not pass through the fallback.

AA superusers require explicit service and profile permissions. Review all current grants before enabling scheduled reconciliation on upgrade. The manual preview covers managed teams. A separate admin action, scheduler run or remote ACL edit can still change access. The assignment preview applies to the connector's Access page. Native AA group, state and profile editors keep their existing behavior.

## Trust boundaries

- Keep local logins available. Do not share a Generic OAuth provider that is already in use. Leave `oauth_allow_insecure_email_lookup` off and reserve the `aa-` namespace and `grafana.invalid` addresses.
- Grant AA admin rights to edit profiles and rules only to trusted staff. Anyone able to change a profile's rules can expand access for all its holders. The standard AA admin handles assignments. Removing a single assignment does not override permissions inherited from other sources.
- Service activation is voluntary. Disabling an individual service connection is reversible by anyone still holding the base permission. Remove **Can connect to Grafana** for a lasting restriction. Do not give superuser status to test pilots.
- Manual grants, public links, anonymous access, snapshots, other organizations, legacy accounts and active sessions are outside the connector. Never add manual members to its teams. An unknown member suspends managed grants, leaving that member untouched.
- The organization role is `None`. Check data source access separately. Keep direct source grants disabled when using protected panels. The proxy cannot constrain rights Grafana already grants. Enforce database restrictions at the source. Dashboard filters and hidden panels cannot protect a database.
- Schedule reconciliation even with event-driven updates. A scheduler outage can delay revocation. Use shared Redis for the lock. Investigate errors before restoring automatic writes.
- Restore the connector database and Grafana from consistent backups. A lost team identifier cannot be recovered by guessing its name.

## Optional console and protected reading

- The operator pins the public origin, API URL, organization and catalog credential in settings. The browser cannot supply a network destination. The initial server form is blank. Testing does not persist activation. Use a single deployment and organization per AA database. Keep TLS enabled except for a trusted loopback hop.
- Server setup and query review require trusted staff superusers. Use a separate, least-privileged service account for queries. Keep its Fernet key outside the database, separate from the catalog token. Prevent request-body logging. Revoking a reader token in Grafana is independent of forgetting the encrypted copy in AA.
- Reader setup checks effective permissions, including a nonempty data-source query scope. Alongside `:read`, `datasources:query` and `plugins.app:access`, Grafana 13.3.1 Viewer includes four [alerting reads](https://grafana.com/docs/grafana/latest/alerting/set-up/configure-rbac/). The connector recognizes those exact actions only. It never grants them to members. The check runs when saving the token. Audit the service account after any role changes.
- Approvals cover the entire result set of a fixed request, **including hidden values before transformations**. Inspect the complete saved query, its source, variables and time range. Use explicit columns, avoid wildcards and constrain the database user to read-only views. The SQL prefix check is a compatibility filter. Security relies on trusted approval, source privileges and server-built requests. Treat Grafana source configuration, ownership of dashboard UIDs and all referenced database views as trusted. Revoke approvals before repurposing them.
- The reader executes no browser-supplied SQL, query model, time range or variable input. Browser queries are compared to saved targets. Query plans are rebuilt from the stored dashboard at read time. Their fingerprints include dashboard and panel identifiers, title, source, resolved query and time bounds. AA also checks the active member, identity, team and grant. Requests use the [Grafana query API](https://grafana.com/docs/grafana/latest/developer-resources/api-reference/http-api/api-legacy/data_source/#query-a-data-source). No native data-source ACLs are added.
- Supported requests include explicit MySQL, PostgreSQL and MSSQL raw SELECT or WITH queries, a subset of Prometheus and Loki expressions, and inline TestData CSV. Values use saved selections and a fixed one-minute interval. Some macros, panels, dynamic variables, mixed sources, expressions and plugins are unsupported. The [private fallback](docs/native.md) returns bounded native frames with values, field names and labels. Grafana applies transformations and overrides on the client. Dashboard readers can inspect dashboard definitions. They may also see source names or metadata. Never place secrets in them.
- The admin uses the native Django staff checks. The integration does not restrict unrelated manual Grafana access. Pausing stops future scheduled changes and clears local reader credentials and approvals. Revoke existing remote grants and sessions separately when needed.

## Explicit account deletion

Only active staff superusers outside impersonation may confirm a linked account with a signed, five-minute form, CSRF check and typed ID. A Redis lock serializes the operation with sync. The target must have the recorded ID, login, synthetic email, Generic OAuth identity, a single matching organization and role `None`. Local, provisioned and administrator accounts are excluded. Deletion is irreversible. The remote API and AA database cannot share a transaction. If a timeout or crash interrupts confirmation, verify the remote identity before any recovery. A failed verification keeps the AA link. No AA account is removed.

Report security problems privately to the repository owner. Include affected versions and redacted impact details.
