"""Trusted, network-confined RTSP acquisition through a validating proxy.

The default :mod:`crystal_runtime.acquisition.rtsp` source intentionally refuses
OpenCV network access. This module is the explicit trusted alternative: an
operator policy pins the remote address, a loopback proxy rejects redirects,
and a supervised FFmpeg process performs bounded decoding.
"""

from __future__ import annotations

import contextlib
import ipaddress
import math
import os
import queue
import secrets
import select
import socket
import struct
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import unquote, urlsplit, urlunsplit

import cv2
import numpy as np

from crystal_runtime.acquisition.rtsp import RTSPCameraSource, _safe_url
from crystal_runtime.exceptions import ImageAcquisitionError

_MAX_RTSP_HEADER_BYTES = 16 * 1024
_MAX_DECODER_STDERR_BYTES = 8192
_REDIRECT_STATUSES = {301, 302, 303, 307, 308}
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


@dataclass(frozen=True)
class _Endpoint:
    scheme: str
    hostname: str
    port: int
    path: str
    url: str

    @property
    def authority(self) -> str:
        host = self.hostname
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        return f"{host}:{self.port}"


@dataclass(frozen=True)
class ResolvedRTSEndpoint:
    """An allowlisted URL and the numeric address used for the connection."""

    url: str
    pinned_url: str
    hostname: str
    port: int
    addresses: tuple[str, ...]

    @property
    def pinned_host(self) -> str:
        return self.addresses[0]


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def _parse_endpoint(value: str) -> _Endpoint:
    if not isinstance(value, str) or not value or any(ord(char) < 32 for char in value):
        raise ImageAcquisitionError("Invalid confined RTSP endpoint")
    try:
        parsed = urlsplit(value)
        port = parsed.port or 554
    except ValueError as exc:
        raise ImageAcquisitionError("Invalid confined RTSP endpoint") from exc
    if (
        parsed.scheme != "rtsp"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.port == 0
        or "\\" in value
    ):
        raise ImageAcquisitionError("Confined RTSP requires a credential-free rtsp:// URL")
    hostname = parsed.hostname.lower().rstrip(".")
    if not hostname or "%" in hostname:
        raise ImageAcquisitionError("Invalid confined RTSP hostname")
    path = parsed.path or "/"
    return _Endpoint(parsed.scheme, hostname, port, path, _safe_url(value))


def _safe_address(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    try:
        address = ipaddress.ip_address(value)
    except ValueError as exc:
        raise ImageAcquisitionError(f"Invalid RTSP IP address: {value}") from exc
    if (
        address.is_unspecified
        or address.is_multicast
        or address.is_reserved
        or not any(
            address.version == network.version and address in network
            for network in _FACTORY_ADDRESS_NETWORKS
        )
    ):
        raise ImageAcquisitionError(f"RTSP address is not an approved private address: {value}")
    return address


def _network(value: str) -> ipaddress.IPv4Network | ipaddress.IPv6Network:
    try:
        network = ipaddress.ip_network(value, strict=False)
    except ValueError as exc:
        raise ValueError(f"Invalid RTSP allowed IP network: {value}") from exc
    if network.prefixlen == 0:
        raise ValueError("An unrestricted RTSP IP network is not allowed")
    _safe_address(str(network.network_address))
    if network.version == 4:
        _safe_address(str(network.broadcast_address))
    return network


def _address_in_networks(
    value: str, networks: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]
) -> bool:
    address = _safe_address(value)
    return any(address.version == network.version and address in network for network in networks)


def _dns_resolve(hostname: str, port: int, *, timeout_seconds: float = 5.0) -> list[str]:
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise ValueError("RTSP DNS timeout must be finite and positive")
    # An absolute name prevents resolver search-domain expansion. The OS resolver
    # is isolated so a hung lookup cannot bypass the acquisition deadline.
    absolute = hostname.rstrip(".") + "."
    outcome: queue.Queue[tuple[bool, Any]] = queue.Queue(maxsize=1)

    def resolve() -> None:
        try:
            result = socket.getaddrinfo(absolute, port, type=socket.SOCK_STREAM)
        except Exception as exc:
            outcome.put((False, exc))
        else:
            outcome.put((True, result))

    threading.Thread(target=resolve, name="crystal-rtsp-dns", daemon=True).start()
    try:
        succeeded, value = outcome.get(timeout=timeout_seconds)
    except queue.Empty as exc:
        raise ImageAcquisitionError("RTSP DNS resolution timed out") from exc
    if not succeeded:
        raise value
    return list(dict.fromkeys(result[4][0] for result in value))


