"""Connector resilience: one failing spec must not discard a whole ingest family, a
total outage must stay loud, and glitch bars must not reach the fact tables.

Offline — every fetch is injected; no network, no DB.
"""

from __future__ import annotations

import logging
from datetime import date

import pandas as pd
import pytest

from etl.ingestion.config import MacroSpec, PriceSpec, WeatherSpec
from etl.sources.base import fetch_per_spec
from etl.sources.events.noaa_oni import _parse_oni_lines
from etl.sources.macro.yahoo_fx import MacroFxSource
from etl.sources.market.yahoo import YahooPriceSource, rows_from_history
from etl.sources.weather.nasa_power import NasaPowerSource

_BAR = [{"date": date(2025, 1, 2), "close": 101.5}]


def _price_specs() -> list[PriceSpec]:
    return [
        PriceSpec("ALPHA", "INST1", "AAA=F", "USD", "manual", release_lag_days=1),
        PriceSpec("BETA", "INST2", "BBB=F", "USD", "manual", release_lag_days=1),
    ]


def test_fetch_per_spec_skips_failures_and_logs(caplog: pytest.LogCaptureFixture) -> None:
    def fetch(spec: str) -> str:
        if spec == "bad":
            raise ConnectionError("429 Too Many Requests")
        return spec.upper()

    with caplog.at_level(logging.WARNING):
        got = fetch_per_spec(["a", "bad", "c"], fetch, source="Test", describe=str)

    assert got == [("a", "A"), ("c", "C")]
    assert "bad" in caplog.text and "429" in caplog.text
    assert "1 of 3 specs failed" in caplog.text  # the partial loss is never silent


def test_fetch_per_spec_reraises_when_every_spec_fails() -> None:
    """A total outage must fail the run, not report an empty green ingest."""

    def fetch(spec: str) -> str:
        raise ConnectionError(f"down: {spec}")

    with pytest.raises(ConnectionError, match="down: b"):
        fetch_per_spec(["a", "b"], fetch, source="Test", describe=str)


def test_fetch_per_spec_empty_specs_is_a_noop() -> None:
    assert fetch_per_spec([], lambda s: s, source="Test", describe=str) == []


def test_yahoo_price_keeps_healthy_tickers_when_one_fails() -> None:
    def fetch(ticker: str, period: str) -> list[dict]:
        if ticker == "AAA=F":
            raise ConnectionError("429")
        return _BAR

    records = list(YahooPriceSource(_price_specs(), fetch=fetch).collect())
    assert [r.commodity_code for r in records] == ["BETA"]


def test_yahoo_price_raises_when_all_tickers_fail() -> None:
    def fetch(ticker: str, period: str) -> list[dict]:
        raise ConnectionError("network down")

    with pytest.raises(ConnectionError):
        YahooPriceSource(_price_specs(), fetch=fetch).collect()


def test_macro_fx_keeps_healthy_tickers_when_one_fails() -> None:
    specs = [
        MacroSpec("usd_inr", "INR=X", "manual", release_lag_days=1),
        MacroSpec("usd_cny", "CNY=X", "manual", release_lag_days=1),
    ]

    def fetch(ticker: str, period: str) -> list[dict]:
        if ticker == "INR=X":
            raise ValueError("bad payload")
        return _BAR

    records = list(MacroFxSource(specs, fetch=fetch).collect())
    assert [r.indicator_code for r in records] == ["usd_cny"]


def test_nasa_power_keeps_healthy_locations_when_one_fails() -> None:
    specs = [
        WeatherSpec("ALPHA", "REG1", 12.7, 108.1, "manual", 3, {"T2M": "temp_mean"}),
        WeatherSpec("BETA", "REG2", 20.0, 78.0, "manual", 3, {"T2M": "temp_mean"}),
    ]

    def fetch(lat: float, lon: float, start: date, end: date, params: list[str]) -> dict:
        if lat == 12.7:
            raise OSError("HTTP 502")
        return {"T2M": {date(2025, 1, 1): 24.5}}

    source = NasaPowerSource(specs, start=date(2025, 1, 1), end=date(2025, 1, 2), fetch=fetch)
    records = list(source.collect())
    assert [(r.commodity_code, r.value) for r in records] == [("BETA", 24.5)]


def test_rows_from_history_drops_glitch_bars_but_keeps_negative_settles() -> None:
    index = pd.to_datetime(["2025-01-02", "2025-01-03", "2025-01-06", "2025-01-07", "2025-01-08"])
    frame = pd.DataFrame({"Close": [101.5, 0.0, float("nan"), float("inf"), -37.63]}, index=index)

    rows = rows_from_history(frame)

    # zero / NaN / inf are placeholders, never a real settle; a negative close is real.
    assert rows == [
        {"date": date(2025, 1, 2), "close": 101.5},
        {"date": date(2025, 1, 8), "close": -37.63},
    ]


@pytest.mark.parametrize(
    "sample",
    [
        "SEAS  YR   TOTAL   ANOM\n DJF 2024  24.72   0.85\n NDJ 2024  24.50   0.50\n",
        " YEAR   SEAS   TOTAL   ANOM\n 2024   DJF    24.72   0.85\n 2024   NDJ    24.50   0.50\n",
    ],
    ids=["season-first", "year-first"],
)
def test_parse_oni_lines_accepts_either_column_order(sample: str) -> None:
    rows = _parse_oni_lines(sample.splitlines())
    assert rows == [
        {"date": date(2024, 2, 1), "value": 0.85},
        {"date": date(2025, 1, 1), "value": 0.50},  # NDJ 2024 ends Jan 2025
    ]


def test_parse_oni_lines_skips_non_finite_anomaly() -> None:
    assert _parse_oni_lines(["DJF 2024 24.72 nan", "JFM 2024 25.10 1.12"]) == [
        {"date": date(2024, 3, 1), "value": 1.12}
    ]
