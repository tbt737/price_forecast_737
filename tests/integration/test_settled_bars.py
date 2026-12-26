"""Integration: a still-trading daily bar must never be stored as that day's close."""

from __future__ import annotations

from datetime import UTC, date, datetime, time

import pytest
from app.models import FactPriceDaily
from sqlalchemy import select
from sqlalchemy.orm import Session

from etl.backfill import backfill
from etl.ingest import build_connectors
from etl.ingestion.config import MacroSpec, PriceSpec, load_ingestion_config
from etl.sources.macro.yahoo_fx import MacroFxSource
from etl.sources.market.yahoo import YahooPriceSource
from etl.sources.settlement import SessionClose

NY_CLOSE = SessionClose("America/New_York", time(17, 0))
SPEC = PriceSpec("ALPHA", "INST1", "ZC=F", "USD", "manual", release_lag_days=1)


@pytest.mark.parametrize(
    ("bar", "now", "settled"),
    [
        (date(2026, 12, 16), datetime(2026, 12, 16, 9, 40, tzinfo=UTC), False),  # delayed cron, mid-session
        (date(2026, 12, 15), datetime(2026, 12, 16, 9, 40, tzinfo=UTC), True),
        (date(2026, 12, 16), datetime(2026, 12, 16, 21, 59, tzinfo=UTC), False),  # 16:59 EST
        (date(2026, 12, 16), datetime(2026, 12, 16, 22, 0, tzinfo=UTC), True),  # 17:00 EST
        (date(2026, 7, 15), datetime(2026, 7, 15, 21, 0, tzinfo=UTC), True),  # 17:00 EDT
        (date(2026, 12, 20), datetime(2026, 12, 21, 0, 52, tzinfo=UTC), False),  # Sunday evening session
        (date(2026, 12, 18), datetime(2026, 12, 21, 0, 52, tzinfo=UTC), True),
    ],
)
def test_is_settled(bar: date, now: datetime, settled: bool) -> None:
    assert NY_CLOSE.is_settled(bar, now) is settled


def test_is_settled_rejects_naive_now() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        NY_CLOSE.is_settled(date(2026, 12, 16), datetime(2026, 12, 16, 9, 40))


def test_partial_close_is_not_frozen_by_a_mid_session_run(seeded_session: Session) -> None:
    """Two runs on the append-only path: mid-session, then after the close."""

    def ingest(now: datetime, last_close: float) -> None:
        def fetch(ticker: str, period: str):
            return [{"date": date(2026, 12, 15), "close": 100.0}, {"date": date(2026, 12, 16), "close": last_close}]

        backfill(seeded_session, connectors=[YahooPriceSource([SPEC], fetch=fetch, session_close=NY_CLOSE, now=now)])

    def stored() -> dict[date, float]:
        rows = seeded_session.execute(select(FactPriceDaily.price_date, FactPriceDaily.value)).all()
        return {r.price_date: float(r.value) for r in rows}

    ingest(datetime(2026, 12, 16, 9, 40, tzinfo=UTC), last_close=97.0)
    assert stored() == {date(2026, 12, 15): 100.0}
    ingest(datetime(2026, 12, 17, 2, 0, tzinfo=UTC), last_close=103.0)
    assert stored() == {date(2026, 12, 15): 100.0, date(2026, 12, 16): 103.0}


def test_macro_connector_drops_unsettled_bar() -> None:
    def fetch(ticker: str, period: str):
        return [{"date": date(2026, 12, 15), "close": 83.5}, {"date": date(2026, 12, 16), "close": 83.7}]

    source = MacroFxSource(
        [MacroSpec("usd_inr", "INR=X", "manual", release_lag_days=1)],
        fetch=fetch, session_close=NY_CLOSE, now=datetime(2026, 12, 16, 9, 40, tzinfo=UTC),
    )
    assert [r.observation_date for r in source.collect()] == [date(2026, 12, 15)]


def test_real_config_wires_the_guard_into_both_connectors() -> None:
    cfg = load_ingestion_config()
    assert cfg.prices_session_close == NY_CLOSE and cfg.macro_session_close == NY_CLOSE
    for which in ("prices", "macro"):
        (connector,) = build_connectors(cfg, which=which, period="5d", weather_days=1, today=date(2026, 12, 16))
        assert connector._session_close == NY_CLOSE  # type: ignore[attr-defined]