def _resolver_addresses(results: Any) -> list[str]:
    addresses: list[str] = []
    for result in results:
        if isinstance(result, str):
            addresses.append(result)
        else:
            try:
                addresses.append(result[4][0])
            except (IndexError, TypeError) as exc:
                raise ImageAcquisitionError("Invalid DNS resolver result") from exc
    return list(dict.fromkeys(addresses))


def _url_with_host(endpoint: _Endpoint, address: str) -> str:
    host = address
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return urlunsplit((endpoint.scheme, f"{host}:{endpoint.port}", endpoint.path, "", ""))


@dataclass(frozen=True)
class ConfinedRTSPPolicy:
    """Operator-authored endpoint, DNS, and egress policy for one camera."""

    allowed_endpoints: tuple[str, ...]
    allowed_ips: tuple[str, ...]
    egress_policy: str
    connect_timeout_seconds: float = 5.0
    read_timeout_seconds: float = 5.0
    max_frame_bytes: int = 16 * 1024 * 1024
    decoder_path: str = "ffmpeg"

    def __post_init__(self) -> None:
        endpoints = tuple(self.allowed_endpoints)
        networks = tuple(self.allowed_ips)
        if not endpoints:
            raise ValueError("A confined RTSP endpoint allowlist is required")
        if not self.egress_policy or not self.egress_policy.strip():
            raise ValueError("An explicit RTSP egress policy is required")
        timeouts = (self.connect_timeout_seconds, self.read_timeout_seconds)
        if any(not math.isfinite(value) or value <= 0 or value > 60 for value in timeouts):
            raise ValueError("RTSP timeouts must be finite and between zero and 60 seconds")
        if not 0 < self.max_frame_bytes <= 64 * 1024 * 1024:
            raise ValueError("RTSP frame size must be between 1 byte and 64 MiB")
        if not self.decoder_path.strip():
            raise ValueError("RTSP decoder path must not be empty")
        parsed = [_parse_endpoint(value) for value in endpoints]
        for endpoint in parsed:
            if not _is_ip(endpoint.hostname) and not networks:
                raise ValueError("Hostname RTSP endpoints require approved IP networks")
        for network in networks:
            _network(network)
        object.__setattr__(self, "allowed_endpoints", tuple(endpoint.url for endpoint in parsed))
        object.__setattr__(self, "allowed_ips", networks)

    @property
    def _networks(
        self,
    ) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
        return tuple(_network(value) for value in self.allowed_ips)

    def resolve(
        self, url: str, *, resolver: Callable[[str, int], Any] | None = None
    ) -> ResolvedRTSEndpoint:
        endpoint = _parse_endpoint(url)
        allowed = next(
            (
                item
                for item in (_parse_endpoint(value) for value in self.allowed_endpoints)
                if (item.scheme, item.hostname, item.port, item.path)
                == (endpoint.scheme, endpoint.hostname, endpoint.port, endpoint.path)
            ),
            None,
        )
        if allowed is None:
            raise ImageAcquisitionError("RTSP endpoint is not in the confined allowlist")
        networks = self._networks
        if _is_ip(endpoint.hostname):
            _safe_address(endpoint.hostname)
            if networks and not _address_in_networks(endpoint.hostname, networks):
                raise ImageAcquisitionError("RTSP address is outside the approved IP networks")
            addresses = (endpoint.hostname,)
        else:
            if not networks:
                raise ImageAcquisitionError("RTSP hostname requires approved IP networks")
            try:
                if resolver is None:
                    raw_results = _dns_resolve(
                        endpoint.hostname,
                        endpoint.port,
                        timeout_seconds=self.connect_timeout_seconds,
                    )
                else:
                    raw_results = resolver(endpoint.hostname, endpoint.port)
                resolved = _resolver_addresses(raw_results)
            except ImageAcquisitionError:
                raise
            except Exception as exc:
                raise ImageAcquisitionError("RTSP DNS resolution failed") from exc
            if not resolved:
                raise ImageAcquisitionError("RTSP DNS resolution returned no addresses")
            for address in resolved:
                try:
                    _safe_address(address)
                except ImageAcquisitionError as exc:
                    raise ImageAcquisitionError(
                        f"RTSP DNS answer contains an unsafe address: {address}"
                    ) from exc
                if not _address_in_networks(address, networks):
                    raise ImageAcquisitionError(
                        f"RTSP DNS answer is outside the approved IP networks: {address}"
                    )
            addresses = tuple(resolved)
        pinned_host = addresses[0]
        return ResolvedRTSEndpoint(
            url=endpoint.url,
            pinned_url=_url_with_host(endpoint, pinned_host),
            hostname=endpoint.hostname,
            port=endpoint.port,
            addresses=addresses,
        )

    def validate_redirect(self, location: str, *, current_url: str) -> None:
        """Reject every redirect; never resolve or connect to its target."""
        del location, current_url
        raise ImageAcquisitionError("RTSP redirect rejected by confined capture policy")

    @classmethod
    def from_config(cls, config: Any) -> ConfinedRTSPPolicy | None:
        """Build a policy only when the operator supplied the complete setting."""
        if not config.rtsp_allowed_endpoints and not config.rtsp_egress_policy:
            return None
        return cls(
            allowed_endpoints=tuple(config.rtsp_allowed_endpoints),
            allowed_ips=tuple(config.rtsp_allowed_ips),
            egress_policy=config.rtsp_egress_policy or "",
            connect_timeout_seconds=config.rtsp_connect_timeout_seconds,
            read_timeout_seconds=config.rtsp_read_timeout_seconds,
            max_frame_bytes=config.rtsp_max_frame_bytes,
            decoder_path=config.rtsp_decoder_path,
        )


