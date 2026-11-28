"""External data infrastructure: atomic artifact writes, polite HTTP caching, and PIT contracts.

Remediation for Audit ENG-02 (atomic temp-file + os.replace writes) and declarative point-in-time
contracts/diagnostics across all external market, macro, positioning, and central-bank feeds.
"""

from __future__ import annotations

from fxradar.external.atomic import (
    atomic_write_bytes,
    atomic_write_json,
    atomic_write_parquet,
    atomic_write_text,
)
from fxradar.external.contracts import (
    EXTERNAL_SERIES_REGISTRY,
    NY_CLOSE_HOUR,
    ExternalSeriesSpec,
    ReleaseLagRule,
    get_series_spec,
)
from fxradar.external.http import HttpCacheEntry, HttpResponse, PoliteHttpClient
from fxradar.external.validators import (
    SeriesDiagnostic,
    diagnose_all,
    validate_point_in_time,
    validate_series_frame,
)

__all__ = [
    "EXTERNAL_SERIES_REGISTRY",
    "ExternalSeriesSpec",
    "HttpCacheEntry",
    "HttpResponse",
    "NY_CLOSE_HOUR",
    "PoliteHttpClient",
    "ReleaseLagRule",
    "SeriesDiagnostic",
    "atomic_write_bytes",
    "atomic_write_json",
    "atomic_write_parquet",
    "atomic_write_text",
    "diagnose_all",
    "get_series_spec",
    "validate_point_in_time",
    "validate_series_frame",
]
