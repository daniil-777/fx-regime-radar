"""Compatibility shim forwarding `ask.retrieve` to `fxradar.ask.retrieve` (PKG-01)."""

import sys as _sys

from fxradar.ask import retrieve as _mod
from fxradar.ask.retrieve import *  # noqa: F401,F403

_sys.modules[__name__] = _mod
