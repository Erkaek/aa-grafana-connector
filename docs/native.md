# Protected panels inside Grafana

Members open the original dashboard on the Grafana host. Grafana renders the results and applies the dashboard's transformations. AA holds assignments and fingerprints. The former AA results view is removed in 0.4.

## Requirements

Use the [interactive setup](../README.md#interactive-setup) with a dedicated Grafana OAuth provider, a trusted API endpoint, one organization, AA's existing Redis cache, HTTPS and the default `grafana_session` cookie. Set `SETUP["API_URL"]` to the trusted **direct** Grafana listener, for example `http://127.0.0.1:3000` on the same host. Keep Grafana at the root of its own origin. Never route connector API requests back through the fallback.

1. Keep member organization roles at `None`. Verify with a regular pilot that direct source queries are denied. Remove extra permissions before rollout. The fallback runs only on HTTP 403, so a native Grafana permission always keeps its normal behavior.
2. Run `grafana_connector.native_wsgi:application` privately with the same AA settings, virtual environment and package version as the AA web process. A systemd example follows. Adapt the project paths and users. Install Gunicorn in that environment if necessary.
3. Include [nginx-panels.conf](nginx-panels.conf) inside the Grafana HTTPS server block. Match the upstream URL, headers and security policies of your existing Grafana location. Keep the fallback internal, with no body or cookie logging, caching or public network listener. Preserve the HTTP method and body. Run `nginx -t` before a graceful reload.
4. Save a separate encrypted reader token in **Server**. In **Sources** check all returned columns, series labels and raw values. Approve only trusted saved panels for that dashboard. In **Access** assign the dashboard or a parent folder. Wait for team sync. Use a regular pilot to check the allowed graph and confirm an unassigned graph and a direct source request stay denied.
5. Verify revocation in AA. Further protected requests are refused as soon as the last effective assignment disappears. Data already sent to a browser cannot be recalled. Grafana's own navigation and ACLs follow the next sync.

### Example socket unit

Save as `aa-grafana-native.socket`.

```ini
[Unit]
Description=Private socket for approved Grafana panels

[Socket]
ListenStream=/run/aa-grafana-native.sock
SocketUser=allianceauth
SocketGroup=www-data
SocketMode=0660
RemoveOnStop=yes

[Install]
WantedBy=sockets.target
```

### Example service unit

Save as `aa-grafana-native.service`. Gunicorn inherits the socket from systemd.

```ini
[Unit]
Description=Approved Grafana panels
Requires=aa-grafana-native.socket
After=network.target aa-grafana-native.socket

[Service]
User=allianceauth
WorkingDirectory=/srv/allianceauth/myauth
Environment=DJANGO_SETTINGS_MODULE=myauth.settings.local
Environment=PYTHONDONTWRITEBYTECODE=1
ExecStart=/srv/allianceauth/venv/bin/gunicorn --workers 2 --threads 4 --timeout 45 grafana_connector.native_wsgi:application
Restart=on-failure
NoNewPrivileges=true
PrivateTmp=true
UMask=0077
```

Run `systemctl daemon-reload` then `systemctl enable --now aa-grafana-native.socket`. A GET to the private socket should return HTTP 403. Restart the private service on upgrades. To roll back, remove the Nginx include, validate and reload Nginx, then stop the service and disable its socket. Existing Grafana permissions are unchanged.

## Boundaries

The fallback requires the Grafana origin, authenticated OAuth session, correct organization, dashboard UID and numeric panel ID. It checks the AA identity and effective permission, Grafana team membership and permission, then rebuilds the exact approved request from Grafana. Browser targets must match the saved query and source. Browser-provided SQL, options and dates never execute through the reader. A changed plan requires a new review. Hidden fields, labels and pre-transformation values remain visible to recipients. The dashboard definition, including its query text, can be inspected by authorized readers.

Tested on Grafana 13.3.1 with the native MySQL and TestData plugins. Saved filters only. Time-sensitive queries require the stored rolling interval ending at `now` in seconds, minutes, hours, days or weeks. Dynamic variable queries, mixed sources, streaming panels, ad hoc queries and plugins using another API may fail closed. Responses are limited to 8 MiB, 200 frames, 160 fields per frame and 100,000 scalar values. See [security details](../SECURITY.md).
