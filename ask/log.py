"""Compatibility shim forwarding `ask.log` to `fxradar.ask.log` (PKG-01)."""

import sys as _sys

from fxradar.ask import log as _mod
from fxradar.ask.log import *  # noqa: F401,F403

_sys.modules[__name__] = _mod
