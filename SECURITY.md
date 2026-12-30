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

Report security problems privately to the repository owner. Include affected versions and redacted impact details.
