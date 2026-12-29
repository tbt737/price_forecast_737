"""Yahoo Finance daily price connector (feeds ``fact_price_daily``).

Config-driven (``configs/ingestion/sources.yaml``): each instrument maps to a Yahoo
ticker. Rows become ``NormalizedRecord``s with deterministic provenance; the fetch
function is injectable so tests never touch the network.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from etl.contracts import FactFamily, NormalizedRecord
from etl.ingestion.config import PriceSpec
from etl.provenance import attach_provenance
from etl.sources.base import BaseSource, fetch_per_spec
from etl.sources.settlement import SessionClose

#: fetch(ticker, period) -> [{"date": date, "close": float}, ...]
PriceFetch = Callable[[str, str], list[dict[str, Any]]]


def rows_from_history(frame: Any) -> list[dict[str, Any]]:
    """Turn a yfinance history frame into ``[{"date", "close"}]`` rows.

    Bars with a missing, NaN, infinite or exactly-zero close are dropped: Yahoo emits a
    zero close as a placeholder/glitch bar, never as a real settle, and the scheduled
    backfill is first-write-wins, so a stored zero would be permanent. Negative closes are
    kept on purpose — they are rare but real (WTI, April 2020).
    """
    rows: list[dict[str, Any]] = []
    for index, row in frame.iterrows():
        close = row.get("Close")
        if close is None:
            continue
        value = float(close)
        if not math.isfinite(value) or value == 0.0:
            continue
        rows.append({"date": index.date(), "close": round(value, 6)})
    return rows


def _yfinance_fetch(ticker: str, period: str) -> list[dict[str, Any]]:
    import yfinance as yf

    return rows_from_history(yf.Ticker(ticker).history(period=period, auto_adjust=False))


class YahooPriceSource(BaseSource):
    family = FactFamily.price_daily

    def __init__(
        self,
        specs: list[PriceSpec],
        *,
        period: str = "5d",
        fetch: PriceFetch | None = None,
        session_close: SessionClose | None = None,
        now: datetime | None = None,
    ) -> None:
        self._specs = specs
        self._period = period
        self._fetch = fetch or _yfinance_fetch
        self._session_close = session_close  # None => keep every bar the feed serves
        self._now = now
        self.source_code = specs[0].source_code if specs else "yahoo"

    def collect(self) -> Iterable[NormalizedRecord]:
        records: list[NormalizedRecord] = []
        now = self._now or datetime.now(UTC)
        fetched = fetch_per_spec(
            self._specs,
            lambda s: self._fetch(s.ticker, self._period),
            source="Yahoo price",
            describe=lambda s: s.ticker,
        )
        for spec, rows in fetched:
            for row in rows:
                obs: date = row["date"]
                if self._session_close is not None and not self._session_close.is_settled(obs, now):
                    continue  # session still trading: storing it would freeze a partial close
                payload = {
                    "commodity_code": spec.commodity_code,
                    "instrument_code": spec.instrument_code,
                    "data_source_code": spec.source_code,
                    "ticker": spec.ticker,
                    "observation_date": obs.isoformat(),
                    "value": row["close"],
                    "currency": spec.currency,
                }
                record = NormalizedRecord(
                    family=FactFamily.price_daily,
                    data_source_code=spec.source_code,
                    commodity_code=spec.commodity_code,
                    instrument_code=spec.instrument_code,
                    observation_date=obs,
                    release_date=obs + timedelta(days=spec.release_lag_days),
                    value=row["close"],
                    currency=spec.currency,
                )
                records.append(
                    attach_provenance(
                        record, payload, source_code=spec.source_code, origin=spec.ticker, key=obs.isoformat()
                    )
                )
        return records