class _StreamGuard:
    """Incremental, fail-closed RTSP guard for one direction of a TCP stream."""

    def __init__(
        self,
        *,
        response: bool,
        authority: str,
        expected_token: str | None = None,
        original_url: str | None = None,
        local_authority: str | None = None,
        local_url: str | None = None,
        camera_hosts: tuple[str, ...] = (),
    ) -> None:
        self.response = response
        self.authority = authority.encode("ascii")
        self.expected_token = expected_token
        self.original_url = original_url
        self.local_authority = local_authority
        self.local_url = local_url
        self.camera_hosts = tuple(camera_hosts)
        self.buffer = bytearray()
        self.mode = "header"
        self.remaining = 0
        self.error: ImageAcquisitionError | None = None
        self._response_body = bytearray()
        self._pending_response_header: bytes | None = None

    def _fail(self, message: str) -> None:
        self.error = ImageAcquisitionError(message)
        raise self.error

    def process(self, data: bytes) -> bytes:
        if self.error is not None:
            raise self.error
        self.buffer.extend(data)
        output = bytearray()
        while self.buffer:
            if self.mode == "interleaved_body":
                count = min(self.remaining, len(self.buffer))
                output.extend(self.buffer[:count])
                del self.buffer[:count]
                self.remaining -= count
                if self.remaining == 0:
                    self.mode = "header"
                continue
            if self.mode == "body":
                count = min(self.remaining, len(self.buffer))
                chunk = bytes(self.buffer[:count])
                del self.buffer[:count]
                self.remaining -= count
                if self.response:
                    self._response_body.extend(chunk)
                    if self.remaining == 0:
                        body = self._rewrite_response_body(self._response_body)
                        header = self._pending_response_header
                        if header is None:
                            self._fail("RTSP response body has no confined header")
                        header = self._with_content_length(header, len(body))
                        output.extend(header)
                        output.extend(body)
                        self._response_body.clear()
                        self._pending_response_header = None
                        self.mode = "header"
                else:
                    output.extend(chunk)
                    if self.remaining == 0:
                        self.mode = "header"
                continue
            if self.mode == "interleaved":
                if len(self.buffer) < 4:
                    break
                header = bytes(self.buffer[:4])
                length = struct.unpack("!H", header[2:4])[0]
                output.extend(header)
                del self.buffer[:4]
                self.remaining = length
                self.mode = "interleaved_body" if length else "header"
                continue
            if self.buffer[0] == ord("$"):
                if len(self.buffer) < 4:
                    break
                self.mode = "interleaved"
                continue
            end = self.buffer.find(b"\r\n\r\n")
            if end < 0:
                if len(self.buffer) > _MAX_RTSP_HEADER_BYTES:
                    self._fail("RTSP header exceeds the bounded limit")
                break
            header = bytes(self.buffer[: end + 4])
            del self.buffer[: end + 4]
            if self.response:
                if not header.startswith(b"RTSP/"):
                    self._fail("Invalid RTSP response header")
                self._check_response(header)
                header = self._rewrite_response(header)
            else:
                if not header[:1].isalpha():
                    self._fail("Invalid RTSP request header")
                if self.authority:
                    header = self._rewrite_request(header)
            content_length = self._content_length(header)
            if self.response and content_length:
                # Hold the header until the body has been inspected and rewritten;
                # otherwise a changed SDP length would desynchronize FFmpeg.
                self._pending_response_header = header
                self._response_body = bytearray()
                self.remaining = content_length
                self.mode = "body"
                continue
            output.extend(header)
            if content_length:
                self.remaining = content_length
                self.mode = "body"
        return bytes(output)

    @staticmethod
    def _content_length(header: bytes) -> int:
        for line in header.split(b"\r\n")[1:]:
            if line.lower().startswith(b"content-length:"):
                try:
                    value = int(line.split(b":", 1)[1].strip())
                except ValueError as exc:
                    raise ImageAcquisitionError("Invalid RTSP Content-Length") from exc
                if value < 0 or value > _MAX_RTSP_HEADER_BYTES:
                    raise ImageAcquisitionError("RTSP body exceeds the bounded limit")
                return value
        return 0

    def _check_response(self, header: bytes) -> None:
        first_line = header.split(b"\r\n", 1)[0]
        parts = first_line.split()
        if len(parts) < 2 or not parts[0].startswith(b"RTSP/"):
            self._fail("Invalid RTSP response status line")
        try:
            status = int(parts[1])
        except ValueError:
            self._fail("Invalid RTSP response status line")
        if status in _REDIRECT_STATUSES:
            self._fail("RTSP redirect rejected by confined capture")
        for line in header.split(b"\r\n")[1:]:
            if line.lower().startswith(b"location:"):
                self._fail("RTSP redirect rejected by confined capture")

    def _validate_confined_path(self, path: str) -> None:
        decoded = unquote(path)
        if "\\" in decoded or any(segment in {".", ".."} for segment in decoded.split("/")):
            self._fail("RTSP endpoint path is not confined")

    def _rewrite_camera_url(self, value: str) -> str:
        """Map a same-camera absolute URL back through the confined proxy."""
        if self.original_url is None or self.local_url is None:
            self._fail("RTSP response requires original and confined endpoints")
        try:
            candidate = urlsplit(value)
            original = urlsplit(self.original_url)
            local = urlsplit(self.local_url)
            if candidate.scheme == "rtsp" and candidate.netloc == ":0":
                # OpenNVR can advertise an unbound server address in Content-Base
                # and RTP-Info. Bind that placeholder to the pinned camera only;
                # all path, credential, query and fragment checks still apply.
                candidate = candidate._replace(netloc=original.netloc)
            candidate_port = candidate.port or 554
            original_port = original.port or 554
        except ValueError as exc:
            self._fail(f"Invalid RTSP response endpoint: {exc}")
        hosts = {
            host.lower().rstrip(".")
            for host in (original.hostname, *self.camera_hosts)
            if host is not None
        }
        candidate_host = (candidate.hostname or "").lower().rstrip(".")
        if (
            candidate.scheme != "rtsp"
            or candidate.username is not None
            or candidate.password is not None
            or candidate.query
            or candidate.fragment
            or "\\" in value
            or candidate_port != original_port
            or candidate_host not in hosts
        ):
            self._fail("RTSP response endpoint is not confined to the camera")
        original_path = original.path or "/"
        candidate_path = candidate.path or "/"
        self._validate_confined_path(candidate_path)
        if candidate_path == original_path:
            suffix = ""
        else:
            base = original_path.rstrip("/") or "/"
            if base == "/":
                if not candidate_path.startswith("/"):
                    self._fail("RTSP response endpoint path is not confined")
                suffix = candidate_path
            elif candidate_path.startswith(base + "/"):
                suffix = candidate_path[len(base) :]
            else:
                self._fail("RTSP response endpoint path is not confined")
        local_base = local.path or "/"
        new_path = local_base.rstrip("/") + suffix if suffix else local_base
        return urlunsplit(("rtsp", local.netloc, new_path, "", ""))

    def _reject_network_path(self, value: bytes) -> None:
        if value.strip().startswith(b"//"):
            self._fail("RTSP response endpoint is not confined")

    def _rewrite_rtp_info(self, value: bytes) -> bytes:
        try:
            text = value.decode("ascii")
        except UnicodeDecodeError as exc:
            self._fail(f"Invalid RTSP RTP-Info header: {exc}")
        rewritten = []
        for item in text.split(","):
            key, separator, remainder = item.partition("=")
            if not separator or key.strip().lower() != "url":
                if b"://" in item.encode("ascii", errors="ignore"):
                    self._fail("RTSP RTP-Info contains an absolute endpoint")
                rewritten.append(item)
                continue
            url, semicolon, parameters = remainder.partition(";")
            if "://" in parameters:
                self._fail("RTSP RTP-Info contains an absolute endpoint")
            url = url.strip()
            self._reject_network_path(url.encode("ascii"))
            self._validate_confined_path(url)
            if "://" in url:
                url = self._rewrite_camera_url(url)
            rewritten.append(f"{key}={url}{semicolon}{parameters}")
        return ",".join(rewritten).encode("ascii")

    def _rewrite_response(self, header: bytes) -> bytes:
        lines = header.split(b"\r\n")
        for index, line in enumerate(lines[1:], start=1):
            lower = line.lower()
            if b":" not in line:
                continue
            name, value = line.split(b":", 1)
            try:
                if lower.startswith(b"rtp-info:"):
                    # RTP-Info is endpoint-bearing even when it uses a relative
                    # or network-path reference instead of an absolute URL.
                    lines[index] = name + b": " + self._rewrite_rtp_info(value.strip())
                    continue
                if lower.startswith((b"content-base:", b"content-location:")):
                    raw_value = value.strip()
                    self._reject_network_path(raw_value)
                    self._validate_confined_path(raw_value.decode("ascii"))
                if b"://" not in lower:
                    continue
                if lower.startswith((b"content-base:", b"content-location:")):
                    rewritten = self._rewrite_camera_url(value.strip().decode("ascii"))
                    lines[index] = name + b": " + rewritten.encode("ascii")
                else:
                    self._fail("RTSP response header contains an absolute endpoint")
            except UnicodeDecodeError:
                self._fail("RTSP response endpoint is not ASCII")
        return b"\r\n".join(lines)

    def _rewrite_response_body(self, body: bytearray) -> bytes:
        """Rewrite same-camera SDP controls and reject every other endpoint."""
        output = []
        for line in bytes(body).split(b"\r\n"):
            if line.lower().startswith(b"a=control:"):
                prefix = line[: len(b"a=control:")]
                value = line[len(prefix) :]
                try:
                    self._reject_network_path(value)
                    self._validate_confined_path(value.decode("ascii"))
                    if b"://" in value:
                        value = self._rewrite_camera_url(value.decode("ascii")).encode("ascii")
                except UnicodeDecodeError:
                    self._fail("RTSP SDP endpoint is not ASCII")
                output.append(prefix + value)
            elif b"://" in line:
                self._fail("RTSP response body contains an absolute endpoint")
            else:
                output.append(line)
        return b"\r\n".join(output)

    def _with_content_length(self, header: bytes, length: int) -> bytes:
        lines = header.split(b"\r\n")
        for index, line in enumerate(lines[1:], start=1):
            if line.lower().startswith(b"content-length:"):
                lines[index] = b"Content-Length: " + str(length).encode("ascii")
                return b"\r\n".join(lines)
        self._fail("RTSP response body has no Content-Length")
        return header

    def _rewrite_request(self, header: bytes) -> bytes:
        lines = header.split(b"\r\n")
        if self.expected_token is not None:
            parts = lines[0].split(b" ", 2)
            if len(parts) != 3:
                self._fail("Invalid RTSP request line")
            target = parts[1]
            if target != b"*":
                token_root = f"/{self.expected_token}"
                try:
                    target_text = target.decode("ascii")
                    if target_text.startswith(("rtsp://", "rtsps://")):
                        parsed = urlsplit(target_text)
                        local_port = int((self.local_authority or "").rsplit(":", 1)[1])
                        if (
                            parsed.scheme != "rtsp"
                            or parsed.hostname != "127.0.0.1"
                            or parsed.port != local_port
                            or parsed.username is not None
                            or parsed.password is not None
                            or parsed.query
                            or parsed.fragment
                            or not (
                                parsed.path == token_root
                                or parsed.path.startswith(token_root + "/")
                            )
                        ):
                            self._fail("RTSP request target is not confined")
                        self._validate_confined_path(parsed.path)
                        suffix = parsed.path[len(token_root) :]
                    elif target_text.startswith("/"):
                        if "?" in target_text or "#" in target_text:
                            self._fail("RTSP request target is not confined")
                        if not (
                            target_text == token_root or target_text.startswith(token_root + "/")
                        ):
                            self._fail("RTSP request target is not confined")
                        self._validate_confined_path(target_text)
                        suffix = target_text[len(token_root) :]
                    elif "://" in target_text:
                        self._fail("RTSP request target is not confined")
                    else:
                        if "?" in target_text or "#" in target_text:
                            self._fail("RTSP request target is not confined")
                        self._validate_confined_path(target_text)
                        suffix = None
                except (UnicodeDecodeError, ValueError):
                    self._fail("Invalid RTSP request target")
                if suffix is not None:
                    if self.original_url is None:
                        self._fail("RTSP request target has no original endpoint")
                    original = urlsplit(self.original_url)
                    request_path = suffix or original.path
                    self._validate_confined_path(request_path)
                    original_path = original.path or "/"
                    base = original_path.rstrip("/") or "/"
                    if base != "/" and not (
                        request_path == original_path or request_path.startswith(base + "/")
                    ):
                        self._fail("RTSP request target is not confined")
                    rewritten = urlunsplit(
                        (
                            original.scheme,
                            original.netloc,
                            request_path,
                            "",
                            "",
                        )
                    )
                    parts[1] = rewritten.encode("ascii")
                lines[0] = b" ".join(parts)
        for index, line in enumerate(lines):
            if line.lower().startswith(b"host:"):
                lines[index] = b"Host: " + self.authority
        return b"\r\n".join(lines)


