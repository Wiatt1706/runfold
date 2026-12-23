"""Access boundary for desktop-only operations."""
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})
_PROXY_HEADERS = ("cf-connecting-ip", "x-forwarded-for", "forwarded", "x-runfold-relayed")


def is_remote_peer(client_host: str, headers) -> bool:
    return any(key in headers for key in _PROXY_HEADERS) or client_host not in _LOOPBACK_HOSTS


def same_origin_headers(headers) -> bool:
    """Reject browser requests from another origin while allowing native HTTP/WS clients."""
    origin = (headers.get("origin") or "").strip()
    if origin:
        try:
            parsed = urlsplit(origin)
        except ValueError:
            return False
        host = (headers.get("host") or "").strip().lower()
        if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.netloc.lower() != host:
            return False
    fetch_site = (headers.get("sec-fetch-site") or "").strip().lower()
    if fetch_site and fetch_site not in ("same-origin", "none"):
        return False
    return True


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
