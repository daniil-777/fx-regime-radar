"""Module entrypoint for `python -m fxradar`."""

from __future__ import annotations

from fxradar.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
