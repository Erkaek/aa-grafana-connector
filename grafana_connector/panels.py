"""Build fixed, reviewable Grafana query requests from saved dashboard definitions.

No part of a member's HTTP request is interpolated into a target. Unsupported
variables or plugins make the entire corresponding panel ineligible.
"""

import json
import re
from hashlib import sha256

from django.utils.translation import gettext as _

from .client import UID, GrafanaError

VARIABLE = re.compile(r"\$\{(\w+)(?::(\w+))?\}|\$(\w+)")
SQL_MACROS = {
    "__timeFilter",
    "__timeFrom",
    "__timeTo",
    "__timeGroup",
    "__timeGroupAlias",
    "__time",
    "__timeEpoch",
    "__unixEpochFilter",
    "__unixEpochFrom",
    "__unixEpochTo",
}
RANGE = re.compile(r"now(?:-\d{1,5}[smhdwMy])?(?:/[smhdwMy])?|[0-9T:.\-+Z]{10,36}")
TYPES = {"mysql", "postgres", "mssql", "prometheus", "loki", "grafana-testdata-datasource"}


class Unsupported(ValueError):
    pass


def variables(dashboard):
    values = {}
    for item in dashboard.get("variables", dashboard.get("templating", {}).get("list", [])):
        var = item.get("spec", item)
        name = var.get("name")
        if not name or name.startswith("__") or name in values:
            raise Unsupported
        value = (var.get("current") or {}).get("value")
        if item.get("kind") == "ConstantVariable" or var.get("type") == "constant":
            value = var.get("query", value)
        values[name] = (value, var.get("allValue"))
    return values


def expand(text, values, plugin, period):
    def resolve(m):
        key = m[1] or m[3]
        fmt = m[2]
        if key in SQL_MACROS and not fmt and plugin in ("mysql", "postgres", "mssql"):
            return "$" + key
        if key in ("__interval", "__auto") and not fmt:
            return "1m"
        if key == "__range" and period.startswith("now-") and not fmt:
            return period[4:].split("/")[0]
        if key not in values:
            raise Unsupported
        value, all_value = values[key]
        options = value if isinstance(value, list) else [value]
        if options == ["$__all"]:
            if all_value is None:
                raise Unsupported
            return str(all_value)
        if not options or any(v is None or isinstance(v, (dict, list)) for v in options):
            raise Unsupported
        parts = [str(x) for x in options]
        if any(not x or len(x) > 512 or "\\" in x or "\x00" in x or "$" in x for x in parts):
            raise Unsupported
        if fmt == "sqlstring":
            return ",".join("'" + x.replace("'", "''") + "'" for x in parts)
        if fmt == "regex":
            escaped = [re.sub(r"([.^$*+?{}\[\]\\|()])", r"\\\1", v) for v in parts]
            return escaped[0] if len(parts) == 1 else "(" + "|".join(escaped) + ")"
        if len(parts) == 1 and (
            fmt == "raw" or (not fmt and re.fullmatch(r"-?\d+(?:\.\d+)?", parts[0]))
        ):
            return parts[0]
        raise Unsupported

    if not isinstance(text, str) or not text.strip() or "[[" in text:
        raise Unsupported
    return VARIABLE.sub(resolve, text)


def classic_panels(panels):
    for p in panels:
        yield p
        yield from classic_panels(p.get("panels", []))


def v2_panels(dashboard):
    for el in dashboard["elements"].values():
        if el.get("kind") != "Panel":
            continue
        p = el["spec"]
        targets = []
        for item in p["data"]["spec"]["queries"]:
            opts = item["spec"]
            q = opts["query"]
            targets.append(
                {
                    **q["spec"],
                    "hide": opts.get("hidden", False),
                    "refId": opts["refId"],
                    "datasource": {
                        "uid": (q.get("datasource") or {}).get("name"),
                        "type": q.get("group"),
                    },
                }
            )
        yield {"id": p["id"], "title": p.get("title", ""), "targets": targets}


def query(target, default, values, period):
    ds = target.get("datasource") or default
    if (
        not isinstance(ds, dict)
        or not UID.fullmatch(ds.get("uid") or "")
        or ds.get("type") not in TYPES
    ):
        raise Unsupported(_("Missing, dynamic or unsupported data source."))
    plugin = ds["type"]
    ref = target.get("refId")
    if not ref or not UID.fullmatch(ref):
        raise Unsupported
    result = {
        "datasource": {"type": plugin, "uid": ds["uid"]},
        "refId": ref,
        "intervalMs": 60000,
        "maxDataPoints": 800,
    }
    if plugin in ("mysql", "postgres", "mssql"):
        if not (target.get("rawSql") or "").strip():
            raise Unsupported(_("Empty SQL query."))
        sql = expand(target.get("rawSql"), values, plugin, period)
        if not re.match(r"\s*(SELECT|WITH)\b", sql, re.I):
            raise Unsupported(_("Only SELECT or WITH queries are supported."))
        result.update(rawSql=sql, rawQuery=True, format=target.get("format", "table"))
    elif plugin in ("prometheus", "loki"):
        result["expr"] = expand(target.get("expr"), values, plugin, period)
        for key in (
            "instant",
            "range",
            "queryType",
            "format",
            "direction",
            "step",
            "interval",
            "legendFormat",
        ):
            if key in target:
                result[key] = target[key]
        if plugin == "loki":
            result["maxLines"] = min(500, int(target.get("maxLines") or 500))
    else:
        if target.get("scenarioId") != "csv_content" or not isinstance(
            target.get("csvContent"), str
        ):
            raise Unsupported
        result.update(scenarioId="csv_content", csvContent=target["csvContent"])
    return result


