"""Crash-safe atomic file writers (Audit ENG-02 fix).

Every artifact write stages into a sibling temporary file inside the target directory, flushes to
the OS, and swaps into place via `os.replace` (POSIX atomic rename on the same filesystem). A
process crash, disk-full error, or serialization failure leaves the previous artifact untouched
and cleans up the temporary file.
"""

from __future__ import annotations

import json
import math
import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd


def _sanitize_nonfinite(obj: Any) -> Any:
    """Recursively convert NaN / +/-Inf and numpy scalars into strict JSON-compatible values."""
    if isinstance(obj, dict):
        return {k: _sanitize_nonfinite(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize_nonfinite(v) for v in obj]
    if isinstance(obj, tuple):
        return [_sanitize_nonfinite(v) for v in obj]
    if isinstance(obj, np.integer):
        return int(obj.item())
    if isinstance(obj, np.floating):
        val = float(obj.item())
        return None if not math.isfinite(val) else val
    if isinstance(obj, float):
        return None if not math.isfinite(obj) else obj
    return obj


def _temp_sibling(target: Path, suffix: str = ".tmp") -> tuple[int, Path]:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, raw_path = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=suffix,
        dir=str(target.parent),
    )
    return fd, Path(raw_path)


def atomic_write_bytes(path: Path | str, data: bytes) -> Path:
    """Atomically write raw bytes to `path` via a sibling temporary file + `os.replace`."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError(f"atomic_write_bytes expected bytes-like object, got {type(data).__name__}")
    target = Path(path)
    fd, tmp_path = _temp_sibling(target, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                # Some virtual/network filesystems do not implement fsync on file descriptors.
                pass
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return target


def atomic_write_text(path: Path | str, text: str, *, encoding: str = "utf-8") -> Path:
    """Atomically write UTF-8 (or custom-encoded) text to `path`."""
    if not isinstance(text, str):
        raise TypeError(f"atomic_write_text expected str, got {type(text).__name__}")
    return atomic_write_bytes(path, text.encode(encoding))


def atomic_write_json(
    path: Path | str,
    payload: Any,
    *,
    indent: int | None = 1,
    sort_keys: bool = True,
    allow_nan: bool = False,
    ensure_ascii: bool = False,
    default: Callable[[Any], Any] | None = None,
    trailing_newline: bool = False,
) -> Path:
    """Serialize `payload` to strict JSON before touching disk, then swap into `path` atomically."""
    clean = payload if allow_nan else _sanitize_nonfinite(payload)
    serialized = json.dumps(
        clean,
        indent=indent,
        sort_keys=sort_keys,
        allow_nan=allow_nan,
        ensure_ascii=ensure_ascii,
        default=default,
    )
    if trailing_newline and not serialized.endswith("\n"):
        serialized += "\n"
    return atomic_write_text(path, serialized)


def atomic_write_parquet(
    path: Path | str,
    df: pd.DataFrame,
    *,
    index: bool = False,
    **kwargs: Any,
) -> Path:
    """Write a DataFrame to a sibling temporary parquet file, then `os.replace` onto `path`."""
    if not isinstance(df, pd.DataFrame):
        raise TypeError(f"atomic_write_parquet expected DataFrame, got {type(df).__name__}")
    target = Path(path)
    fd, tmp_path = _temp_sibling(target, suffix=".parquet.tmp")
    os.close(fd)
    try:
        df.to_parquet(tmp_path, index=index, **kwargs)
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return target
