"""Account-scoped observed model consumption, separate from provider billing."""

from collections import Counter
from datetime import UTC, datetime, timedelta
from time import time
from zoneinfo import ZoneInfo


class UsageMeter:
    """Store server-observed Agent attempts without prompts, secrets or guessed costs.

    Each root/child execution has a unique ID. Unknown token counts remain NULL;
    retries of a receipt cannot double count. Earlier requests are not invented.
    """

    def __init__(self, database):
        self.db = database
        database.execute("""CREATE TABLE IF NOT EXISTS model_usage (
            tenant_id TEXT NOT NULL,user_id TEXT NOT NULL,run_id TEXT NOT NULL,
            model TEXT NOT NULL,status TEXT NOT NULL,prompt_tokens INTEGER,
            completion_tokens INTEGER,created_at DOUBLE PRECISION NOT NULL,
            PRIMARY KEY(tenant_id,run_id))""")
        database.execute("""CREATE INDEX IF NOT EXISTS idx_model_usage_owner
            ON model_usage(tenant_id,user_id,created_at)""")

    def record(
        self, principal, run_id, model, status, prompt_tokens, completion_tokens
    ):
        """Persist one observed completion; unreported/invalid counts stay unknown."""

        def count(value):
            return value if type(value) is int and value >= 0 else None

        self.db.execute(
            """INSERT INTO model_usage VALUES(?,?,?,?,?,?,?,?)
            ON CONFLICT(tenant_id,run_id) DO NOTHING""",
            (
                principal.tenant_id,
                principal.user_id,
                run_id,
                model,
                status,
                count(prompt_tokens),
                count(completion_tokens),
                time(),
            ),
        )

    def summary(self, principal, timezone="Asia/Shanghai", *, now=None):
        """Return current-month consumption and 365 daily activities in the requested zone.

        Conversation counts use persisted workspace records/turns. Token totals
        include only this meter's observations, including child executions;
        provider connection tests and pre-meter historical calls are excluded.
        """
        zone = ZoneInfo(timezone)
        current = datetime.fromtimestamp(time() if now is None else now, zone)
        month = current.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        start_day = current.date() - timedelta(days=364)
        lower = datetime.combine(start_day, datetime.min.time(), zone).timestamp()
        upper = current.timestamp()
        identity = (principal.tenant_id, principal.user_id)
        observations = self.db.fetch_all(
            "SELECT * FROM model_usage WHERE tenant_id=? AND user_id=? AND created_at>=? AND created_at<=?",
            (*identity, lower, upper),
        )
        turns = self.db.fetch_all(
            """SELECT r.created_at FROM workspace_runs r JOIN workspace_records c ON c.id=r.record_id
            WHERE c.tenant_id=? AND c.owner_id=? AND c.kind='chat' AND r.created_at>=? AND r.created_at<=?""",
            (*identity, lower, upper),
        )
        chat_count = self.db.fetch_all(
            """SELECT COUNT(*) AS total FROM workspace_records WHERE tenant_id=? AND owner_id=?
            AND kind='chat' AND created_at>=? AND created_at<=?""",
            (*identity, month.timestamp(), upper),
        )[0]["total"]
        monthly = [
            row for row in observations if row["created_at"] >= month.timestamp()
        ]
        # Daily activity is sent chat turns, not token or tool-call counts.
        daily = Counter(
            datetime.fromtimestamp(row["created_at"], zone).date().isoformat()
            for row in turns
        )
        first = self.db.fetch_all(
            "SELECT MIN(created_at) AS first FROM model_usage WHERE tenant_id=? AND user_id=?",
            identity,
        )[0]["first"]
        return {
            "timezone": timezone,
            "month": month.strftime("%Y-%m"),
            "generated_at": datetime.fromtimestamp(upper, UTC).isoformat(),
            "chats": chat_count,
            "turns": sum(row["created_at"] >= month.timestamp() for row in turns),
            "active_days": sum(
                value > 0
                for day, value in daily.items()
                if day >= month.date().isoformat()
            ),
            "model_attempts": len(monthly),
            "prompt_tokens": sum(row["prompt_tokens"] or 0 for row in monthly),
            "completion_tokens": sum(row["completion_tokens"] or 0 for row in monthly),
            "unknown_usage": sum(
                row["prompt_tokens"] is None or row["completion_tokens"] is None
                for row in monthly
            ),
            "metered_since": datetime.fromtimestamp(first, UTC).isoformat()
            if first is not None
            else None,
            "daily": {
                (start_day + timedelta(days=index)).isoformat(): daily.get(
                    (start_day + timedelta(days=index)).isoformat(), 0
                )
                for index in range(365)
            },
        }
