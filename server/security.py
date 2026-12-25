"""Who may call the backend: the web UI and local tools.

Anything listening on 127.0.0.1 can be reached by every web page the user
opens, so the API checks each request:

* **Host** must be 127.0.0.1 or localhost, which stops DNS rebinding (a site
  whose name resolves to 127.0.0.1 would otherwise count as same-origin).
* **Origin**, when the browser sends one, must be the web UI's own (the
  backend's port, and Vite's with `--dev`); any other site or a browser
  extension is refused.
* A request without an Origin that a browser marks cross-site (an `<img>` or
  `no-cors` fetch) or `none` on a fetch (a browser extension's GET: Edge sends
  no Origin there) is refused too.

Requests from local programs (curl, `atlas`) send no Origin and pass: they
already run as the user.
"""

from __future__ import annotations

from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse

LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}


def trusted_origins(ports: Any, *, dev: bool) -> set[str]:
    """The web UI's own origins: the backend's port, and Vite's only in `--dev`.

    Vite's port (5173 by default) is every Vite project's default. Trusting it
    while the backend serves the UI itself gave any page on `localhost:5173`
    the whole API, `POST /api/mcp` (an arbitrary command) included.
    """
    allowed = [ports.backend, *([ports.client] if dev else [])]
    return {f"http://{host}:{port}" for host in ("127.0.0.1", "localhost") for port in allowed}


def guard(trusted_origins: set[str]):
    """The middleware: refuse what is not the web UI or a local tool."""

    async def middleware(request: Request, call_next):
        host = request.headers.get("host", "").rsplit(":", 1)[0]
        if host not in LOCAL_HOSTS:
            return JSONResponse({"detail": f"unexpected Host {host!r}"}, status_code=403)
        origin = request.headers.get("origin")
        if origin and origin not in trusted_origins:
            return JSONResponse({"detail": f"requests from {origin} are not allowed"}, status_code=403)
        if not origin and _from_elsewhere(request.headers.get("sec-fetch-site"), request.headers.get("sec-fetch-mode")):
            return JSONResponse({"detail": "requests from other sites and browser extensions are not allowed"},
                                status_code=403)
        return await call_next(request)

    return middleware


def _from_elsewhere(site: str | None, mode: str | None) -> bool:
    """Whether a request without an Origin came from another site or a browser extension.

    - cross-site: an `<img>` or `no-cors` fetch from some page;
    - `Sec-Fetch-Site: none` on a fetch, not a navigation: what Edge sends for
      an extension page's or worker's GET (measured). Without this, any
      installed extension allowed on all sites could read every chat.

    Local programs (curl, `atlas`) send no fetch metadata at all, and an address
    typed in the address bar is a navigation: both pass.
    """
    return site == "cross-site" or (site == "none" and mode not in (None, "navigate"))


__all__ = ["guard", "trusted_origins"]