class ValidatingRTSPProxy:
    """One-connection loopback proxy with pinned remote egress and redirect guards."""

    def __init__(self, resolved: ResolvedRTSEndpoint, policy: ConfinedRTSPPolicy) -> None:
        self.resolved = resolved
        self.policy = policy
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._threads: list[threading.Thread] = []
        self._sockets: set[socket.socket] = set()
        self.error: ImageAcquisitionError | None = None
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(1)
        self._listener.settimeout(0.2)
        self._sockets.add(self._listener)
        port = self._listener.getsockname()[1]
        path = urlsplit(resolved.url).path or "/"
        self._token = secrets.token_urlsafe(16)
        self._local_authority = f"127.0.0.1:{port}"
        self.local_url = f"rtsp://{self._local_authority}/{self._token}{path}"

    def start(self) -> None:
        thread = threading.Thread(target=self._serve, name="crystal-rtsp-proxy", daemon=True)
        self._threads.append(thread)
        thread.start()

    def _set_error(self, error: Exception) -> None:
        if isinstance(error, ImageAcquisitionError):
            confined = error
        else:
            confined = ImageAcquisitionError(f"Confined RTSP proxy failed: {error}")
        with self._lock:
            if self.error is None:
                self.error = confined
        self._stop.set()

    def _serve(self) -> None:
        try:
            local = None
            while not self._stop.is_set() and local is None:
                try:
                    local, _address = self._listener.accept()
                except TimeoutError:
                    continue
            if local is None:
                return
            local.settimeout(0.2)
            self._sockets.add(local)
            address = ipaddress.ip_address(self.resolved.pinned_host)
            family = socket.AF_INET6 if address.version == 6 else socket.AF_INET
            remote = socket.socket(family, socket.SOCK_STREAM)
            self._sockets.add(remote)
            remote.settimeout(self.policy.connect_timeout_seconds)
            remote.connect((self.resolved.pinned_host, self.resolved.port))
            remote.settimeout(0.2)
            authority = self.resolved.hostname
            if ":" in authority and not authority.startswith("["):
                authority = f"[{authority}]"
            authority = f"{authority}:{self.resolved.port}"
            request_guard = _StreamGuard(
                response=False,
                authority=authority,
                expected_token=self._token,
                original_url=self.resolved.url,
                local_authority=self._local_authority,
            )
            response_guard = _StreamGuard(
                response=True,
                authority=authority,
                original_url=self.resolved.url,
                local_url=self.local_url,
                camera_hosts=(self.resolved.hostname, *self.resolved.addresses),
            )
            request_thread = threading.Thread(
                target=self._pump,
                args=(local, remote, request_guard),
                name="crystal-rtsp-requests",
                daemon=True,
            )
            response_thread = threading.Thread(
                target=self._pump,
                args=(remote, local, response_guard),
                name="crystal-rtsp-responses",
                daemon=True,
            )
            self._threads.extend((request_thread, response_thread))
            request_thread.start()
            response_thread.start()
            while not self._stop.is_set() and (
                request_thread.is_alive() or response_thread.is_alive()
            ):
                self._stop.wait(0.05)
        except Exception as exc:
            self._set_error(exc)
        finally:
            self.close()

    def _pump(self, source: socket.socket, destination: socket.socket, guard: _StreamGuard) -> None:
        try:
            while not self._stop.is_set():
                try:
                    data = source.recv(65536)
                except TimeoutError:
                    continue
                if not data:
                    break
                output = guard.process(data)
                if output:
                    destination.sendall(output)
        except Exception as exc:
            self._set_error(exc)
        finally:
            self._stop.set()

    @staticmethod
    def _close_socket(value: socket.socket) -> None:
        with contextlib.suppress(OSError):
            value.close()

    def close(self) -> None:
        self._stop.set()
        with self._lock:
            sockets = list(self._sockets)
            self._sockets.clear()
        for value in sockets:
            self._close_socket(value)
        current = threading.current_thread()
        for thread in list(self._threads):
            if thread is not current and thread.is_alive():
                thread.join(timeout=0.5)


