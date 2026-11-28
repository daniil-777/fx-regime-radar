"""Compatibility shim forwarding `ask.rules` to `fxradar.ask.rules` (PKG-01)."""

import sys as _sys

from fxradar.ask import rules as _mod
from fxradar.ask.rules import *  # noqa: F401,F403

_sys.modules[__name__] = _mod
