"""Single-basis read rule: the price-series endpoint serves ONLY the instrument's
latest revision. A restated (adjusted) history is re-ingested at revision+1 by
etl/restatement.py — mixing revisions would splice two adjustment bases."""

from __future__ import annotations

from datetime import date

from app.models import DimCommodity, DimMarketInstrument, FactPriceDaily
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from ml.forecast import load_price_series
from ml.predictor import CommodityPricePredictor


def _row(com, inst, d: date, value: float, revision: int) -> FactPriceDaily:
    return FactPriceDaily(
        commodity_key=com.commodity_key, market_instrument_key=inst.market_instrument_key,
        price_date=d, release_date=d, value=value, currency="VND", revision=revision,
    )


def test_prices_endpoint_serves_only_latest_revision(
    client: TestClient, seeded_session: Session
) -> None:
    com = seeded_session.execute(select(DimCommodity).filter_by(commodity_code="FPT_VN")).scalar_one()
    inst = seeded_session.execute(
        select(DimMarketInstrument).filter_by(instrument_code="HOSE_FPT")
    ).scalar_one()
    d1, d2, d3 = date(2026, 7, 1), date(2026, 7, 2), date(2026, 7, 3)
    seeded_session.add_all(
        [
            # revision 0 — pre-dividend basis
            _row(com, inst, d1, 100_000, 0),
            _row(com, inst, d2, 101_000, 0),
            # revision 1 — the restated (post-dividend) basis, incl. a new day
            _row(com, inst, d1, 85_000, 1),
            _row(com, inst, d2, 85_850, 1),
            _row(com, inst, d3, 86_000, 1),
        ]
    )
    seeded_session.commit()

    r = client.get("/commodities/FPT_VN/prices?days=20000")
    assert r.status_code == 200
    body = r.json()
    assert body["instrument_code"] == "HOSE_FPT" and body["currency"] == "VND"
    # ONLY revision-1 values — none of the revision-0 basis leaks into the series.
    assert [p["value"] for p in body["points"]] == [85000.0, 85850.0, 86000.0]
    assert len(body["points"]) == 3  # no duplicate dates from the older revision


def test_api_and_ml_exclude_dates_only_in_older_revision(
    client: TestClient, seeded_session: Session
) -> None:
    commodity = seeded_session.execute(select(DimCommodity).filter_by(commodity_code="FPT_VN")).scalar_one()
    instrument = seeded_session.execute(
        select(DimMarketInstrument).filter_by(instrument_code="HOSE_FPT")
    ).scalar_one()
    older_only, shared, latest_only = date(2026, 7, 1), date(2026, 7, 2), date(2026, 7, 3)
    seeded_session.add_all(
        [
            _row(commodity, instrument, older_only, 100_000, 0),
            _row(commodity, instrument, shared, 101_000, 0),
            _row(commodity, instrument, shared, 85_850, 1),
            _row(commodity, instrument, latest_only, 86_000, 1),
        ]
    )
    seeded_session.commit()

    response = client.get("/commodities/FPT_VN/prices?days=20000")
    assert response.status_code == 200
    assert response.json()["points"] == [
        {"date": shared.isoformat(), "value": 85_850.0},
        {"date": latest_only.isoformat(), "value": 86_000.0},
    ]

    series = load_price_series(seeded_session, "FPT_VN")
    assert series is not None
    assert series["dates"] == [shared, latest_only]
    assert series["values"] == [85_850.0, 86_000.0]


def test_forecast_currency_follows_price_rows_not_stale_dimension(
    client: TestClient, seeded_session: Session
) -> None:
    """A dimension row left behind by an un-reloaded profile must not relabel the series:
    /prices and the forecaster have to report the same unit for the same rows."""
    commodity = seeded_session.execute(select(DimCommodity).filter_by(commodity_code="FPT_VN")).scalar_one()
    instrument = seeded_session.execute(
        select(DimMarketInstrument).filter_by(instrument_code="HOSE_FPT")
    ).scalar_one()
    instrument.currency = "STALE"
    seeded_session.add(_row(commodity, instrument, date(2026, 7, 1), 100_000, 0))
    seeded_session.commit()

    series = load_price_series(seeded_session, "FPT_VN")
    assert series is not None and series["currency"] == "VND"
    assert client.get("/commodities/FPT_VN/prices?days=20000").json()["currency"] == "VND"
    payload = CommodityPricePredictor().fit_from_session(seeded_session, "FPT_VN").forecast()
    assert payload["currency"] == "VND"


def test_forecast_currency_falls_back_to_instrument(seeded_session: Session) -> None:
    commodity = seeded_session.execute(select(DimCommodity).filter_by(commodity_code="FPT_VN")).scalar_one()
    instrument = seeded_session.execute(
        select(DimMarketInstrument).filter_by(instrument_code="HOSE_FPT")
    ).scalar_one()
    row = _row(commodity, instrument, date(2026, 7, 1), 100_000, 0)
    row.currency = None
    seeded_session.add(row)
    seeded_session.commit()

    series = load_price_series(seeded_session, "FPT_VN")
    assert series is not None and series["currency"] == instrument.currency == "VND"
