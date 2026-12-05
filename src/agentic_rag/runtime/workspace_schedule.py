"""Validate workspace recurrence and calculate the next UTC execution time."""

from calendar import monthrange
from datetime import UTC, datetime, timedelta
from datetime import date as CalendarDate
from datetime import time as WallTime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, model_validator


class ScheduleRule(BaseModel):
    """Calendar rule evaluated in a named timezone with ISO weekdays 1 to 7."""

    model_config = ConfigDict(extra="forbid")
    frequency: Literal[
        "once", "daily", "weekdays", "weekends", "weekly", "monthly", "interval"
    ]
    time: WallTime = WallTime(9)
    timezone: str = Field(default="Asia/Shanghai", max_length=100)
    date: CalendarDate | None = None
    weekdays: tuple[Annotated[int, Field(ge=1, le=7)], ...] = Field(
        default=(), max_length=7
    )
    month_day: Annotated[int, Field(ge=1, le=31)] | Literal["last"] = 1
    every_hours: int = Field(default=1, ge=1, le=24)

    @model_validator(mode="after")
    def validate_rule(self):
        """Reject incomplete rules, offset-bearing wall times and invalid IANA zones."""

        try:
            ZoneInfo(self.timezone)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError("invalid schedule timezone") from exc
        if self.time.tzinfo is not None:
            raise ValueError("schedule time uses a local wall clock without offset")
        if self.frequency == "once" and self.date is None:
            raise ValueError("one-time schedules require a date")
        if self.frequency == "weekly" and not self.weekdays:
            raise ValueError("weekly schedules require weekdays")
        return self

    def _calendar_time(self, day: CalendarDate, zone: ZoneInfo) -> datetime | None:
        local = datetime.combine(day, self.time, zone)
        utc = local.astimezone(UTC)
        # Skip missing wall times during a DST jump; the first fold wins on repeat.
        return (
            utc
            if utc.astimezone(zone).replace(tzinfo=None) == local.replace(tzinfo=None)
            else None
        )

    def _includes(self, day: CalendarDate) -> bool:
        weekday = day.isoweekday()
        if self.frequency == "weekly":
            return weekday in self.weekdays
        if self.frequency == "weekdays":
            return weekday <= 5
        if self.frequency == "weekends":
            return weekday >= 6
        if self.frequency == "monthly":
            target = (
                monthrange(day.year, day.month)[1]
                if self.month_day == "last"
                else self.month_day
            )
            return day.day == target
        return True

    def next_due(self, after: float) -> float | None:
        """Find a due instant strictly beyond the supplied UTC epoch."""

        if self.frequency == "interval":
            return after + self.every_hours * 3600
        zone = ZoneInfo(self.timezone)
        if self.frequency == "once":
            assert self.date is not None
            target = self._calendar_time(self.date, zone)
            return target.timestamp() if target and target.timestamp() > after else None
        today = datetime.fromtimestamp(after, zone).date()
        for offset in range(64):
            candidate = today + timedelta(days=offset)
            if not self._includes(candidate):
                continue
            target = self._calendar_time(candidate, zone)
            if target and target.timestamp() > after:
                return target.timestamp()
        raise ValueError("no valid occurrence for the schedule")
