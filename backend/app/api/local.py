"""Access boundary for desktop-only operations."""
from urllib.parse import urlsplit

from fastapi import HTTPException, Request


def local_only(request: Request):
    # Require an actual same-origin loopback UI. A relay uses a loopback HTTP
    # client too, so the transport peer alone is insufficient.
    local = ("localhost", "127.0.0.1", "::1")
    origin = request.headers.get("origin", "")
    if (not request.client or request.client.host not in local or request.url.hostname not in local
            or any(k in request.headers for k in ("x-forwarded-for", "cf-connecting-ip", "forwarded", "x-runfold-relayed"))
            or request.headers.get("x-runfold-local") != "studio"
            or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"
            or (origin and (urlsplit(origin).netloc != request.headers.get("host")
                            or urlsplit(origin).scheme not in ("http", "https")))):
        raise HTTPException(403, "请在电脑本机工作台进行此操作")
