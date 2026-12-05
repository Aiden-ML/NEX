"""Organization analytics derived from persisted observations, never sample metrics."""

import json
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from time import time
from zoneinfo import ZoneInfo


class OrganizationAnalytics:
    """Read scoped aggregates for admins without returning private messages or prompts.

    Model usage covers the measurement ledger; tool/latency statistics cover
    retained workspace turns and scheduled tasks. A bounded sample is labeled
    explicitly when large histories exceed the interactive processing limit.
    """

    def __init__(self, database, is_admin, profiles):
        self.db, self.is_admin, self.profiles = database, is_admin, profiles

    def read(
        self, principal, days=30, timezone="Asia/Shanghai", user_id=None, *, now=None
    ):
        """Aggregate the requested period and optional member using current tenant membership."""
        if not self.is_admin(principal):
            raise PermissionError("Organization analytics requires an administrator")
        members = self.profiles.public_profiles(principal, user_id=user_id or None)
        if user_id and not members:
            raise ValueError("Analytics member must belong to this organization")
        zone = ZoneInfo(timezone)
        end = time() if now is None else now
        today = datetime.fromtimestamp(end, zone).date()
        first = today - timedelta(days=days - 1)
        start = datetime.combine(first, datetime.min.time(), zone).timestamp()
        owner_clause = " AND user_id=?" if user_id else ""
        params = (principal.tenant_id, start, end) + ((user_id,) if user_id else ())
        # Aggregate counts/tokens in SQL so large histories cannot fabricate small totals.
        model_rows = self.db.fetch_all(
            """SELECT model,COUNT(*) AS attempts,
            SUM(COALESCE(prompt_tokens,0)) AS input_tokens,
            SUM(COALESCE(completion_tokens,0)) AS output_tokens,
            SUM(CASE WHEN prompt_tokens IS NULL OR completion_tokens IS NULL THEN 1 ELSE 0 END) AS unknown_usage,
            SUM(CASE WHEN status IN ('endTurn','stopSequence','success') THEN 1 ELSE 0 END) AS completed
            FROM model_usage WHERE tenant_id=? AND created_at>=? AND created_at<=?"""
            + owner_clause
            + " GROUP BY model ORDER BY attempts DESC,model",
            params,
        )
        member_rows = self.db.fetch_all(
            """SELECT user_id,COUNT(*) AS attempts,
            SUM(COALESCE(prompt_tokens,0)) AS input_tokens,SUM(COALESCE(completion_tokens,0)) AS output_tokens,
            SUM(CASE WHEN prompt_tokens IS NULL OR completion_tokens IS NULL THEN 1 ELSE 0 END) AS unknown_usage
            FROM model_usage WHERE tenant_id=? AND created_at>=? AND created_at<=?"""
            + owner_clause
            + " GROUP BY user_id ORDER BY attempts DESC,user_id",
            params,
        )
        usages = self.db.fetch_all(
            "SELECT created_at,prompt_tokens,completion_tokens FROM model_usage WHERE tenant_id=? AND created_at>=? AND created_at<=?"
            + owner_clause
            + " ORDER BY created_at DESC LIMIT 10001",
            params,
        )
        workspace_params = (principal.tenant_id, start, end) + (
            (user_id,) if user_id else ()
        )
        workspace_clause = " AND c.owner_id=?" if user_id else ""
        runs = self.db.fetch_all(
            """SELECT r.id,r.status,r.result,r.created_at,r.finished_at,c.owner_id,c.kind FROM workspace_runs r
            JOIN workspace_records c ON c.id=r.record_id WHERE c.tenant_id=? AND r.created_at>=? AND r.created_at<=?"""
            + workspace_clause
            + " ORDER BY r.created_at DESC,r.id LIMIT 10001",
            workspace_params,
        )
        totals = self.db.fetch_one(
            """SELECT COUNT(*) AS attempts,SUM(CASE WHEN c.kind='chat' THEN 1 ELSE 0 END) AS messages,
            SUM(CASE WHEN r.status='succeeded' THEN 1 ELSE 0 END) AS succeeded,
            SUM(CASE WHEN r.status='partial' THEN 1 ELSE 0 END) AS partial,
            SUM(CASE WHEN r.status IN ('failed','interrupted') THEN 1 ELSE 0 END) AS failed
            FROM workspace_runs r JOIN workspace_records c ON c.id=r.record_id
            WHERE c.tenant_id=? AND r.created_at>=? AND r.created_at<=?"""
            + workspace_clause,
            workspace_params,
        )
        daily = {
            (first + timedelta(days=index)).isoformat(): {
                "messages": 0,
                "model_attempts": 0,
                "tokens": 0,
            }
            for index in range(days)
        }
        tool_groups = defaultdict(
            lambda: {
                "calls": 0,
                "success": 0,
                "partial": 0,
                "pending": 0,
                "unknown": 0,
                "failed": 0,
                "latencies": [],
            }
        )
        member_messages = defaultdict(int)
        latencies = []
        for row in usages[:10000]:
            day = datetime.fromtimestamp(row["created_at"], zone).date().isoformat()
            daily[day]["model_attempts"] += 1
            daily[day]["tokens"] += (row["prompt_tokens"] or 0) + (
                row["completion_tokens"] or 0
            )
        for row in runs[:10000]:
            if row["kind"] == "chat":
                day = datetime.fromtimestamp(row["created_at"], zone).date().isoformat()
                daily[day]["messages"] += 1
                member_messages[row["owner_id"]] += 1
            if row["finished_at"] is not None:
                latencies.append(
                    max(0, (row["finished_at"] - row["created_at"]) * 1000)
                )
            result = json.loads(row["result"]) if row["result"] else None
            for trace in (result or {}).get("response", {}).get("trace", []):
                if trace["tool_name"] == "model_generation":
                    continue
                metadata = trace.get("metadata") or {}
                name = trace["tool_name"]
                display = metadata.get("service_name") or metadata.get("name")
                key = (
                    f"{name} · {display}"
                    if isinstance(display, str) and display
                    else name
                )
                item = tool_groups[key]
                item["calls"] += 1
                status = trace.get("status")
                item[
                    "success"
                    if status == "success"
                    else "partial"
                    if status == "partial"
                    else "pending"
                    if status == "approval_required"
                    else "unknown"
                    if status == "unknown"
                    else "failed"
                ] += 1
                latency = trace.get("latency_ms")
                if type(latency) in (int, float) and latency >= 0:
                    item["latencies"].append(latency)

        def p95(values):
            if not values:
                return None
            ordered = sorted(values)
            return round(ordered[max(0, (95 * len(ordered) + 99) // 100 - 1)], 1)

        member_usage = {row["user_id"]: dict(row) for row in member_rows}
        return {
            "days": days,
            "timezone": timezone,
            "start": datetime.fromtimestamp(start, UTC).isoformat(),
            "end": datetime.fromtimestamp(end, UTC).isoformat(),
            "user_id": user_id,
            "summary": {
                **{key: value or 0 for key, value in dict(totals).items()},
                "model_attempts": sum(row["attempts"] for row in model_rows),
                "input_tokens": sum(row["input_tokens"] for row in model_rows),
                "output_tokens": sum(row["output_tokens"] for row in model_rows),
                "unknown_usage": sum(row["unknown_usage"] for row in model_rows),
                "active_members": len(member_messages),
                "p95_ms": p95(latencies),
            },
            "models": [dict(row) | {"id": row["model"]} for row in model_rows],
            "members": [
                {
                    key: member[key]
                    for key in ("id", "username", "name", "position", "avatar")
                }
                | {
                    "messages": member_messages[member["id"]],
                    **member_usage.get(
                        member["id"],
                        {
                            "attempts": 0,
                            "input_tokens": 0,
                            "output_tokens": 0,
                            "unknown_usage": 0,
                        },
                    ),
                }
                for member in members
            ],
            "daily": [{"date": day, **values} for day, values in daily.items()],
            "tools": [
                {
                    "id": name,
                    "name": name,
                    **{
                        key: value
                        for key, value in values.items()
                        if key != "latencies"
                    },
                    "p95_ms": p95(values["latencies"]),
                }
                for name, values in sorted(tool_groups.items())
            ],
            "sample_limited": len(runs) > 10000 or len(usages) > 10000,
        }
