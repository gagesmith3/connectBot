"""GET-only client for the Connect Core API (`/api/v1`, port 9090).

Authenticates with the bot's read-only `X-API-Key`; Core itself refuses any
non-GET from that key. A 400 "unknown parameter" reply keeps its `allowed`
list so Claude can correct the call.
"""

from __future__ import annotations

from .readonly_http import ReadOnlyHttp


class CoreClient(ReadOnlyHttp):
    pass
