"""Compatibility shim forwarding `ask.route` to `fxradar.ask.route` (PKG-01)."""

import sys as _sys

from fxradar.ask import route as _mod
from fxradar.ask.route import *  # noqa: F401,F403

_sys.modules[__name__] = _mod