def _ffmpeg_decoder_command(policy: ConfinedRTSPPolicy, local_url: str) -> list[str]:
    return [
        policy.decoder_path,
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-fflags",
        "nobuffer",
        "-flags",
        "low_delay",
        "-max_delay",
        "0",
        "-rtsp_transport",
        "tcp",
        "-timeout",
        str(max(1, int(policy.connect_timeout_seconds * 1_000_000))),
        "-i",
        local_url,
        "-map",
        "0:v:0",
        "-an",
        "-sn",
        "-dn",
        "-f",
        "image2pipe",
        "-vcodec",
        "mjpeg",
        "-q:v",
        "2",
        "pipe:1",
    ]


class FFmpegCapture:
    """A bounded MJPEG-frame capture backed by one supervised FFmpeg process."""

    def __init__(self, resolved: ResolvedRTSEndpoint, policy: ConfinedRTSPPolicy) -> None:
        self.policy = policy
        self._proxy = ValidatingRTSPProxy(resolved, policy)
        self._proxy.start()
        self._process: subprocess.Popen[bytes] | None = None
        self._buffer = bytearray()
        self._error: ImageAcquisitionError | None = None
        self._closed = False
        self._read_lock = threading.RLock()
        self._stderr = bytearray()
        self._stderr_lock = threading.Lock()
        command = _ffmpeg_decoder_command(policy, self._proxy.local_url)
        try:
            self._process = subprocess.Popen(  # noqa: S603
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
            )
        except Exception as exc:
            self._proxy.close()
            raise ImageAcquisitionError("Could not start the confined RTSP decoder") from exc
        self._stderr_thread = threading.Thread(
            target=self._drain_stderr, name="crystal-rtsp-stderr", daemon=True
        )
        self._stderr_thread.start()

    @property
    def error(self) -> ImageAcquisitionError | None:
        return self._proxy.error or self._error

    def _drain_stderr(self) -> None:
        process = self._process
        if process is None or process.stderr is None:
            return
        while True:
            try:
                chunk = process.stderr.read(4096)
            except (OSError, ValueError):
                return
            if not chunk:
                return
            with self._stderr_lock:
                self._stderr.extend(chunk)
                if len(self._stderr) > _MAX_DECODER_STDERR_BYTES:
                    del self._stderr[:-_MAX_DECODER_STDERR_BYTES]

    def _stderr_text(self) -> str:
        with self._stderr_lock:
            return bytes(self._stderr).decode("utf-8", errors="replace").strip()

    def isOpened(self) -> bool:
        process = self._process
        return (
            not self._closed
            and process is not None
            and process.poll() is None
            and self.error is None
        )

    def _pop_frame(self) -> np.ndarray | None:
        while True:
            start = self._buffer.find(b"\xff\xd8")
            if start < 0:
                if len(self._buffer) > self.policy.max_frame_bytes:
                    self._error = ImageAcquisitionError("RTSP decoder frame exceeds the size limit")
                return None
            if start:
                del self._buffer[:start]
            end = self._buffer.find(b"\xff\xd9", 2)
            if end < 0:
                if len(self._buffer) > self.policy.max_frame_bytes:
                    self._error = ImageAcquisitionError("RTSP decoder frame exceeds the size limit")
                return None
            end += 2
            if end > self.policy.max_frame_bytes:
                self._error = ImageAcquisitionError("RTSP decoder frame exceeds the size limit")
                return None
            payload = bytes(self._buffer[:end])
            del self._buffer[:end]
            image = cv2.imdecode(np.frombuffer(payload, dtype=np.uint8), cv2.IMREAD_COLOR)
            if image is None:
                self._error = ImageAcquisitionError("RTSP decoder returned an invalid image")
                return None
            return image

    def read(self) -> tuple[bool, np.ndarray | None]:
        with self._read_lock:
            if self._closed:
                return False, None
            try:
                result = self._read()
            except Exception:
                self.release()
                raise
            if not result[0]:
                # A failed decoder is not reusable. Release it before the
                # acquisition layer reports the error or attempts reconnect.
                self.release()
            return result

    def _read(self) -> tuple[bool, np.ndarray | None]:
        with self._read_lock:
            if self._closed or self.error is not None:
                return False, None
            process = self._process
            if process is None or process.stdout is None:
                return False, None
            deadline = time.monotonic() + self.policy.read_timeout_seconds
            while not self._closed:
                image = self._pop_frame()
                if image is not None:
                    return True, image
                if self.error is not None:
                    return False, None
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._error = ImageAcquisitionError("RTSP decoder read timed out")
                    return False, None
                try:
                    readable, _writable, _exceptional = select.select(
                        [process.stdout], [], [], min(remaining, 0.2)
                    )
                except (OSError, ValueError):
                    return False, None
                if not readable:
                    if process.poll() is not None:
                        if self._proxy.error is not None:
                            return False, None
                        detail = self._stderr_text()
                        self._error = ImageAcquisitionError(
                            f"Confined RTSP decoder stopped{': ' + detail if detail else ''}"
                        )
                        return False, None
                    continue
                try:
                    chunk = os.read(process.stdout.fileno(), 65536)
                except (OSError, ValueError):
                    return False, None
                if not chunk:
                    if self._proxy.error is not None:
                        return False, None
                    detail = self._stderr_text()
                    self._error = ImageAcquisitionError(
                        f"Confined RTSP decoder ended{': ' + detail if detail else ''}"
                    )
                    return False, None
                self._buffer.extend(chunk)
                if len(self._buffer) > self.policy.max_frame_bytes * 2:
                    self._error = ImageAcquisitionError("RTSP decoder buffer exceeds its bound")
                    return False, None
            return False, None

    def release(self) -> None:
        with self._read_lock:
            if self._closed:
                return
            self._closed = True
            self._proxy.close()
            process = self._process
            if process is not None:
                if process.poll() is None:
                    with contextlib.suppress(OSError):
                        process.terminate()
                    try:
                        process.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        with contextlib.suppress(OSError):
                            process.kill()
                        with contextlib.suppress(subprocess.TimeoutExpired):
                            process.wait(timeout=1.0)
                for stream in (process.stdout, process.stderr):
                    if stream is not None:
                        with contextlib.suppress(OSError, ValueError):
                            stream.close()
            if hasattr(self, "_stderr_thread"):
                self._stderr_thread.join(timeout=0.5)


