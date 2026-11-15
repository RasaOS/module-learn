"""Channels — the only code that touches a target (PLAN §4).

Implemented: `shell` (P1), `http` (P2a-core).
Declared but not implemented yet: `browser` (P2b), `serial` and `camera` (P3/P4),
`desktop` (P5+). Asking for one raises a clear `not_implemented` error.
"""

from ..util import LearnError

IMPLEMENTED = ("shell", "http")
PLANNED = {"browser": "P2b", "serial": "P3", "camera": "P4", "desktop": "P5+"}


def make_channel(name, cfg, ctx):
    if name == "shell":
        from .shell import ShellChannel
        return ShellChannel(cfg, ctx)
    if name == "http":
        from .http import HttpChannel
        return HttpChannel(cfg, ctx)
    if name in PLANNED:
        raise LearnError("not_implemented", "the %s channel is planned for phase %s and not built yet"
                         % (name, PLANNED[name]))
    raise LearnError("unknown_channel", "unknown channel: " + str(name))