def period_seconds(payload):
    if not any("expr" in q or "$__" in q.get("rawSql", "") for q in payload["queries"]):
        return None
    period = re.fullmatch(r"now-(\d{1,5})([smhdw])", payload["from"])
    if not period or payload["to"] != "now" or not int(period[1]):
        raise Unsupported(_("Use a saved relative period ending now."))
    return int(period[1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[period[2]]


def build(uid, board, *, diagnostics=None):
    """Return a reviewable manifest. Its fingerprint binds the full executable plan."""
    if not UID.fullmatch(uid) or board.get("uid", uid) != uid:
        raise GrafanaError("Unexpected dashboard")
    bounds = board.get("timeSettings") or board.get("time") or {}
    start, end = bounds.get("from", "now-6h"), bounds.get("to", "now")
    if not RANGE.fullmatch(start) or not RANGE.fullmatch(end):
        raise Unsupported
    values = variables(board)
    items = v2_panels(board) if "elements" in board else classic_panels(board.get("panels", []))
    result = {}
    skipped = 0
    seen = set()
    for p in items:
        targets = [t for t in p.get("targets", []) if not t.get("hide")]
        key = str(p.get("id", ""))
        title = p.get("title") or f"#{key}"
        if not key and not targets:
            continue
        if not key.isdecimal() or len(key) > 10 or key in seen:
            raise Unsupported
        seen.add(key)
        if not targets:
            if diagnostics is not None and p.get("type") != "row":
                diagnostics.append(
                    {"id": key, "title": title, "empty": True, "reason": _("No visible query.")}
                )
            continue
        try:
            queries = [query(t, p.get("datasource"), values, start) for t in targets]
            if (
                len(queries) > 20
                or len({t["refId"] for t in queries}) != len(queries)
                or len({t["datasource"]["uid"] for t in queries}) != 1
            ):
                raise Unsupported(_("Mixed sources, duplicate references or too many queries."))
            payload = {"from": start, "to": end, "queries": queries}
            period_seconds(payload)
        except (TypeError, KeyError, ValueError, AttributeError) as exc:
            skipped += 1
            if diagnostics is not None:
                reason = (
                    str(exc)
                    if isinstance(exc, Unsupported) and exc.args
                    else _("Unsupported query or unresolved variable.")
                )
                diagnostics.append({"id": key, "title": title, "reason": reason})
            continue
        digest = sha256(
            json.dumps([uid, key, title, payload], sort_keys=True, allow_nan=False).encode()
        ).hexdigest()
        result[key] = {
            "id": key,
            "title": title,
            "payload": payload,
            "digest": digest,
            "source": queries[0]["datasource"],
        }
    return result, skipped


def fetch(api, uid, *, diagnostics=None):
    if not UID.fullmatch(uid):
        raise GrafanaError("Invalid resource")
    doc = api.request("GET", f"dashboards/uid/{uid}")["dashboard"]
    if doc.get("uid") != uid:
        raise GrafanaError("Unexpected dashboard")
    return build(uid, doc, diagnostics=diagnostics)


def review(api, uid, approvals):
    missing = []
    items, skipped = fetch(api, uid, diagnostics=missing)
    previous = approvals.get(uid, {})
    counts = {"approved": 0, "changed": 0, "pending": 0, "skipped": skipped}
    for key, row in items.items():
        row["approved"] = previous.get(key) == row["digest"]
        row["changed"] = key in previous and not row["approved"]
        counts["approved" if row["approved"] else "changed" if row["changed"] else "pending"] += 1
    removed = sorted(set(previous) - items.keys() - {p["id"] for p in missing})
    return items, {"counts": counts, "excluded": missing, "removed": removed}


def frames(response, payload):
    """Return bounded native frames without plugin metadata, SQL, links or errors."""
    results = {}
    remaining = 100000
    count = 0
    for q in payload["queries"]:
        ref = q["refId"]
        block = response["results"][ref]
        if block.get("error") or block.get("status", 200) != 200:
            raise GrafanaError("Panel unavailable")
        frames = []
        for frame in block.get("frames", []):
            schema = frame["schema"]
            fields = schema["fields"]
            columns = frame["data"]["values"]
            count += 1
            if not fields and not columns:
                continue
            if not fields or len(fields) != len(columns) or len(fields) > 160 or count > 200:
                raise GrafanaError("Unsupported data frame")
            remaining -= len(columns) * len(columns[0])
            if remaining < 0:
                raise GrafanaError("Panel too large")
            safe = {"refId": ref, "fields": []}
            if isinstance(schema.get("name"), str):
                safe["name"] = schema["name"]
            for field, column in zip(fields, columns, strict=True):
                if (
                    not isinstance(column, list)
                    or len(column) != len(columns[0])
                    or any(v is not None and type(v) not in (str, int, float, bool) for v in column)
                ):
                    raise GrafanaError("Unsupported data frame")
                item = {"name": field["name"], "type": field["type"]}
                labels = field.get("labels")
                if labels and all(isinstance(v, str) for v in labels.values()):
                    item["labels"] = labels
                safe["fields"].append(item)
            frames.append({"schema": safe, "data": {"values": columns}})
        results[ref] = {"status": 200, "frames": frames}
    return {"results": results}
