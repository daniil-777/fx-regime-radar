"""Shared pytest fixtures. Tests never touch the network: everything reads small saved fixtures."""

import os
import socket
from pathlib import Path

# Prevent multi-thread OpenMP/BLAS spinlock contention across pytest-xdist worker processes
# (reduces XGBoost + ONNXRuntime test wall-time on macOS multi-core runners by >2x).
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("VECLIB_MAXIMUM_THREADS", "1")

import pandas as pd  # noqa: E402
import pytest  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures"

# ---------------------------------------------------------------- the socket blocker -----------
# "Tests never touch the network" was a comment, not a mechanism (audit ENG-04). This makes it a
# mechanism: any non-loopback TCP/UDP connect inside pytest fails loudly. Loopback stays open so
# in-process servers used by fixtures keep working; stdlib only, no new dependency.
_REAL_CONNECT = socket.socket.connect
_LOOPBACK = ("127.0.0.1", "::1", "localhost")


def _guarded_connect(self, address):  # noqa: ANN001 - socket internals
    host = address[0] if isinstance(address, tuple) and address else address
    if self.family in (socket.AF_INET, socket.AF_INET6) and host not in _LOOPBACK:
        raise RuntimeError(
            f"network call blocked inside pytest: connect({host!r}) — tests read committed "
            "fixtures only; if a test legitimately needs a local server, bind it to 127.0.0.1"
        )
    return _REAL_CONNECT(self, address)


@pytest.fixture(autouse=True, scope="session")
def _no_network():
    socket.socket.connect = _guarded_connect
    yield
    socket.socket.connect = _REAL_CONNECT


_STREAMLIT_HARNESS_WARMED = False


def pytest_runtest_setup(item: pytest.Item) -> None:
    """Pre-load the Streamlit AppTest harness once before `test_app.py` runs so external-drive
    venv import latency of the test runner itself does not distort page-render timing assertions."""
    global _STREAMLIT_HARNESS_WARMED
    if not _STREAMLIT_HARNESS_WARMED and item.path.name == "test_app.py":
        import plotly.graph_objects  # noqa: F401
        from streamlit.testing.v1 import AppTest  # noqa: F401

        _STREAMLIT_HARNESS_WARMED = True


@pytest.fixture(scope="session")
def prices_sample() -> pd.DataFrame:
    """~15 months of real daily prices for the three pairs (Oct 2014 – Dec 2015, incl. SNB day)."""
    return pd.read_parquet(FIXTURES / "prices_sample.parquet")


@pytest.fixture(scope="session")
def features_sample(prices_sample: pd.DataFrame) -> pd.DataFrame:
    """Session-cached feature matrix built from `prices_sample` (read-only)."""
    from fxradar import features

    return features.build_features(prices_sample)


@pytest.fixture(scope="session")
def toy_regimes_sample(prices_sample: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Session-cached (features, regimes) for EURUSD & GBPUSD on `prices_sample`."""
    from fxradar import features
    from fxradar import hmm_model as hm

    feats = features.build_features(prices_sample[prices_sample["pair"] != "USDCHF"])
    parts = []
    for _pair, g in feats.groupby("pair"):
        b = hm.fit_hmm(g.reset_index(drop=True), train_end="2015-12-31", random_state=42)
        parts.append(hm.score_pair(b, g.reset_index(drop=True)))
    scored = pd.concat(parts, ignore_index=True)
    feats = feats.merge(scored[["date", "pair", *hm.POST_HMM_FEATURES]], on=["date", "pair"])
    return feats, scored[hm.REGIME_COLUMNS]
