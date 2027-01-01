"""Unified egress/SSRF guard: allowlisted hosts, private-IP blocking, manual redirects and bounded reads."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from dataclasses import dataclass
from typing import Any, cast
from urllib.parse import urljoin, urlsplit

import httpx


class EgressError(Exception):
    """An outbound request was rejected by the egress policy."""


class ResponseTooLarge(EgressError):
    """A response exceeded the configured byte limit."""


class EgressUnavailable(EgressError):
    """A host could not be resolved: an upstream network failure, not an invalid URL."""


@dataclass(frozen=True)
class ResolvedURL:
    url: str
    host: str
    port: int
    addresses: tuple[str, ...]


def _match_host(host: str, patterns: tuple[str, ...] | list[str] | None, *, exact: bool = False) -> bool:
    if not patterns:
        return True
    host = host.lower().rstrip(".")
    for raw in patterns:
        p = raw.strip().lower()
        if not p:
            continue
        if exact:
            if host == p:
                return True
            continue
        if p == "*":
            return True
        if p.startswith("*."):
            suffix = p[1:]  # ".example.com"
            if host.endswith(suffix) and len(host) > len(suffix):
                return True
        elif host == p or host.endswith("." + p):
            return True
    return False


def _is_forbidden_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return not ip.is_global


def _resolve_host(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    out: list[str] = []
    for info in infos:
        addr = str(cast(str | int, info[4][0]))
        if addr not in out:
            out.append(addr)
    return out


async def resolve_host(host: str, port: int) -> list[str]:
    return await asyncio.to_thread(_resolve_host, host, port)


async def validate_url(
    url: str,
    *,
    allow_hosts: tuple[str, ...] | list[str] | None = None,
    allow_private_hosts: tuple[str, ...] | list[str] | None = None,
    allow_ports: tuple[int, ...] | list[int] | None = None,
    strict_hosts: bool = False,
) -> ResolvedURL:
    """Validates scheme/host/port and every resolved address of `url`; raises EgressError when unsafe."""
    if not isinstance(url, str) or not url.strip():
        raise EgressError("Пустой URL")
    text = url.strip()
    if any(ch.isspace() for ch in text):
        raise EgressError("Некорректный URL")
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https"):
        raise EgressError(f"Недопустимая схема URL: {parts.scheme or 'нет'}")
    if parts.username is not None or parts.password is not None:
        raise EgressError("URL не должен содержать учётные данные")
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        raise EgressError("URL без хоста")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError as e:
        raise EgressError("Недопустимый порт URL") from e
    allowed_ports = set(allow_ports) if allow_ports is not None else {80, 443}
    if port not in allowed_ports:
        raise EgressError("Недопустимый порт URL")
    if allow_hosts is not None and not _match_host(host, allow_hosts, exact=strict_hosts):
        raise EgressError(f"Хост не разрешён политикой исходящих запросов: {host}")
    allow_private = allow_private_hosts is not None and _match_host(host, allow_private_hosts)

    literal: ipaddress.IPv4Address | ipaddress.IPv6Address | None = None
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        addresses: tuple[str, ...] = (str(literal),)
    else:
        try:
            resolved = tuple(await resolve_host(host, port))
        except OSError as e:
            from app.config import get_settings

            if get_settings().environment == "development":
                resolved = ()
            else:
                raise EgressUnavailable(f"Не удалось разрешить хост: {host}") from e
        addresses = resolved
    for addr in addresses:
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError as e:
            raise EgressError("Некорректный адрес хоста") from e
        if not allow_private and _is_forbidden_ip(ip):
            raise EgressError("Запрос к внутреннему или зарезервированному адресу запрещён")
    return ResolvedURL(url=text, host=host, port=port, addresses=addresses)


async def read_limited(response: httpx.Response, max_bytes: int) -> bytes:
    """Reads a response body with a hard byte limit (Content-Length and actual streamed bytes)."""
    declared = response.headers.get("content-length")
    if declared:
        try:
            if int(declared) > max_bytes:
                raise ResponseTooLarge("Ответ превышает допустимый размер")
        except ValueError:
            pass
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total > max_bytes:
            raise ResponseTooLarge("Ответ превышает допустимый размер")
        chunks.append(chunk)
    return b"".join(chunks)


async def safe_request(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    max_redirects: int = 5,
    allow_hosts: tuple[str, ...] | list[str] | None = None,
    allow_private_hosts: tuple[str, ...] | list[str] | None = None,
    allow_ports: tuple[int, ...] | list[int] | None = None,
    strict_hosts: bool = False,
    stream: bool = False,
    **kwargs: Any,
) -> httpx.Response:
    """Sends a request with manual redirect handling; every hop is re-validated by `validate_url`.

    `stream=True` returns an unread streaming response and closes redirect hops without buffering their bodies;
    the caller must then read it through `read_limited` and close it (e.g. in `finally`).
    """
    current = url
    method = method.upper()
    for hop in range(max_redirects + 1):
        await validate_url(
            current,
            allow_hosts=allow_hosts,
            allow_private_hosts=allow_private_hosts,
            allow_ports=allow_ports,
            strict_hosts=strict_hosts,
        )
        if stream:
            response = await client.send(client.build_request(method, current, **kwargs), stream=True)
        else:
            response = await client.request(method, current, follow_redirects=False, **kwargs)
        if response.status_code not in (301, 302, 303, 307, 308):
            return response
        location = response.headers.get("location")
        if not location:
            return response
        await response.aclose()
        if hop >= max_redirects:
            raise EgressError("Слишком много редиректов")
        current = urljoin(current, location)
        if response.status_code == 303:
            method = "GET"
            kwargs.pop("content", None)
            kwargs.pop("data", None)
            kwargs.pop("json", None)
    raise EgressError("Слишком много редиректов")
