import ipaddress
import socket
from urllib.parse import urlparse, urlunparse

_BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
    "metadata",
    "169.254.169.254",
}


class SSRFError(ValueError):
    """Raised when a URL resolves to a blocked or non-public network target."""


def _is_blocked_ip(ip_str: str) -> bool:
    ip = ipaddress.ip_address(ip_str)
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_public_url(url: str, *, allow_private: bool = False) -> str:
    """
    Validate that a URL uses http/https and does not resolve to private,
    loopback, link-local, or cloud metadata addresses.
    """
    cleaned = (url or "").strip()
    if not cleaned:
        raise SSRFError("URL cannot be empty")
    if len(cleaned) > 2048:
        raise SSRFError("URL exceeds maximum length of 2048 characters")

    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise SSRFError("Only http and https URLs are permitted")
    if not parsed.netloc or not parsed.hostname:
        raise SSRFError("URL must include a valid hostname")
    if parsed.username or parsed.password:
        raise SSRFError("Embedded credentials in target URLs are not permitted")

    hostname = parsed.hostname.lower().rstrip(".")
    if allow_private:
        return cleaned

    if hostname in _BLOCKED_HOSTNAMES or hostname.endswith((".local", ".internal")):
        raise SSRFError(f"Host '{hostname}' is blocked by SSRF policy")

    # Direct IP literal check
    try:
        if _is_blocked_ip(hostname):
            raise SSRFError(f"IP address '{hostname}' is not publicly routable")
        return cleaned
    except ValueError:
        pass

    # DNS resolution check
    try:
        addr_infos = socket.getaddrinfo(hostname, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise SSRFError(f"DNS resolution failed for '{hostname}': {exc}") from exc

    for info in addr_infos:
        ip_str = info[4][0]
        if _is_blocked_ip(ip_str):
            raise SSRFError(f"Host '{hostname}' resolves to blocked IP '{ip_str}'")

    return cleaned


def is_safe_url_for_browser(url: str, *, allow_private: bool = False) -> bool:
    try:
        validate_public_url(url, allow_private=allow_private)
        return True
    except SSRFError:
        return False


def mask_proxy_url(proxy_url: str) -> str:
    """Mask embedded username/password in proxy URLs before exposing to clients or logs."""
    parsed = urlparse(proxy_url)
    if not parsed.username and not parsed.password:
        return proxy_url
    host = parsed.hostname or ""
    port = f":{parsed.port}" if parsed.port else ""
    netloc = f"***:***@{host}{port}"
    return urlunparse((parsed.scheme, netloc, parsed.path, parsed.params, parsed.query, parsed.fragment))
