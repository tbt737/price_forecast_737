"""Loader for the ingestion source registry (``configs/ingestion/sources.yaml``)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, time
from pathlib import Path
from typing import Any

import yaml

from etl.ingestion.validate_psd import validate_supply_demand_config
from etl.sources.settlement import SessionClose

CONFIG_PATH = Path(__file__).resolve().parents[2] / "configs" / "ingestion" / "sources.yaml"
CSV_IMPORTS_PATH = Path(__file__).resolve().parents[2] / "configs" / "ingestion" / "csv_imports.yaml"
PSD_ATTRIBUTE_CATALOG_PATH = (
    Path(__file__).resolve().parents[2] / "configs" / "ingestion" / "usda_psd_attribute_catalog.yaml"
)


@dataclass(frozen=True)
class PriceSpec:
    commodity_code: str
    instrument_code: str
    ticker: str
    currency: str
    source_code: str
    release_lag_days: int


@dataclass(frozen=True)
class VnPriceSpec:
    """One Vietnam domestic spot-price endpoint. ``parser`` names a FORMAT in
    ``etl.sources.market.vn_domestic.PARSERS`` (pnj_json / phuquy_silver_html)."""

    commodity_code: str
    instrument_code: str
    source_code: str
    parser: str
    url: str
    product_key: str
    currency: str
    release_lag_days: int


@dataclass(frozen=True)
class VnHistorySpec:
    """One Vietnam domestic HISTORICAL price endpoint (date-range API). ``parser`` names a
    FORMAT in ``etl.sources.market.vn_domestic.HISTORY_PARSERS`` (e.g. vnappmob_gold).
    The API token is minted at run time from ``key_url`` and never stored."""

    commodity_code: str
    instrument_code: str
    source_code: str
    parser: str
    key_url: str
    data_url: str
    field: str
    buy_field: str
    currency: str
    release_lag_days: int
    chunk_days: int


@dataclass(frozen=True)
class VnStockSpec:
    """One Vietnamese listed-equity daily-bar endpoint (date-range chart API).
    ``parser`` names a FORMAT in ``etl.sources.market.vn_stocks.STOCK_HISTORY_PARSERS``
    (e.g. chart_arrays_json); ``url_template`` carries ``{ts_from}``/``{ts_to}``/
    ``{ticker}`` placeholders; ``scale`` rescales published quotes to full currency
    units (the source publishes thousands of VND)."""

    commodity_code: str
    instrument_code: str
    source_code: str
    parser: str
    url_template: str
    ticker: str
    currency: str
    scale: float
    release_lag_days: int


@dataclass(frozen=True)
class StockReconcileConfig:
    """Restatement-reconcile tuning for the listed-equity history source (an ADJUSTED
    feed restates its whole history at corporate actions). Section
    ``vn_stocks.reconcile`` in sources.yaml; every field has a safe default."""

    epsilon_pct: float = 0.5  # anchor relative-mismatch threshold (%) ⇒ restatement
    anchor_days: int = 5  # how many recent stored dates to re-verify
    jump_alert_pct: float = 15.0  # day-over-day |return| that only WARNS (HOSE band ±7%)
    deep_from: str = "2000-01-01"  # full-history refetch window start (ISO date)
    min_reload_coverage: float = 1.0  # reloaded series must reproduce EVERY stored date
    retry_budget_seconds: float = 180.0  # no second-pass retry STARTS after this (0 = off)


@dataclass(frozen=True)
class WeatherSpec:
    commodity_code: str
    region_code: str
    latitude: float
    longitude: float
    source_code: str
    release_lag_days: int
    parameters: dict[str, str]  # NASA POWER api param -> metric_code


@dataclass(frozen=True)
class MacroSpec:
    indicator_code: str  # free-text on fact_macro_daily (e.g. "usd_inr")
    ticker: str
    source_code: str
    release_lag_days: int
    unit: str | None = None


@dataclass(frozen=True)
class EventRiskSpec:
    metric_code: str
    category: str
    source_code: str
    release_lag_days: int
    description: str | None = None
    store_from: date | None = None  # older observations are not stored (None = keep all)

@dataclass(frozen=True)
class SupplyDemandMetricDetail:
    """One PSD metric mapping. ``attribute_id`` is required; unit / usda_attribute
    are optional metadata (required for liquid role series validated against the
    catalog). ``country_code``/``region_code`` override the series default (PSD bulk
    has no world aggregate — one metric series is always exactly one country)."""

    metric_code: str
    attribute_id: int
    unit: str | None = None
    usda_attribute: str | None = None
    country_code: str | None = None
    region_code: str | None = None


@dataclass(frozen=True)
class SupplyDemandSpec:
    commodity_code: str
    usda_commodity_id: str
    source_code: str
    release_lag_days: int
    metrics: dict[str, int]  # metric_code -> usda attribute ID (connector view)
    metric_details: tuple[SupplyDemandMetricDetail, ...] = ()
    country_code: str | None = None  # series default PSD Country_Code
    region_code: str | None = None  # series default dim_region code

    def country_for(self, metric_code: str) -> str:
        """PSD Country_Code for a metric — metric override, else series default.
        Fail-closed: raises if neither is configured."""
        for d in self.metric_details:
            if d.metric_code == metric_code and d.country_code:
                return d.country_code
        if self.country_code:
            return self.country_code
        raise ValueError(
            f"supply_demand {self.commodity_code}/{metric_code}: country_code is required "
            "(series-level or metric-level) — PSD bulk has no world aggregate"
        )

    def region_for(self, metric_code: str) -> str:
        """Our dim_region code for a metric — falls back to the (PSD) country code."""
        for d in self.metric_details:
            if d.metric_code == metric_code and d.region_code:
                return d.region_code
        if self.region_code:
            return self.region_code
        return self.country_for(metric_code)

@dataclass(frozen=True)
class IngestionConfig:
    prices: list[PriceSpec]
    weather: list[WeatherSpec]
    macro: list[MacroSpec]
    events: list[EventRiskSpec]
    supply_demand: list[SupplyDemandSpec]
    vn_prices: list[VnPriceSpec]
    vn_history: list[VnHistorySpec]
    vn_stocks: list[VnStockSpec]
    vn_stocks_reconcile: StockReconcileConfig = StockReconcileConfig()
    prices_session_close: SessionClose | None = None
    macro_session_close: SessionClose | None = None

    @property
    def source_codes(self) -> set[str]:
        return (
            {s.source_code for s in self.prices}
            | {s.source_code for s in self.vn_prices}
            | {s.source_code for s in self.vn_history}
            | {s.source_code for s in self.vn_stocks}
            | {s.source_code for s in self.weather}
            | {s.source_code for s in self.macro}
            | {s.source_code for s in self.events}
            | {s.source_code for s in self.supply_demand}
        )


@dataclass(frozen=True)
class CsvImportSpec:
    name: str
    path: str
    commodity_code: str
    instrument_code: str
    currency: str
    source_code: str
    value_column: str
    date_column: str
    date_format: str
    # Optional: filter rows to one commodity. Omit for single-commodity files.
    commodity_column: str | None = None
    commodity_filter: str | None = None
    aggregate: str = "median"
    market_column: str | None = None
    market_filter: str | None = None


def parse_supply_demand_metrics(
    raw: dict[str, Any] | None,
) -> tuple[dict[str, int], tuple[SupplyDemandMetricDetail, ...]]:
    """Accept legacy ``{metric: attribute_id}`` or rich ``{metric: {attribute_id, unit, ...}}``."""
    ids: dict[str, int] = {}
    details: list[SupplyDemandMetricDetail] = []
    for metric_code, val in (raw or {}).items():
        if isinstance(val, bool) or not isinstance(val, (int, dict)):
            raise ValueError(
                f"supply_demand metric {metric_code!r} must be an int attribute_id "
                f"or a mapping with attribute_id, got {type(val).__name__}"
            )
        if isinstance(val, int):
            attribute_id = int(val)
            ids[metric_code] = attribute_id
            details.append(SupplyDemandMetricDetail(metric_code, attribute_id))
            continue
        if "attribute_id" not in val:
            raise ValueError(f"supply_demand metric {metric_code!r} missing attribute_id")
        attribute_id = int(val["attribute_id"])
        ids[metric_code] = attribute_id
        details.append(
            SupplyDemandMetricDetail(
                metric_code=metric_code,
                attribute_id=attribute_id,
                unit=(str(val["unit"]) if val.get("unit") is not None else None),
                usda_attribute=(
                    str(val["usda_attribute"]) if val.get("usda_attribute") is not None else None
                ),
                country_code=(
                    str(val["country_code"]) if val.get("country_code") is not None else None
                ),
                region_code=(
                    str(val["region_code"]) if val.get("region_code") is not None else None
                ),
            )
        )
    return ids, tuple(details)


def _build_supply_demand_spec(
    raw: dict[str, Any], *, source_code: str, release_lag_days: int
) -> SupplyDemandSpec:
    metrics, details = parse_supply_demand_metrics(raw.get("metrics"))
    spec = SupplyDemandSpec(
        commodity_code=str(raw["commodity_code"]),
        usda_commodity_id=str(raw["usda_commodity_id"]),
        source_code=source_code,
        release_lag_days=release_lag_days,
        metrics=metrics,
        metric_details=details,
        country_code=(str(raw["country_code"]) if raw.get("country_code") is not None else None),
        region_code=(str(raw["region_code"]) if raw.get("region_code") is not None else None),
    )
    for metric_code in spec.metrics:
        spec.country_for(metric_code)  # fail-closed at load: every metric needs a country
    return spec


def load_csv_imports(path: Path = CSV_IMPORTS_PATH) -> dict[str, CsvImportSpec]:
    data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out: dict[str, CsvImportSpec] = {}
    for name, c in (data.get("imports") or {}).items():
        out[name] = CsvImportSpec(
            name=name,
            path=c["path"],
            commodity_code=c["commodity_code"],
            instrument_code=c["instrument_code"],
            currency=c.get("currency", "USD"),
            source_code=c.get("source_code", "csv_import"),
            commodity_column=c.get("commodity_column"),
            commodity_filter=c.get("commodity_filter"),
            value_column=c["value_column"],
            date_column=c["date_column"],
            date_format=c["date_format"],
            aggregate=c.get("aggregate", "median"),
            market_column=c.get("market_column"),
            market_filter=c.get("market_filter"),
        )
    return out


def _session_close(section: dict[str, Any]) -> SessionClose | None:
    """Optional ``session_close`` block; absent means the feed's bars are not filtered."""
    raw = section.get("session_close")
    if not raw:
        return None
    return SessionClose(timezone=raw["timezone"], close_time=time.fromisoformat(raw["time"]))


