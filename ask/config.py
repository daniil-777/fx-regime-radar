"""Compatibility shim forwarding `ask.config` to `fxradar.ask.config` (PKG-01)."""

import sys as _sys

from fxradar.ask import config as _mod
from fxradar.ask.config import *  # noqa: F401,F403

_sys.modules[__name__] = _mod
