"""Local CSV price connector — backfill from a downloaded dataset.

Reads a CSV (e.g. Kaggle Agmarknet mandi prices), filters to one commodity (and
optionally one market), collapses multiple rows per day to a single price
(``aggregate``), and emits ``fact_price_daily`` records with deterministic
provenance. Config-driven via ``configs/ingestion/csv_imports.yaml``.
"""

from __future__ import annotations

import glob
from collections.abc import Iterable
from datetime import date, timedelta

from etl.contracts import FactFamily, NormalizedRecord
from etl.ingestion.config import CsvImportSpec
from etl.provenance import attach_provenance
from etl.sources.base import BaseSource


class CsvPriceSource(BaseSource):
    family = FactFamily.price_daily

    def __init__(self, spec: CsvImportSpec) -> None:
        self.spec = spec
        self.source_code = spec.source_code

    def collect(self) -> Iterable[NormalizedRecord]:
        import numpy as np
        import pandas as pd

        spec = self.spec
        usecols = [spec.value_column, spec.date_column]
        if spec.commodity_column:
            usecols.append(spec.commodity_column)
        if spec.market_column:
            usecols.append(spec.market_column)

        # ``path`` may be a glob (e.g. "data/202[2-5].csv") spanning per-year files.
        paths = sorted(glob.glob(spec.path)) or [spec.path]

        # Read each file in chunks and keep only the target commodity (+ market)
        # rows, so a multi-GB all-commodity dump filters down to a small frame.
        # Single-commodity files (no commodity_column) skip the commodity filter.
        matched = []
        for path in paths:
            for chunk in pd.read_csv(path, usecols=usecols, low_memory=False, chunksize=500_000):
                if spec.commodity_column and spec.commodity_filter:
                    chunk = chunk[chunk[spec.commodity_column].astype(str) == spec.commodity_filter]
                if spec.market_column and spec.market_filter:
                    mask = chunk[spec.market_column].astype(str).str.contains(spec.market_filter, case=False, na=False)
                    chunk = chunk[mask]
                if len(chunk):
                    matched.append(chunk)
        if not matched:
            return []
        frame = pd.concat(matched, ignore_index=True)

        days = pd.to_datetime(frame[spec.date_column], format=spec.date_format, errors="coerce")
        values = pd.to_numeric(frame[spec.value_column], errors="coerce")
        # ``read_csv`` parses "inf"/"Infinity" cells as +inf, which passes ``> 0``; one such
        # cell would turn that day's mean/max aggregate into inf and the whole day would then
        # be rejected by validation (NON_FINITE_VALUE). Drop the bad row, keep the day.
        good = days.notna() & values.notna() & np.isfinite(values) & (values > 0)
        clean = pd.DataFrame({"d": days[good].dt.date, "v": values[good]})
        series = clean.groupby("d")["v"].agg(spec.aggregate)

        records: list[NormalizedRecord] = []
        for observed, value in series.items():
            obs: date = observed  # date object from .dt.date grouping
            price = round(float(value), 4)
            payload = {
                "commodity_code": spec.commodity_code,
                "instrument_code": spec.instrument_code,
                "data_source_code": spec.source_code,
                "observation_date": obs.isoformat(),
                "value": price,
                "currency": spec.currency,
            }
            record = NormalizedRecord(
                family=FactFamily.price_daily,
                data_source_code=spec.source_code,
                commodity_code=spec.commodity_code,
                instrument_code=spec.instrument_code,
                observation_date=obs,
                release_date=obs + timedelta(days=1),
                value=price,
                currency=spec.currency,
            )
            records.append(
                attach_provenance(
                    record, payload, source_code=spec.source_code, origin=spec.instrument_code, key=obs.isoformat()
                )
            )
        return records
