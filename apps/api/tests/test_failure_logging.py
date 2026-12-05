"""Fail-closed endpoints must still leave a server-side trace.

POST /forecast and GET /ready return generic bodies on failure (no internals leak to
the client); these tests pin that the failure is nonetheless LOGGED, so a production
503 is diagnosable — and that the readiness log does not echo the driver message.
"""

from __future__ import annotations

import logging

import pytest
from app.routers import forecast as forecast_router
from app.routers import health as health_router
from app.schemas.forecast import ForecastRequest
from fastapi import HTTPException, Response


def test_post_forecast_engine_error_is_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import ml.forecast as mlf

    def _boom(*_a: object, **_k: object) -> dict:
        raise RuntimeError("engine exploded")

    monkeypatch.setattr(mlf, "forecast_commodity", _boom)
    req = ForecastRequest(commodity_code="gold", horizon_days=30)
    with caplog.at_level(logging.ERROR, logger=forecast_router.__name__):
        with pytest.raises(HTTPException) as ei:
            forecast_router.run_forecast(req, db=None)  # type: ignore[arg-type]
    assert ei.value.status_code == 503
    assert ei.value.detail == "Forecast service temporarily unavailable"
    rec = [r for r in caplog.records if r.name == forecast_router.__name__]
    assert rec and "GOLD" in rec[0].getMessage()
    assert rec[0].exc_info is not None  # traceback kept server-side


class _DownDB:
    def execute(self, *_a: object, **_k: object) -> None:
        raise ConnectionError("could not connect to host db.internal user=svc")


def test_ready_db_down_is_logged_without_driver_message(caplog: pytest.LogCaptureFixture) -> None:
    resp = Response()
    with caplog.at_level(logging.WARNING, logger=health_router.__name__):
        out = health_router.ready(resp, db=_DownDB())  # type: ignore[arg-type]
    assert resp.status_code == 503
    assert out.status == "not_ready"
    msgs = [r.getMessage() for r in caplog.records if r.name == health_router.__name__]
    assert msgs and "ConnectionError" in msgs[0]
    assert "db.internal" not in msgs[0]
