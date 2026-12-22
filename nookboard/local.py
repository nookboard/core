"""How the Pi's own screen talks to the server.

Plugins with network access can reach the server from this machine too. They cannot see the home folder,
so whoever knows the token kept there is not a plugin. Standard library only: the display has no other packages.
"""

import json
import urllib.request
from pathlib import Path
from typing import Any

HEADER = "X-Nookboard-Screen"
TOKEN = "screen.token"  # Next to config.json.


class Server:
    def __init__(self, url: str, token: Path):
        self.url, self._token = url, token

    def open(self, path: str, body: Any = None, method: str | None = None, timeout: float = 5):
        """Like urlopen, and raises the same errors."""
        # Read every time: the display may start before the server has made the file.
        headers = {"Content-Type": "application/json", HEADER: self._token.read_text()}
        data = None if body is None else json.dumps(body).encode()
        call = urllib.request.Request(f"{self.url}/api/{path}", data, headers, method=method)
        return urllib.request.urlopen(call, timeout=timeout)
