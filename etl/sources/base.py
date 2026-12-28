"""Abstract base for ETL source adapters.

A source declares its ``source_code`` (must map to a ``dim_data_source`` row) and
its ``family``, and yields ``NormalizedRecord``s via ``collect()``. Phase 3A stubs
return nothing. ``dry_run()`` validates + maps whatever ``collect()`` returns
WITHOUT touching any database.
"""

from __future__ import annotations

import abc
import logging
from collections.abc import Callable, Iterable, Sequence
from typing import TypeVar

from etl.contracts import FactFamily, NormalizedRecord
from etl.mapping import DryRunReport, dry_run
from etl.provenance import ConnectorGateReport, gate_records

logger = logging.getLogger(__name__)

S = TypeVar("S")
R = TypeVar("R")


def fetch_per_spec(
    specs: Sequence[S],
    fetch_one: Callable[[S], R],
    *,
    source: str,
    describe: Callable[[S], str],
) -> list[tuple[S, R]]:
    """Fetch every spec independently so one bad ticker/location cannot discard the rest.

    A connector that loops over many specs used to lose the whole run when a single
    upstream call raised (e.g. one rate-limited ticker out of ten). Here a failing spec is
    logged at WARNING and skipped; the others are still returned.

    A total outage stays loud: if *every* spec fails, the last error is re-raised so the
    run fails exactly as before instead of reporting an empty, green ingest. ``Exception``
    is caught deliberately — third-party clients raise their own hierarchies — and nothing
    is hidden, because each failure is logged and an all-failed run still raises.
    """
    results: list[tuple[S, R]] = []
    last_error: Exception | None = None
    failed = 0
    for spec in specs:
        try:
            results.append((spec, fetch_one(spec)))
        except Exception as exc:  # noqa: BLE001 - see docstring
            failed += 1
            last_error = exc
            logger.warning(
                "%s fetch failed for %s (%s: %s) — skipping it this run",
                source,
                describe(spec),
                type(exc).__name__,
                exc,
            )
    if last_error is not None:
        if not results:
            raise last_error
        logger.warning("%s: %d of %d specs failed and were skipped this run", source, failed, len(specs))
    return results


class BaseSource(abc.ABC):
    """Base class for all source adapters. No network or credentials in Phase 3A."""

    #: business code that must exist in dim_data_source (e.g. 'manual', 'unknown').
    source_code: str = "unknown"
    #: which fact family this source feeds.
    family: FactFamily

    @abc.abstractmethod
    def collect(self) -> Iterable[NormalizedRecord]:
        """Return normalized records. Phase 3A stubs return an empty list."""
        raise NotImplementedError

    def dry_run(self) -> DryRunReport:
        """Validate + map this source's records in dry-run mode (no DB writes)."""
        return dry_run(self.collect())

    def gate(self) -> ConnectorGateReport:
        """Phase 4C-A connector boundary: collect, then fail-closed on missing/invalid
        provenance. Connector-originated records must carry a deterministic source
        identity before they reach the planner/writer."""
        return gate_records(self.collect())