def load_ingestion_config(path: Path = CONFIG_PATH) -> IngestionConfig:
    data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}

    p = data.get("prices", {}) or {}
    p_source = p.get("source_code", "yahoo")
    p_lag = int(p.get("release_lag_days", 1))
    prices = [
        PriceSpec(
            commodity_code=i["commodity_code"],
            instrument_code=i["instrument_code"],
            ticker=i["ticker"],
            currency=i.get("currency", "USD"),
            source_code=p_source,
            release_lag_days=p_lag,
        )
        for i in p.get("instruments", [])
    ]

    w = data.get("weather", {}) or {}
    w_source = w.get("source_code", "NASA_POWER")
    w_lag = int(w.get("release_lag_days", 3))
    w_params = dict(w.get("parameters", {}))
    weather = [
        WeatherSpec(
            commodity_code=loc["commodity_code"],
            region_code=loc["region_code"],
            latitude=float(loc["latitude"]),
            longitude=float(loc["longitude"]),
            source_code=w_source,
            release_lag_days=w_lag,
            parameters=w_params,
        )
        for loc in w.get("locations", [])
    ]

    mc = data.get("macro", {}) or {}
    mc_source = mc.get("source_code", "yahoo")
    mc_lag = int(mc.get("release_lag_days", 1))
    macro = [
        MacroSpec(
            indicator_code=ind["indicator_code"],
            ticker=ind["ticker"],
            source_code=mc_source,
            release_lag_days=mc_lag,
            unit=ind.get("unit"),
        )
        for ind in mc.get("indicators", [])
    ]

    ev = data.get("events", {}) or {}
    ev_source = ev.get("source_code", "NOAA")
    ev_lag = int(ev.get("release_lag_days", 10))
    events = [
        EventRiskSpec(
            metric_code=m["metric_code"],
            category=m.get("category", "climate"),
            source_code=ev_source,
            release_lag_days=ev_lag,
            description=m.get("description"),
            store_from=date.fromisoformat(str(m["store_from"])) if m.get("store_from") else None,
        )
        for m in ev.get("metrics", [])
    ]

    sd = data.get("supply_demand", {}) or {}
    sd_source = sd.get("source_code", "USDA_FAS")
    sd_lag = int(sd.get("release_lag_days", 0))
    supply_demand = [
        _build_supply_demand_spec(s, source_code=sd_source, release_lag_days=sd_lag)
        for s in sd.get("series", [])
    ]
    sd_errors = validate_supply_demand_config(supply_demand)
    if sd_errors:
        raise ValueError("Invalid supply_demand config:\n- " + "\n- ".join(sd_errors))

    vp = data.get("vn_prices", {}) or {}
    vp_lag = int(vp.get("release_lag_days", 0))
    vn_prices = [
        VnPriceSpec(
            commodity_code=e["commodity_code"],
            instrument_code=e["instrument_code"],
            source_code=e["source_code"],
            parser=e["parser"],
            url=e["url"],
            product_key=e["product_key"],
            currency=e.get("currency", "VND"),
            release_lag_days=vp_lag,
        )
        for e in vp.get("endpoints", [])
    ]

    vh = data.get("vn_history", {}) or {}
    vh_lag = int(vh.get("release_lag_days", 1))
    vh_chunk = int(vh.get("chunk_days", 300))
    vn_history = [
        VnHistorySpec(
            commodity_code=e["commodity_code"],
            instrument_code=e["instrument_code"],
            source_code=e["source_code"],
            parser=e["parser"],
            key_url=e["key_url"],
            data_url=e["data_url"],
            field=e["field"],
            buy_field=e.get("buy_field", ""),
            currency=e.get("currency", "VND"),
            release_lag_days=vh_lag,
            chunk_days=int(e.get("chunk_days", vh_chunk)),
        )
        for e in vh.get("endpoints", [])
    ]

    vs = data.get("vn_stocks", {}) or {}
    vs_source = vs.get("source_code", "ENTRADE")
    vs_lag = int(vs.get("release_lag_days", 0))
    vs_parser = vs.get("parser", "chart_arrays_json")
    vs_scale = float(vs.get("scale", 1000))
    vs_template = vs.get("url_template", "")
    vn_stocks = [
        VnStockSpec(
            commodity_code=e["commodity_code"],
            instrument_code=e["instrument_code"],
            source_code=e.get("source_code", vs_source),
            parser=e.get("parser", vs_parser),
            url_template=e.get("url_template", vs_template),
            ticker=e["ticker"],
            currency=e.get("currency", "VND"),
            scale=float(e.get("scale", vs_scale)),
            release_lag_days=vs_lag,
        )
        for e in vs.get("endpoints", [])
    ]

    rc = vs.get("reconcile", {}) or {}
    vn_stocks_reconcile = StockReconcileConfig(
        epsilon_pct=float(rc.get("epsilon_pct", 0.5)),
        anchor_days=int(rc.get("anchor_days", 5)),
        jump_alert_pct=float(rc.get("jump_alert_pct", 15.0)),
        deep_from=str(rc.get("deep_from", "2000-01-01")),
        min_reload_coverage=float(rc.get("min_reload_coverage", 1.0)),
        retry_budget_seconds=float(rc.get("retry_budget_seconds", 180.0)),
    )

    return IngestionConfig(
        prices=prices, weather=weather, macro=macro, events=events,
        supply_demand=supply_demand, vn_prices=vn_prices, vn_history=vn_history,
        vn_stocks=vn_stocks, vn_stocks_reconcile=vn_stocks_reconcile,
        prices_session_close=_session_close(p), macro_session_close=_session_close(mc),
    )


@dataclass(frozen=True)
class FreshnessGroup:
    """One coverage-gate group (scripts/check_freshness.py). ``critical`` groups fail the
    daily gate; non-critical are warnings unless --strict. ``max_gap_days`` is the tolerated
    calendar staleness of the group's latest price date."""

    name: str
    critical: bool
    max_gap_days: int
    commodities: tuple[str, ...]


def load_freshness_groups(path: Path = CONFIG_PATH) -> list[FreshnessGroup]:
    """Load the ``monitoring.groups`` freshness config (config-over-code — no hardcoded
    ticker list in the gate script)."""
    data: dict[str, Any] = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    groups = ((data.get("monitoring") or {}).get("groups")) or []
    return [
        FreshnessGroup(
            name=g["name"],
            critical=bool(g.get("critical", False)),
            max_gap_days=int(g["max_gap_days"]),
            commodities=tuple(g.get("commodities", [])),
        )
        for g in groups
    ]
