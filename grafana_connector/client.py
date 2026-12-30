"""Small, deliberately restricted client for one Grafana organization."""

import json
import re

import requests
from django.core.exceptions import ImproperlyConfigured

from . import conf

UID = re.compile(r"[a-zA-Z0-9_-]{1,80}")


class GrafanaError(Exception):
    """Safe for logs. Never include request headers or response bodies."""


class Grafana:
    def __init__(self, *, site=None, token=None):
        if site is None:
            self.base = conf.base_url(api=True) + "/api/"
            self.org = conf.option("ORG_ID", 1)
            token = conf.option("TOKEN") if token is None else token
        else:
            self.base = conf.validate_url(site.get("API_URL") or site["PUBLIC_URL"]) + "/api/"
            self.org = site["ORG_ID"]
            token = site.get("TOKEN") if token is None else token
        if not token:
            raise ImproperlyConfigured("Set a Grafana service account token.")
        self.session = requests.Session()
        self.session.trust_env = False
        self.session.headers.update({"Authorization": "Bearer " + token})

    def request(self, method, path, **kwargs):
        try:
            if path == "ds/query":
                # Bound the decoded response before materializing frames in an AA worker.
                with self.session.request(
                    method,
                    self.base + path,
                    timeout=(3, 10),
                    allow_redirects=False,
                    stream=True,
                    **kwargs,
                ) as response:
                    if response.status_code != 200:
                        raise GrafanaError("Panel query unavailable")
                    data = bytearray()
                    for chunk in response.iter_content(65536):
                        data.extend(chunk)
                        if len(data) > 8 * 1024 * 1024:
                            raise GrafanaError("Panel response too large")
                    return json.loads(data)
            response = self.session.request(
                method, self.base + path, timeout=(3, 10), allow_redirects=False, **kwargs
            )
            if not 200 <= response.status_code < 300:
                raise GrafanaError(f"{method} {path} returned HTTP {response.status_code}")
            return response.json() if response.content else {}
        except (requests.RequestException, ValueError):
            raise GrafanaError(f"{method} {path} failed or returned invalid JSON") from None

    def check_org(self):
        if self.request("GET", "org").get("id") != self.org:
            raise GrafanaError("Unexpected Grafana organization")

    def catalog(self):
        for item in self.resources():
            yield (
                item["kind"],
                item["uid"],
                " / ".join(filter(None, [item["parent_title"], item["title"]])),
            )

    def resources(self):
        self.check_org()
        seen = set()
        for kind, type_name in [("folder", "dash-folder"), ("dashboard", "dash-db")]:
            for page in range(1, 101):
                rows = self.request(
                    "GET", "search", params={"type": type_name, "page": page, "limit": 500}
                )
                for item in rows:
                    if UID.fullmatch(item["uid"]) and not item.get("isDeleted"):
                        key = f"{kind}:{item['uid']}"
                        if key in seen or item.get("orgId", self.org) != self.org:
                            raise GrafanaError("Duplicate or unexpected Grafana resource")
                        seen.add(key)
                        yield {
                            "key": key,
                            "kind": kind,
                            "uid": item["uid"],
                            "title": item["title"],
                            "parent_title": item.get("folderTitle", ""),
                            "parent": item.get("folderUid", "") or "",
                        }
                if len(rows) < 500:
                    break
            else:
                raise GrafanaError("Catalog pagination limit exceeded")

    def users(self):
        results = {}
        for page in range(1, 1001):
            batch = self.request("GET", "org/users/search", params={"page": page, "perpage": 500})
            for user in batch["orgUsers"]:
                if user["orgId"] != self.org or user["login"] in results:
                    raise GrafanaError("Unexpected organization or duplicate login")
                results[user["login"]] = user
            if len(results) == batch["totalCount"]:
                return results
            if not batch["orgUsers"]:
                break
        raise GrafanaError("Incomplete Grafana organization inventory")

    def create_team(self, name):
        return int(self.request("POST", "teams", json={"name": name})["teamId"])

    def members(self, profile):
        path = f"teams/{int(profile.team_id)}"
        team = self.request("GET", path)
        if (
            team["orgId"] != self.org
            or team["id"] != profile.team_id
            or team["name"] != profile.team_name
            or team.get("isProvisioned")
        ):
            raise GrafanaError("Team ownership check failed")
        return {member["userId"] for member in self.request("GET", path + "/members")}

    def membership(self, team_id, user_id, add):
        path = f"teams/{int(team_id)}/members"
        if add:
            self.request("POST", path, json={"userId": int(user_id)})
        else:
            self.request("DELETE", path + f"/{int(user_id)}")

    @staticmethod
    def resource(grant):
        if grant.kind not in ("dashboard", "folder") or not UID.fullmatch(grant.uid):
            raise GrafanaError("Invalid resource")
        return f"{grant.kind}s/{grant.uid}"

    def level(self, grant, team_id):
        self.resource(grant)
        prefix = "dashboards/uid" if grant.kind == "dashboard" else "folders"
        entries = self.request("GET", f"{prefix}/{grant.uid}/permissions")
        for entry in entries:
            if entry.get("teamId") == team_id and not entry.get("inherited", False):
                return entry["permissionName"]
        return ""

    def set_level(self, grant, team_id, level):
        # This endpoint changes only the specified team. Never submit a full ACL.
        if level not in ("View", "Edit", ""):
            raise GrafanaError("Invalid permission")
        path = f"access-control/{self.resource(grant)}/teams/{int(team_id)}"
        self.request("POST", path, json={"permission": level})
        if self.level(grant, team_id) != level:
            raise GrafanaError("Permission could not be verified")
