"""Compatibility shim forwarding `ask.render` to `fxradar.ask.render` (PKG-01)."""

import sys as _sys

from fxradar.ask import render as _mod
from fxradar.ask.render import *  # noqa: F401,F403

_sys.modules[__name__] = _mod
