"""Authenticated HTTP client and active-recipe synchronization."""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Callable
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from crystal_runtime.contracts import (
    ActiveRecipe,
    HeartbeatRequest,
    RuntimeEvent,
    RuntimeEventResponse,
    RuntimeHealth,
    RuntimeRegistrationRequest,
    RuntimeRegistrationResponse,
)
from crystal_runtime.exceptions import CrystalRuntimeError


class APIError(CrystalRuntimeError):
    """A classified control-plane transport or response error."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


class APIAuthenticationError(APIError):
    """The runtime token is missing, invalid, or unauthorized."""


class APIContractError(APIError):
    """The control plane returned an invalid response contract."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def _normalize_base_url(base_url: str) -> str:
    value = base_url.strip().rstrip("/")
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError(
            "API base URL must be an HTTP(S) URL without credentials, query or fragment"
        )
    if value.endswith("/api/v1/crystal"):
        return value
    if value.endswith("/api/v1"):
        return f"{value}/crystal"
    if value.endswith("/api"):
        return f"{value}/v1/crystal"
    return f"{value}/api/v1/crystal"


def _json_value(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return value


class RuntimeAPIClient:
    """Small stdlib HTTP client for the Step 7 machine API contract."""

    def __init__(
        self,
        base_url: str,
        token: str | None = None,
        *,
        timeout_seconds: float = 10.0,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        if timeout_seconds <= 0:
            raise ValueError("API timeout must be greater than zero")
        self.base_url = _normalize_base_url(base_url)
        self.token = token
        self.camera_id: str | None = None
        self.station_id: str | None = None
        self.timeout_seconds = timeout_seconds
        self._opener = opener or build_opener(ProxyHandler({}), _NoRedirect()).open
        if not callable(self._opener) and callable(getattr(self._opener, "open", None)):
            self._opener = self._opener.open

    def _request(
        self,
        method: str,
        path: str,
        payload: Any = None,
        *,
        authenticated: bool = True,
    ) -> dict[str, Any]:
        if authenticated and not self.token:
            raise APIAuthenticationError("A runtime bearer token is required")
        body = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            body = json.dumps(
                _json_value(payload), separators=(",", ":"), ensure_ascii=False
            ).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if authenticated:
            headers["Authorization"] = f"Bearer {self.token}"
        request = Request(f"{self.base_url}{path}", data=body, headers=headers, method=method)
        try:
            response = self._opener(request, timeout=self.timeout_seconds)
            try:
                raw = response.read()
                status = getattr(response, "status", None)
                if status is None:
                    getcode = getattr(response, "getcode", None)
                    status = getcode() if callable(getcode) else 200
            finally:
                close = getattr(response, "close", None)
                if callable(close):
                    close()
        except HTTPError as exc:
            error_class = APIAuthenticationError if exc.code in {401, 403} else APIError
            raise error_class(
                f"Control-plane request failed with HTTP {exc.code}",
                status_code=exc.code,
                retryable=exc.code == 429 or exc.code >= 500,
            ) from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise APIError("Control-plane request failed", retryable=True) from exc

        if 300 <= status < 400:
            raise APIError("Control-plane redirects are not allowed", status_code=status)
        if status >= 400:
            error_class = APIAuthenticationError if status in {401, 403} else APIError
            raise error_class(
                f"Control-plane request failed with HTTP {status}",
                status_code=status,
                retryable=status == 429 or status >= 500,
            )
        if not raw:
            return {}
        try:
            decoded = json.loads(raw)
        except (TypeError, json.JSONDecodeError) as exc:
            raise APIContractError("Control plane returned invalid JSON") from exc
        if not isinstance(decoded, dict):
            raise APIContractError("Control-plane response must be a JSON object")
        return decoded

    def _request_bytes(self, path: str, *, max_bytes: int) -> bytes:
        if not self.token:
            raise APIAuthenticationError("A runtime bearer token is required")
        request = Request(
            f"{self.base_url}{path}",
            headers={
                "Accept": "application/octet-stream",
                "Authorization": f"Bearer {self.token}",
            },
            method="GET",
        )
        try:
            response = self._opener(request, timeout=self.timeout_seconds)
            try:
                raw = response.read(max_bytes + 1)
                status = getattr(response, "status", None)
                if status is None:
                    getcode = getattr(response, "getcode", None)
                    status = getcode() if callable(getcode) else 200
            finally:
                close = getattr(response, "close", None)
                if callable(close):
                    close()
        except HTTPError as exc:
            error_class = APIAuthenticationError if exc.code in {401, 403} else APIError
            raise error_class(
                f"Control-plane request failed with HTTP {exc.code}",
                status_code=exc.code,
                retryable=exc.code == 429 or exc.code >= 500,
            ) from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise APIError("Control-plane artifact request failed", retryable=True) from exc
        if 300 <= status < 400:
            raise APIError("Control-plane redirects are not allowed", status_code=status)
        if status >= 400:
            error_class = APIAuthenticationError if status in {401, 403} else APIError
            raise error_class(
                f"Control-plane request failed with HTTP {status}", status_code=status
            )
        if len(raw) > max_bytes:
            raise APIContractError("Control-plane artifact exceeds the size limit")
        return raw

    @staticmethod
    def _runtime_identifier(value: str, *, label: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,36}", value):
            raise ValueError(f"Invalid {label} identifier")
        return quote(value, safe="")

    def register(
        self,
        request: RuntimeRegistrationRequest | dict[str, Any] | None = None,
        authenticated: bool | None = None,
        **kwargs: Any,
    ) -> RuntimeRegistrationResponse:
        """Register and retain the one-time token for subsequent machine calls.

        An existing bearer token is used when supplied (for the control plane's
        user-authenticated registration endpoint); otherwise registration is sent
        without an Authorization header.
        """
        if request is None:
            request = RuntimeRegistrationRequest(**kwargs)
        elif isinstance(request, dict):
            request = RuntimeRegistrationRequest.model_validate(request | kwargs)
        elif kwargs:
            raise TypeError("registration keyword fields require a mapping or no request")
        if not isinstance(request, RuntimeRegistrationRequest):
            raise TypeError("request must be a RuntimeRegistrationRequest or mapping")
        payload = self._request(
            "POST",
            "/cameras/runtime/register",
            request,
            authenticated=bool(self.token) if authenticated is None else authenticated,
        )
        try:
            response = RuntimeRegistrationResponse.model_validate(payload)
        except (TypeError, ValueError) as exc:
            raise APIContractError("Invalid runtime registration response") from exc
        self.camera_id = response.camera_id
        self.station_id = request.station_id
        self.token = response.token
        return response

    def heartbeat(
        self,
        status: str | HeartbeatRequest,
        metrics: RuntimeHealth | dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Send a heartbeat using the registered bearer token."""
        request = (
            status
            if isinstance(status, HeartbeatRequest)
            else HeartbeatRequest(status=status, metrics=metrics)
        )
        return self._request("POST", "/cameras/runtime/heartbeat", request)

    def get_artifact_bytes(
        self, model_version_id: str, *, max_bytes: int = 100 * 1024 * 1024
    ) -> bytes:
        """Download one approved artifact with authenticated, bounded binary I/O."""

        identifier = self._runtime_identifier(model_version_id, label="model version")
        return self._request_bytes(f"/cameras/runtime/artifacts/{identifier}", max_bytes=max_bytes)

    def get_calibration(self, calibration_version_id: str) -> dict[str, Any]:
        """Fetch an approved calibration snapshot for continuous stage execution."""

        identifier = self._runtime_identifier(calibration_version_id, label="calibration version")
        payload = self._request("GET", f"/cameras/runtime/calibrations/{identifier}")
        if not isinstance(payload, dict):
            raise APIContractError("Invalid calibration response")
        return payload

    def get_recipe(self) -> ActiveRecipe:
        """Fetch and validate the active recipe for the registered camera."""
        payload = self._request("GET", "/cameras/runtime/recipe")
        try:
            return ActiveRecipe.model_validate(payload)
        except (TypeError, ValueError) as exc:
            raise APIContractError("Invalid active-recipe response") from exc

    def publish_event(self, event: RuntimeEvent | dict[str, Any]) -> RuntimeEventResponse:
        """Publish an event with its stable id for idempotent ingestion."""
        if isinstance(event, dict):
            event = RuntimeEvent.model_validate(event)
        if not isinstance(event, RuntimeEvent):
            raise TypeError("event must be a RuntimeEvent or mapping")
        payload = self._request("POST", "/cameras/runtime/events", event)
        try:
            return RuntimeEventResponse.model_validate(payload)
        except (TypeError, ValueError) as exc:
            raise APIContractError("Invalid runtime event response") from exc

    def get_json(self, path: str) -> dict[str, Any]:
        """Authenticated machine-API GET returning a JSON object."""
        return self._request("GET", path)

    def post_json(self, path: str, payload: Any) -> dict[str, Any]:
        """Authenticated machine-API POST returning a JSON object."""
        return self._request("POST", path, payload)

    # Method aliases keep the client pleasant at different integration boundaries.
    send_heartbeat = heartbeat
    fetch_recipe = get_recipe
    send_event = publish_event


class RecipeSynchronizer:
    """Poll the active recipe and notify only when its identity/checksum changes."""

    def __init__(
        self,
        client: Any,
        on_recipe: Callable[[ActiveRecipe], None] | None = None,
        interval_seconds: float = 30.0,
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError("recipe poll interval must be greater than zero")
        self.client = client
        self.on_recipe = on_recipe
        self.interval_seconds = interval_seconds
        self.current_recipe: ActiveRecipe | None = None
        self.last_error: Exception | None = None
        self._checksum: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def sync_once(self) -> ActiveRecipe:
        recipe = self.client.get_recipe()
        if not isinstance(recipe, ActiveRecipe):
            recipe = ActiveRecipe.model_validate(recipe)
        identity = recipe.checksum or f"{recipe.recipe_version_id}:{recipe.model_version_id}"
        if identity != self._checksum:
            if self.on_recipe is not None:
                self.on_recipe(recipe)
            self._checksum = identity
            self.current_recipe = recipe
        return recipe

    sync = sync_once

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.sync_once()
                self.last_error = None
            except Exception as exc:  # background boundary: retain the error for callers
                self.last_error = exc
            self._stop.wait(self.interval_seconds)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="crystal-recipe-sync", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        self._thread = None


ActiveRecipeSynchronizer = RecipeSynchronizer
CrystalAPIClient = RuntimeAPIClient
APIClient = RuntimeAPIClient
APIClientError = APIError
AuthenticationError = APIAuthenticationError

__all__ = [
    "APIClient",
    "APIClientError",
    "APIAuthenticationError",
    "APIContractError",
    "APIError",
    "ActiveRecipeSynchronizer",
    "AuthenticationError",
    "CrystalAPIClient",
    "RecipeSynchronizer",
    "RuntimeAPIClient",
]