class ConfinedRTSPCameraSource(RTSPCameraSource):
    """RTSP source using only an explicitly supplied confined policy."""

    def __init__(
        self,
        url: str,
        *,
        policy: ConfinedRTSPPolicy | None = None,
        camera_id: str | None = None,
        resolver: Callable[[str, int], Any] | None = None,
        decoder_factory: Callable[[ResolvedRTSEndpoint], Any] | None = None,
        **kwargs: Any,
    ) -> None:
        if "capture_factory" in kwargs:
            raise ImageAcquisitionError(
                "Confined RTSP does not accept an OpenCV capture factory; use decoder_factory"
            )
        self.policy = policy
        self.camera_id = camera_id
        self._resolver = resolver
        self._decoder_factory = decoder_factory
        self._resolved: ResolvedRTSEndpoint | None = None
        super().__init__(url, **kwargs)

    def _validate_source(self) -> None:
        if self.policy is None:
            raise ImageAcquisitionError(
                "RTSP acquisition requires a network-confined connector and explicit allowlist"
            )
        if self._resolved is None:
            # Reconnects reuse the validated numeric address; a second DNS answer
            # must never silently move a camera to a different factory endpoint.
            self._resolved = self.policy.resolve(self.url, resolver=self._resolver)

    def _create_capture(self) -> Any:
        if self._resolved is None:
            self._validate_source()
        assert self._resolved is not None
        if self._decoder_factory is not None:
            return self._decoder_factory(self._resolved)
        return FFmpegCapture(self._resolved, self.policy)

    def _read_error(self, message: str) -> ImageAcquisitionError:
        error = getattr(self._capture, "error", None)
        if isinstance(error, ImageAcquisitionError):
            return error
        return super()._read_error(message)

    def acquire(self):
        started = datetime.now(UTC)
        frame = super().acquire()
        ended = datetime.now(UTC)
        return frame.model_copy(
            update={
                "camera_id": self.camera_id,
                "acquisition_started_at": started,
                "acquisition_ended_at": ended,
            }
        )


ConfinedRTSPSource = ConfinedRTSPCameraSource
ConfinedRTSPAcquisition = ConfinedRTSPCameraSource

__all__ = [
    "ConfinedRTSPAcquisition",
    "ConfinedRTSPCameraSource",
    "ConfinedRTSPPolicy",
    "ConfinedRTSPSource",
    "FFmpegCapture",
    "ResolvedRTSEndpoint",
    "ValidatingRTSPProxy",
]
