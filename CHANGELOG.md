# Changelog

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
