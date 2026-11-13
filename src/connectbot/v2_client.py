"""GET-only client for connectFastAPI `/v2` (port 8100).

Refuses any path outside `/v2/`: the bot no longer reads v1.
"""

from __future__ import annotations

from .readonly_http import ReadOnlyHttp


class V2Client(ReadOnlyHttp):
    def _check_path(self, path: str) -> None:
        if not path.startswith("/v2/"):
            raise ValueError("V2Client only reads /v2/ paths")
