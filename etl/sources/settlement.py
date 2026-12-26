"""Settled-bar guard for daily market feeds (config-driven).

A daily feed also serves the bar of the session that is still trading. The bulk ingest
path is ``ON CONFLICT DO NOTHING``, so an unfinished bar would be stored as that day's
close and never corrected. The scheduled job cannot be relied on to run after the close
(cron start times drift by many hours), so the connector itself must drop such bars; the
next run picks the date up from its lookback window once the session has settled.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class SessionClose:
    """Exchange-local time at which a trading date's bar is final."""

    timezone: str
    close_time: time

    def is_settled(self, bar_date: date, now: datetime) -> bool:
        """True iff the ``bar_date`` session has closed at ``now`` (timezone-aware).

        Weekend dates never settle: an evening session opened on Sunday belongs to
        Monday's trading date, and the feed only labels it Sunday while it is live.
        """
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        if bar_date.weekday() >= 5:
            return False
        return now >= datetime.combine(bar_date, self.close_time, tzinfo=ZoneInfo(self.timezone))
