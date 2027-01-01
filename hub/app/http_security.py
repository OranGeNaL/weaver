"""HTTP security helpers: trusted proxy scheme, Origin/CSRF checks, body limits and response headers."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

from fastapi import Request

from app.config import Settings

HSTS_HEADER = "Strict-Transport-Security"
HSTS_VALUE = "max-age=31536000; includeSubDomains"

PWA_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob: https:; "
    "media-src 'self' blob: https:; "
    "connect-src 'self'; "
    "worker-src 'self'; "
    "manifest-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "frame-ancestors 'none'; "
    "form-action 'self'"
)

ADMIN_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "media-src 'none'; "
    "connect-src 'self'; "
    "font-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "frame-ancestors 'none'; "
    "form-action 'self'"
)

# endpoints that legitimately receive multipart bodies instead of JSON
MULTIPART_PATHS = (
    "/api/uploads",
    "/api/uploads/commit",
    "/api/assistant/tasks",
    "/api/assistant/chat",
)
MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _parse_ips(raw: str) -> set[str]:
    out: set[str] = set()
    for item in (raw or "").split(","):
        value = item.strip()
        # never honour a wildcard: only explicitly enumerated proxy IPs/CIDRs are trusted
        if value and value != "*":
            out.add(value)
    return out


def _is_ip_in(ip_text: str, allowed: set[str]) -> bool:
    if not allowed:
        return False
    try:
        ip = ipaddress.ip_address(ip_text)
    except ValueError:
        return ip_text in allowed
    for item in allowed:
        try:
            if "/" in item:
                if ip in ipaddress.ip_network(item, strict=False):
                    return True
            elif ip == ipaddress.ip_address(item):
                return True
        except ValueError:
            continue
    return False


def client_host(request: Request) -> str:
    if request.client is not None and request.client.host:
        return request.client.host
    return "unknown"


def is_trusted_proxy(request: Request, settings: Settings) -> bool:
    state = request.scope.get("state") or {}
    if isinstance(state, dict) and "proxy_trusted" in state:
        return bool(state["proxy_trusted"])
    peer = state.get("peer_ip") if isinstance(state, dict) else None
    return _is_ip_in(str(peer or client_host(request)), _parse_ips(settings.trusted_forwarded_ips))


def effective_scheme(request: Request, settings: Settings) -> str:
    forwarded = request.headers.get("x-forwarded-proto")
    if forwarded and is_trusted_proxy(request, settings):
        # the nearest trusted proxy's value is the rightmost non-empty one (client-supplied prefix is spoofable)
        value = next((v.strip().lower() for v in reversed(forwarded.split(",")) if v.strip()), "")
        if value in ("http", "https"):
            return value
    return request.url.scheme


def is_https(request: Request, settings: Settings) -> bool:
    if settings.public_hub_url.startswith("https://"):
        return True
    return effective_scheme(request, settings) == "https"


def allowed_origins(request: Request, settings: Settings) -> set[str]:
    out: set[str] = set()
    if settings.public_hub_url:
        p = urlsplit(settings.public_hub_url)
        if p.scheme and p.netloc:
            out.add(f"{p.scheme}://{p.netloc}".lower())
    host = request.headers.get("host") or ""
    if host:
        out.add(f"http://{host}".lower())
        out.add(f"https://{host}".lower())
    scheme = effective_scheme(request, settings)
    out.add(f"{scheme}://{host}".lower())
    return out


def origin_allowed(request: Request, settings: Settings) -> bool:
    """Checks Origin/Referer and Sec-Fetch-Site for a cookie-authenticated state-changing request."""
    sec_fetch = (request.headers.get("sec-fetch-site") or "").strip().lower()
    if sec_fetch == "cross-site":
        return False
    origin = request.headers.get("origin")
    allowed = allowed_origins(request, settings)
    if origin is not None:
        origin = origin.strip().lower()
        if origin == "null":
            return False
        if origin not in allowed:
            return False
        return True
    referer = request.headers.get("referer")
    if referer:
        p = urlsplit(referer.strip())
        origin = f"{p.scheme}://{p.netloc}".lower()
        if origin not in allowed:
            return False
    return True


def is_multipart_exempt(path: str) -> bool:
    if path in MULTIPART_PATHS:
        return True
    return path.startswith("/api/uploads/") or path.startswith("/api/library/albums/")


def wants_json(request: Request) -> bool:
    ctype = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    return ctype == "application/json" or ctype.endswith("+json")


def body_limit_for(request: Request, settings: Settings) -> int | None:
    if request.method not in MUTATING_METHODS:
        return None
    path = request.url.path
    if not path.startswith("/api/"):
        return None
    ctype = (request.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if ctype.startswith("multipart/form-data"):
        if path in ("/api/assistant/tasks", "/api/assistant/chat"):
            return settings.cfg.assistant.max_request_mb * 1024 * 1024
        return settings.cfg.uploads.max_request_mb * 1024 * 1024
    # any non-multipart mutating API body (JSON or otherwise) is bounded by the JSON limit
    return settings.cfg.security.max_json_body_mb * 1024 * 1024


def security_headers_for(path: str) -> dict[str, str]:
    headers = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    }
    is_admin = path == "/admin" or path.startswith("/admin/")
    headers["Referrer-Policy"] = "no-referrer" if is_admin else "strict-origin-when-cross-origin"
    if not path.startswith("/api/"):
        headers["Content-Security-Policy"] = ADMIN_CSP if is_admin else PWA_CSP
    return headers
