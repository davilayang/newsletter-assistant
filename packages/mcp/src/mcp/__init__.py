"""newsletter-mcp shares the top-level name ``mcp`` with the upstream
modelcontextprotocol SDK. To allow both to coexist, this package extends
``__path__`` to also include the upstream ``mcp`` package directory so
``mcp.server.fastmcp``, ``mcp.types`` and friends remain importable while
local submodules (``mcp.pii``, ``mcp.app``, ``mcp.uri`` ...) are also found.
"""

import os as _os
import sys as _sys

_self_dir = _os.path.realpath(_os.path.dirname(__file__))
for _entry in _sys.path:
    if not _entry:
        continue
    _candidate = _os.path.realpath(_os.path.join(_entry, "mcp"))
    if _candidate == _self_dir:
        continue
    if _os.path.isfile(_os.path.join(_candidate, "__init__.py")):
        if _candidate not in __path__:
            __path__.append(_candidate)
        break
