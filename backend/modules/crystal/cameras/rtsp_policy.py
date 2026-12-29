"""Validate RTSP camera sources against an operator-authored policy.

This module deliberately performs no DNS resolution or network I/O. The
standalone runtime remains responsible for resolving and pinning DNS answers,
rejecting redirects, and enforcing the confined decoder connection.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit


class RTSPPolicyUnavailable(RuntimeError):
    """The operator policy is absent or invalid, so registration stays closed."""


class RTSPValidationError(ValueError):
    """The requested camera source is invalid or outside the policy."""


@dataclass(frozen=True)
class _Endpoint:
    scheme: str
    hostname: str
    port: int
    path: str


_FACTORY_ADDRESS_NETWORKS = tuple(
    ipaddress.ip_network(value)
    for value in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
    )
)
_PRIVATE_HOSTNAME_SUFFIXES = (".local", ".lan", ".internal", ".home", ".test")
_ASCII_CONTROL_LIMIT = 32


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def _parse_endpoint(value: str) -> _Endpoint:
    if (
        not isinstance(value, str)
        or not value
        or any(ord(char) < _ASCII_CONTROL_LIMIT for char in value)
    ):
        raise ValueError("Invalid RTSP endpoint")
    if "\\" in value or any(char.isspace() for char in value):
        raise ValueError("Invalid RTSP endpoint")
    try:
        parsed = urlsplit(value)
        port = parsed.port or 554
    except ValueError as exc:
        raise ValueError("Invalid RTSP endpoint") from exc
    if (
        parsed.scheme != "rtsp"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.port == 0
    ):
        raise ValueError("RTSP source must be a credential-free rtsp:// URL")
    hostname = parsed.hostname.lower().rstrip(".")
    if not hostname or "%" in hostname:
        raise ValueError("Invalid RTSP hostname")
    return _Endpoint(parsed.scheme, hostname, port, parsed.path or "/")


def _safe_address(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    try:
        address = ipaddress.ip_address(value)
    except ValueError as exc:
        raise ValueError("Invalid RTSP IP address") from exc
    if (
        address.is_unspecified
        or address.is_multicast
        or address.is_reserved
        or not any(
            address.version == network.version and address in network
            for network in _FACTORY_ADDRESS_NETWORKS
        )
    ):
        raise ValueError("RTSP source must remain on an approved private network.")
    return address


def _network(value: str) -> ipaddress.IPv4Network | ipaddress.IPv6Network:
    try:
        network = ipaddress.ip_network(value, strict=False)
    except ValueError as exc:
        raise ValueError("Invalid RTSP allowed IP network") from exc
    if network.prefixlen == 0:
        raise ValueError("An unrestricted RTSP IP network is not allowed")
    _safe_address(str(network.network_address))
    if isinstance(network, ipaddress.IPv4Network):
        _safe_address(str(network.broadcast_address))
    return network


def _address_in_networks(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
    networks: Sequence[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    return any(address.version == network.version and address in network for network in networks)


def _validate_source_shape(config: dict[str, Any]) -> _Endpoint:
    if set(config) != {"url"} or not isinstance(config.get("url"), str):
        raise ValueError("RTSP source configuration must contain only a URL")
    endpoint = _parse_endpoint(config["url"].strip())
    if _is_ip(endpoint.hostname):
        _safe_address(endpoint.hostname)
    elif not (
        "." not in endpoint.hostname or endpoint.hostname.endswith(_PRIVATE_HOSTNAME_SUFFIXES)
    ):
        raise ValueError("RTSP source must remain on an approved private network.")
    return endpoint


def _parse_policy(
    allowed_endpoints: Sequence[str], allowed_ips: Sequence[str]
) -> tuple[list[_Endpoint], list[ipaddress.IPv4Network | ipaddress.IPv6Network]]:
    endpoints = [_parse_endpoint(value) for value in allowed_endpoints]
    networks = [_network(value) for value in allowed_ips]
    for endpoint in endpoints:
        if _is_ip(endpoint.hostname):
            _safe_address(endpoint.hostname)
        elif not networks:
            raise ValueError("Hostname RTSP endpoints require approved IP networks")
    return endpoints, networks


def validate_rtsp_source(
    config: dict[str, Any],
    *,
    allowed_endpoints: Sequence[str],
    allowed_ips: Sequence[str],
    egress_policy: str | None,
) -> dict[str, Any]:
    """Return a source config only when it is inside the complete operator policy."""
    try:
        endpoint = _validate_source_shape(config)
    except ValueError as exc:
        raise RTSPValidationError(str(exc)) from exc

    if not allowed_endpoints or not isinstance(egress_policy, str) or not egress_policy.strip():
        raise RTSPPolicyUnavailable(
            "Live RTSP acquisition is unavailable until endpoint, DNS and redirect "
            "restrictions can be enforced by a confined connector."
        )
    try:
        endpoints, networks = _parse_policy(allowed_endpoints, allowed_ips)
    except (TypeError, ValueError) as exc:
        raise RTSPPolicyUnavailable(
            "The RTSP operator policy is invalid; camera registration remains disabled."
        ) from exc

    if endpoint not in endpoints:
        raise RTSPValidationError("RTSP source is not in the operator endpoint allowlist.")
    if _is_ip(endpoint.hostname):
        address = _safe_address(endpoint.hostname)
        if networks and not _address_in_networks(address, networks):
            raise RTSPValidationError("RTSP source is outside the approved IP networks.")
    return {**config, "url": config["url"].strip()}
