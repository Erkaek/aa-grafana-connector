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

Grafana editions without custom RBAC may require an organization administrator token for these operations. Such a token has substantially broader powers than the code uses. Consider an isolated organization or a restricted API gateway. Never give the connector server administrator credentials. The connector uses the targeted team permission endpoint. A missing endpoint or an unexpected team name is an error. It never falls back to replacing an entire permissions list.

## Trust boundaries

- Keep local logins available. Do not share a Generic OAuth provider that is already in use. Leave `oauth_allow_insecure_email_lookup` off and reserve the `aa-` namespace and `grafana.invalid` addresses.
- Grant AA admin rights to edit profiles and rules only to trusted staff. Anyone able to change a profile's rules can expand access for all its holders. The standard AA admin handles assignments. Removing a single assignment does not override permissions inherited from other sources.
- Service activation is voluntary. Disabling an individual service connection is reversible by anyone still holding the base permission. Remove **Can connect to Grafana** for a lasting restriction. Do not give superuser status to test pilots.
- Manual grants, public links, anonymous access, snapshots, other organizations, legacy accounts and active sessions are outside the connector. Never add manual members to its teams. An unknown member suspends managed grants, leaving that member untouched.
- The organization role is `None`. Check data source access separately. Where supported, grant only the needed query permissions to the relevant team. Enforce database restrictions at the source. Dashboard filters and hidden panels cannot protect a database.
- Schedule reconciliation even with event-driven updates. A scheduler outage can delay revocation. Use shared Redis for the lock. Investigate errors before restoring automatic writes.
- Restore the connector database and Grafana from consistent backups. A lost team identifier cannot be recovered by guessing its name.

## Optional console and protected reading

- The operator pins the public origin, API URL, organization and catalog credential in settings. The browser cannot supply a network destination. The initial server form is blank. Testing does not persist activation. Use a single deployment and organization per AA database. Keep TLS enabled except for a trusted loopback hop.
- Server setup and query review require trusted staff superusers. Use a separate, least-privileged service account for queries. Keep its Fernet key outside the database, separate from the catalog token. Prevent request-body logging. Revoking a reader token in Grafana is independent of forgetting the encrypted copy in AA.
- Approvals cover the entire result set of a fixed request, **including hidden values before transformations**. Inspect the complete saved query, its source, variables and time range. Use explicit columns, avoid wildcards and constrain the database user to read-only views. The SQL prefix check is a compatibility filter. Security relies on trusted approval, source privileges and server-built requests. Treat Grafana source configuration, ownership of dashboard UIDs and all referenced database views as trusted. Revoke approvals before repurposing them.
- No client SQL, query model, time range or variable input is accepted. Query plans are rebuilt from the stored dashboard at read time. Their fingerprints include dashboard and panel identifiers, title, source, resolved query and time bounds. AA also checks the active member, identity, team and grant. Requests use the [Grafana query API](https://grafana.com/docs/grafana/latest/developer-resources/api-reference/http-api/api-legacy/data_source/#query-a-data-source). No native data-source ACLs are added.
- Supported requests include explicit MySQL, PostgreSQL and MSSQL raw SELECT or WITH queries, a subset of Prometheus and Loki expressions, and inline TestData CSV. Values use saved selections and a fixed one-minute interval. Some macros, panels, dynamic variables, mixed sources, expressions and plugins are unsupported. The display limits rows and scalar values. No transformations, client filters or field overrides are applied.
- The admin uses the native Django staff checks. The integration does not restrict unrelated manual Grafana access. Pausing stops future scheduled changes and clears local reader credentials and approvals. Revoke existing remote grants and sessions separately when needed.

Report security problems privately to the repository owner. Include affected versions and redacted impact details.
