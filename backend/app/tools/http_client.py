"""SSRF-hardened outbound HTTP client used by the HTTP Request node and every network tool.

Protections:
* Only http/https, only allowed ports (default 80/443), no credentials in URLs.
* The hostname is resolved once; *every* resolved address must be public (no loopback, private,
  link-local, CGNAT, multicast, reserved, unique-local or cloud-metadata addresses). The connection is
  then pinned to the validated IP (TLS SNI and Host header keep the original name), which defeats DNS
  rebinding between check and use.
* Redirects are followed manually (max N) and every hop is re-validated.
* Strict timeouts, a streamed response-size cap, an allow-list of methods and request headers.
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from app.config import get_settings

ALLOWED_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"}
READ_ONLY_METHODS = {"GET", "HEAD"}
ALLOWED_REQUEST_HEADERS = {
    "accept",
    "accept-language",
    "content-type",
    "if-none-match",
    "if-modified-since",
}
BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "metadata",
    "metadata.google.internal",
    "metadata.goog",
    "instance-data",
    "instance-data.ec2.internal",
}
BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".intranet", ".lan", ".home.arpa", ".corp")
_EXTRA_BLOCKED_NETWORKS = [
    ipaddress.ip_network("0.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),  # CGNAT
    ipaddress.ip_network("169.254.0.0/16"),  # link-local incl. 169.254.169.254 metadata
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("198.18.0.0/15"),
    ipaddress.ip_network("fd00:ec2::/32"),  # AWS IPv6 metadata
    ipaddress.ip_network("64:ff9b::/96"),  # NAT64 can map to private v4
    ipaddress.ip_network("2002::/16"),  # 6to4 can embed private v4
]


class HttpToolError(Exception):
    """A request was blocked or failed. The message is safe to show to users and models."""


Resolver = Callable[[str, int], list[str]]


def _system_resolver(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({str(info[4][0]) for info in infos})


_resolver: Resolver = _system_resolver
_transport: httpx.BaseTransport | None = None  # tests inject httpx.MockTransport


def set_test_hooks(resolver: Resolver | None = None, transport: httpx.BaseTransport | None = None) -> None:
    global _resolver, _transport
    _resolver = resolver or _system_resolver
    _transport = transport


def is_public_ip(value: str) -> bool:
    try:
        ip = ipaddress.ip_address(value.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local:
        return False
    return not any(ip in net for net in _EXTRA_BLOCKED_NETWORKS if net.version == ip.version)


@dataclass
class ValidatedTarget:
    url: str
    scheme: str
    host: str
    port: int
    ip: str
    path_and_query: str


def validate_url(url: str) -> ValidatedTarget:
    settings = get_settings()
    if not isinstance(url, str) or len(url) > 2048:
        raise HttpToolError("URL is missing or too long.")
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise HttpToolError("Only http and https URLs are allowed.")
    if parts.username or parts.password:
        raise HttpToolError("Credentials in URLs are not allowed; use a workspace credential instead.")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise HttpToolError("URL has no host.")
    if host in BLOCKED_HOSTNAMES or host.endswith(BLOCKED_SUFFIXES):
        raise HttpToolError(f"Requests to '{host}' are blocked.")
    try:
        port = parts.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise HttpToolError("Invalid port.") from exc
    if port not in settings.allowed_ports:
        raise HttpToolError(f"Port {port} is not allowed.")
    try:
        literal = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        literal = None
    if literal is not None:
        addresses = [str(literal)]
    else:
        try:
            addresses = _resolver(host, port)
        except (OSError, UnicodeError) as exc:
            raise HttpToolError(f"Could not resolve '{host}'.") from exc
    if not addresses:
        raise HttpToolError(f"Could not resolve '{host}'.")
    for address in addresses:
        if not is_public_ip(address):
            raise HttpToolError(f"'{host}' resolves to a private or reserved address; request blocked.")
    path = urlunsplit(("", "", parts.path or "/", parts.query, ""))
    return ValidatedTarget(
        url=url.strip(), scheme=scheme, host=host, port=port, ip=addresses[0], path_and_query=path
    )


@dataclass
class HttpResult:
    status_code: int
    url: str
    headers: dict[str, str]
    body: bytes
    truncated: bool
    redirects: list[str] = field(default_factory=list)

    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        import json

        return json.loads(self.body.decode("utf-8", errors="replace"))


def sanitize_headers(headers: dict[str, str] | None) -> dict[str, str]:
    clean: dict[str, str] = {}
    for name, value in (headers or {}).items():
        lname = str(name).strip().lower()
        sval = str(value)
        if "\n" in sval or "\r" in sval or len(sval) > 1000:
            raise HttpToolError(f"Header '{name}' has an invalid value.")
        if lname in ALLOWED_REQUEST_HEADERS or (lname.startswith("x-") and lname not in ("x-forwarded-for",)):
            if not all(c.isalnum() or c == "-" for c in lname):
                raise HttpToolError(f"Header name '{name}' is invalid.")
            clean[lname] = sval
        else:
            raise HttpToolError(
                f"Header '{name}' is not allowed. Allowed: {', '.join(sorted(ALLOWED_REQUEST_HEADERS))} and X-* "
                "headers. Authentication is added from workspace credentials."
            )
    return clean


def request(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    auth_headers: dict[str, str] | None = None,
    body: bytes | None = None,
    timeout: float | None = None,
    max_bytes: int | None = None,
    allowed_domains: list[str] | None = None,
) -> HttpResult:
    settings = get_settings()
    method = method.upper()
    if method not in ALLOWED_METHODS:
        raise HttpToolError(f"Method {method} is not allowed.")
    limit = min(max_bytes or settings.http_tool_max_response_bytes, settings.http_tool_max_response_bytes)
    timeout = min(timeout or settings.http_tool_timeout_seconds, settings.http_tool_timeout_seconds)
    request_headers = sanitize_headers(headers)
    request_headers["user-agent"] = "AgentForgeAI/1.0 (+workflow http tool)"
    redirects: list[str] = []
    current_url = url
    current_method, current_body = method, body
    origin_host: str | None = None
    for _hop in range(settings.http_tool_max_redirects + 1):
        target = validate_url(current_url)
        if allowed_domains and not host_allowed(target.host, allowed_domains):
            raise HttpToolError(f"'{target.host}' is not in this workspace's allowed domain list.")
        origin_host = origin_host or target.host
        hdrs = dict(request_headers)
        if auth_headers and target.host == origin_host:
            hdrs.update(auth_headers)  # never forward credentials to a different host after a redirect
        hdrs["host"] = target.host if target.port in (80, 443) else f"{target.host}:{target.port}"
        ip_host = f"[{target.ip}]" if ":" in target.ip else target.ip
        pinned = f"{target.scheme}://{ip_host}:{target.port}{target.path_and_query}"
        extensions: dict[str, Any] = {"sni_hostname": target.host} if target.scheme == "https" else {}
        try:
            with httpx.Client(
                timeout=httpx.Timeout(timeout, connect=min(5.0, timeout)),
                follow_redirects=False,
                transport=_transport,
                trust_env=False,
            ) as client:
                req = client.build_request(
                    current_method, pinned, headers=hdrs, content=current_body, extensions=extensions
                )
                response = client.send(req, stream=True)
                try:
                    # Write requests are approved for one exact URL, so they never follow redirects.
                    if (
                        response.is_redirect
                        and response.headers.get("location")
                        and method in READ_ONLY_METHODS
                    ):
                        next_url = urljoin(current_url, response.headers["location"])
                        redirects.append(next_url)
                        current_url = next_url
                        continue
                    chunks: list[bytes] = []
                    size = 0
                    truncated = False
                    for chunk in response.iter_bytes():
                        size += len(chunk)
                        if size > limit:
                            chunks.append(chunk[: max(0, limit - (size - len(chunk)))])
                            truncated = True
                            break
                        chunks.append(chunk)
                    return HttpResult(
                        status_code=response.status_code,
                        url=current_url,
                        headers={
                            k.lower(): v for k, v in response.headers.items() if k.lower() != "set-cookie"
                        },
                        body=b"".join(chunks),
                        truncated=truncated,
                        redirects=redirects,
                    )
                finally:
                    response.close()
        except httpx.TimeoutException as exc:
            raise HttpToolError(f"Request to {target.host} timed out after {timeout:.0f}s.") from exc
        except httpx.HTTPError as exc:
            raise HttpToolError(f"Request to {target.host} failed: {type(exc).__name__}.") from exc
    raise HttpToolError(f"Too many redirects (max {settings.http_tool_max_redirects}).")


def host_allowed(host: str, domains: list[str]) -> bool:
    """True if host equals one of the domains or is a subdomain of one (``*.`` prefixes are optional)."""
    for d in domains:
        d = d.strip().lower().lstrip("*.").rstrip(".")
        if d and (host == d or host.endswith("." + d)):
            return True
    return False
