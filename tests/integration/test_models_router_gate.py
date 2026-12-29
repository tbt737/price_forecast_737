"""Phase 7B — the experimental ML model-registry router is gated by
``ENABLE_ML_MODELS_API`` (default OFF). These tests pin the disabled-by-default
behaviour and the on/off toggle. No DB, no network.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def clean_settings_cache():
    """Reset the cached Settings before and after so each test re-reads the env."""
    import app.core.config as cfg

    cfg._settings = None
    yield
    cfg._settings = None


def _app(monkeypatch, *, enabled: bool | None):
    import app.core.config as cfg
    import app.main as main

    if enabled is None:
        monkeypatch.delenv("ENABLE_ML_MODELS_API", raising=False)  # rely on the default
    else:
        monkeypatch.setenv("ENABLE_ML_MODELS_API", "true" if enabled else "false")
    cfg._settings = None  # force the flag to be re-read from the env
    return main.create_app()


def test_models_api_disabled_by_default(monkeypatch, clean_settings_cache):
    """With no env override, the flag defaults to False ⇒ /models is not mounted."""
    client = TestClient(_app(monkeypatch, enabled=None))
    assert client.get("/models").status_code == 404
    # the always-on endpoints are unaffected
    assert client.get("/health").status_code == 200


def test_models_api_disabled_when_flag_off(monkeypatch, clean_settings_cache):
    client = TestClient(_app(monkeypatch, enabled=False))
    assert client.get("/models").status_code == 404


def test_models_api_enabled_when_flag_on(monkeypatch, clean_settings_cache):
    client = TestClient(_app(monkeypatch, enabled=True))
    resp = client.get("/models")
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)  # registry list (empty when no models registered)


@pytest.mark.parametrize("bad", ["..", "../etc", "a.b", "GOLD-1", "A B", "x" * 100])
def test_best_model_rejects_unsafe_codes(monkeypatch, clean_settings_cache, bad):
    """Traversal/invalid commodity codes must fail safely — never 200, never 500,
    no internal path or traceback leaked."""
    client = TestClient(_app(monkeypatch, enabled=True))
    resp = client.get(f"/commodities/{bad}/models/best")
    assert resp.status_code in (400, 404)  # rejected by routing or validation
    body = resp.text
    assert "Traceback" not in body and "data/models" not in body and "/registry" not in body


def test_best_model_valid_but_unregistered_is_404(monkeypatch, clean_settings_cache):
    client = TestClient(_app(monkeypatch, enabled=True))
    resp = client.get("/commodities/GOLD/models/best")
    assert resp.status_code == 404  # valid code, no registered model ⇒ safe 404


def test_best_model_endpoint_absent_when_flag_off(monkeypatch, clean_settings_cache):
    client = TestClient(_app(monkeypatch, enabled=None))
    assert client.get("/commodities/GOLD/models/best").status_code == 404  # router not mounted


@pytest.fixture()
def registry(monkeypatch, tmp_path):
    """Point both the router and the registry core at an isolated temp registry."""
    import app.routers.models as models_router

    monkeypatch.setattr(models_router, "REGISTRY_DIR", tmp_path)
    monkeypatch.setattr("ml.registry.core.REGISTRY_DIR", tmp_path)
    monkeypatch.setattr(models_router, "_BEST_MODEL_CACHE", {})
    return tmp_path


def _entry(code: str, *, mape: float | None = 2.0, trained_at: str | None = "2026-06-01T12:00:00Z") -> str:
    import json

    return json.dumps(
        {
            "commodity_code": code,
            "model_code": "ridge",
            "family": "sklearn",
            "horizon": "weekly",
            "version": 1,
            "features_used": ["target_price"],
            "hyperparameters": {},
            "backtest": {"horizon": 5, "folds": 4, "model_mape": mape, "model_rmse": 1.0, "naive_mape": 4.0},
            "trained_at": trained_at,
        }
    )


def test_list_models_survives_malformed_registry_files(monkeypatch, clean_settings_cache, registry):
    """Valid-JSON-but-wrong-shape files must be skipped or tolerated — never a 500."""
    (registry / "gold_ridge.json").write_text(_entry("GOLD"), "utf-8")
    (registry / "corn_ridge.json").write_text(_entry("CORN", trained_at=None), "utf-8")
    (registry / "list_shaped.json").write_text("[1, 2, 3]", "utf-8")
    (registry / "broken.json").write_text("{not json", "utf-8")

    resp = TestClient(_app(monkeypatch, enabled=True)).get("/models")
    assert resp.status_code == 200
    assert [m["commodity_code"] for m in resp.json()] == ["GOLD", "CORN"]  # newest first, null date last


def test_best_model_404_not_500_on_null_metric(monkeypatch, clean_settings_cache, registry):
    (registry / "gold_a.json").write_text(_entry("GOLD"), "utf-8")
    (registry / "gold_b.json").write_text(_entry("GOLD", mape=None), "utf-8")

    resp = TestClient(_app(monkeypatch, enabled=True)).get("/commodities/GOLD/models/best")
    assert resp.status_code == 404


def test_best_model_never_returns_another_commodity(monkeypatch, clean_settings_cache, registry):
    (registry / "gold_vn_ridge.json").write_text(_entry("GOLD_VN", mape=1.0), "utf-8")
    client = TestClient(_app(monkeypatch, enabled=True))
    assert client.get("/commodities/GOLD/models/best").status_code == 404

    (registry / "gold_ridge.json").write_text(_entry("GOLD", mape=2.0), "utf-8")
    resp = client.get("/commodities/GOLD/models/best")
    assert resp.status_code == 200
    assert resp.json()["commodity_code"] == "GOLD"
