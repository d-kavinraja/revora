"""SSRF protection for user-supplied provider URLs.

Validates that user-supplied URLs do not target private/internal networks
after DNS resolution. This prevents Server-Side Request Forgery attacks
via BYOK provider endpoints.
"""

import ipaddress
import logging
import socket
from urllib.parse import urlparse

logger = logging.getLogger(__name__)


class SSRFValidationError(Exception):
    """Raised when a URL fails SSRF validation."""


# RFC 1918 + link-local + loopback ranges
BLOCKED_NETWORKS = [
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("169.254.0.0/16"),  # Link-local
    ipaddress.ip_network("::1/128"),  # IPv6 loopback
    ipaddress.ip_network("fc00::/7"),  # IPv6 unique local
    ipaddress.ip_network("fe80::/10"),  # IPv6 link-local
]


def validate_provider_url(
    url: str,
    allow_http_self_hosted: bool = False,
) -> str:
    """Validate a provider URL against SSRF attacks.

    Resolves DNS and checks that the resolved IP is not in a private
    or link-local range. Enforces HTTPS unless self-hosted HTTP is
    explicitly allowed.

    Args:
        url: The URL to validate.
        allow_http_self_hosted: If True, allows http:// for localhost
            (for Ollama). Default False.

    Returns:
        The validated URL (unchanged).

    Raises:
        SSRFValidationError: If the URL fails validation.
    """
    if not url:
        return url

    try:
        parsed = urlparse(url)
    except Exception as e:
        raise SSRFValidationError(f"Invalid URL format: {e}")

    # Scheme validation
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise SSRFValidationError(f"Unsupported URL scheme: {scheme}")

    hostname = parsed.hostname
    if not hostname:
        raise SSRFValidationError("URL has no hostname")

    # Detect localhost hostnames for self-hosted Ollama opt-in
    is_localhost = hostname in ("localhost", "127.0.0.1", "::1", "0.0.0.0")

    # Self-hosted localhost opt-in: allow HTTP to loopback when explicitly
    # requested (e.g. local Ollama). This must be checked before the IP
    # range block since loopback addresses are in the blocked ranges.
    if scheme == "http" and is_localhost and allow_http_self_hosted:
        logger.info(f"Allowing HTTP to localhost (self-hosted Ollama): {hostname}")
        return url

    # DNS resolution — check resolved IPs against blocked private networks.
    # This catches SSRF via DNS rebinding, cloud metadata endpoints, etc.
    try:
        resolved_ips = socket.getaddrinfo(hostname, None)
    except socket.gaierror as e:
        raise SSRFValidationError(f"DNS resolution failed for {hostname}: {e}")

    for family, _, _, _, sockaddr in resolved_ips:
        ip_str = sockaddr[0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            continue

        for network in BLOCKED_NETWORKS:
            if ip in network:
                raise SSRFValidationError(
                    f"URL targets private/internal network: {ip} is in {network}. "
                    f"This could be an SSRF attack."
                )

    # Enforce HTTPS for non-localhost URLs
    if scheme == "http":
        raise SSRFValidationError(
            f"HTTP not allowed for {hostname}. Use HTTPS, or set "
            f"ALLOW_HTTP_SELF_HOSTED=true for local Ollama."
        )

    return url


def validate_url_safe(url: str, allow_http_self_hosted: bool = False) -> bool:
    """Check if a URL is safe without raising an exception.

    Args:
        url: The URL to check.
        allow_http_self_hosted: If True, allows http:// for localhost.

    Returns:
        True if safe, False if blocked.
    """
    try:
        validate_provider_url(url, allow_http_self_hosted)
        return True
    except SSRFValidationError:
        return False


_METADATA_NETWORKS = (
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("100.100.100.200/32"),
    ipaddress.ip_network("fd00:ec2::254/128"),
)
_SHARED_NETWORKS = (ipaddress.ip_network("100.64.0.0/10"),)


def _resolved_addresses(
    hostname: str,
) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    try:
        infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror as exc:
        raise SSRFValidationError(
            f"DNS resolution failed for {hostname}: {exc}"
        ) from exc
    addresses = []
    for _family, _type, _proto, _canonname, sockaddr in infos:
        try:
            addresses.append(ipaddress.ip_address(sockaddr[0]))
        except ValueError:
            continue
    if not addresses:
        raise SSRFValidationError(
            f"DNS resolution returned no addresses for {hostname}"
        )
    return addresses


def is_private_address(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> bool:
    """True when an address is loopback, RFC1918 or IPv6 unique-local."""
    mapped = getattr(address, "ipv4_mapped", None)
    if mapped is not None:
        address = mapped
    return bool(
        address.is_loopback
        or address.is_private
        or address in ipaddress.ip_network("fc00::/7")
    )


def validate_model_endpoint(url: str) -> str:
    """Validate a user-supplied OpenAI-compatible model endpoint.

    Policy is deployment-aware and fails closed:

    * Cloud mode always requires HTTPS and a public address; private/loopback
      endpoints are rejected even when the caller can reach them.
    * Self-hosted/local deployments may opt into private/loopback endpoints
      with ALLOW_PRIVATE_MODEL_ENDPOINTS or an explicit host allowlist.
      HTTP is then accepted only for private/loopback hosts.
    * Metadata, link-local, shared-address, multicast and unspecified targets
      are rejected in every mode. Redirects are bounded by callers.
    """
    from app.core.config import settings

    raw = (url or "").strip()
    if not raw:
        raise SSRFValidationError("Model endpoint URL is required.")
    if len(raw) > 500:
        raise SSRFValidationError("Model endpoint URL is too long.")
    try:
        parsed = urlparse(raw)
    except Exception as exc:
        raise SSRFValidationError(f"Invalid URL format: {exc}") from exc
    if parsed.username or parsed.password:
        raise SSRFValidationError(
            "Model endpoint URL must not contain credentials."
        )
    if parsed.fragment:
        raise SSRFValidationError(
            "Model endpoint URL must not contain a fragment."
        )
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise SSRFValidationError(f"Unsupported URL scheme: {scheme}")
    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise SSRFValidationError("Model endpoint URL has no hostname.")
    if len(hostname) > 253:
        raise SSRFValidationError("Model endpoint hostname is too long.")

    mode = settings.deployment_mode()
    allowlist = settings.model_endpoint_allowlist()
    allowlisted = hostname in allowlist
    allow_private = mode in {"self_hosted", "local"} and (
        settings.ALLOW_PRIVATE_MODEL_ENDPOINTS or allowlisted
    )
    # Cloud mode never permits private targets, even for an allowlisted host:
    # an allowlist entry must not become an SSRF bypass. Resolution still
    # rejects metadata/link-local/shared addresses in every mode.
    addresses = _resolved_addresses(hostname)
    for address in addresses:
        mapped = getattr(address, "ipv4_mapped", None) or address
        if (
            mapped.is_link_local
            or mapped.is_multicast
            or mapped.is_unspecified
            or mapped.is_reserved
            or any(mapped in network for network in _METADATA_NETWORKS)
            or any(mapped in network for network in _SHARED_NETWORKS)
        ):
            raise SSRFValidationError(
                "Model endpoint targets a blocked metadata, link-local or "
                "shared address."
            )
        if not allow_private and is_private_address(mapped):
            raise SSRFValidationError(
                "Model endpoint targets a private/internal network."
            )

    if scheme == "http":
        all_private = all(is_private_address(address) for address in addresses)
        if mode == "cloud" or not allow_private or not all_private:
            raise SSRFValidationError(
                "HTTP is only allowed for private endpoints in "
                "self-hosted/local deployments."
            )
    return raw.rstrip("/")
