# Changelog

## 0.5.0rc1

- Separate administration from member access. Sign-in, managed team membership and protected reads require explicit user, group or state permissions, including for AA superusers.
- Preview member-level changes before saving assignments or running a manual synchronization. Recheck signed plans on confirmation, including the folder hierarchy and overlapping grants.
- Compare saved approvals with current panel definitions. Explain incompatible queries and allow superusers to test unchanged approved queries without displaying row values.
- Audit visible role, team, individual and inherited rights, approved sources and effective source permissions. Mark missing evidence and time-limited observations. No migration or new stylesheet is required.

## 0.4.0rc3

- Accept the four read-only alerting actions returned by the Grafana 13.3.1 Viewer role. Keep rejecting write actions, unrelated list/get actions and absent or malformed data-source query scopes.
- Cover the reader setup form with regression tests. No migration or member permission changes.

## 0.4.0rc2

- Reuse the host admin's forms, tables, submit row, deletion confirmation and theme. Remove inline style blocks and custom icons. Load a small layout stylesheet only for active catalogs.
- Use Alliance Auth's Bootstrap components for the member links. Run `collectstatic` when upgrading.

## 0.4.0rc1

- Open dashboards in Grafana and retire the AA results page. Add a private reverse proxy fallback for approved native panels, with live session and assignment checks.
- Allow a superuser to delete one verified, connector-managed Grafana account and its link after explicit confirmation. Preserve the AA user and group permissions.
- Add a French confirmation screen, mobile and dark styles, deployment instructions and tests. No schema changes since 0.3.

## 0.3.0rc1

- Move configuration, permissions, source review, accounts, profiles and rules into Alliance Auth administration.
- Add an optional disconnected first-run flow, a read-only catalog test and a scheduler that skips paused installations.
- Add a protected result viewer for approved Grafana panel queries with live membership checks. Member accounts receive no source grants.
- Improve dark, light and mobile layouts, preserve existing accounts and redirect the former management page.

## 0.2.0rc1

- Add a live, paginated Grafana catalog in the AA menu with direct group and member assignments.
- Add a searchable member dashboard page, inherited access explanations, source identifiers and a change review.
- Record changes in the Django admin log, report sync status and support manual reconciliation.
- Keep existing custom profiles independent from generated single-resource permissions.
- Add the staff permission `grafana_connector.manage_access` and a nullable unique key for automatic rules.

## 0.1.0rc1

- Alliance Auth Services card with opt-in Generic OAuth login and PKCE.
- Native permissions for individual users, groups and states.
- Live dashboard and folder picker with View and Edit grants.
- Dedicated teams, preview, periodic reconciliation and revocation without deleting accounts.
- English and French UI, operator guides and test suite.
