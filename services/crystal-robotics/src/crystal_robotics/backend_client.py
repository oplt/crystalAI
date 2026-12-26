"""Small authenticated REST client for the existing robotics job API."""

from __future__ import annotations

import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen


class RoboticsApiError(RuntimeError):
    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class RoboticsBackendClient:
    """Bounded client for simulation job polling and evidence transitions."""

    def __init__(self, api_base_url: str, access_token: str, *, timeout_seconds: float = 5.0):
        parsed = urlsplit(api_base_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                "Robotics API base URL must be an HTTP(S) origin/path without credentials."
            )
        if not access_token.strip():
            raise ValueError("Robotics API access token is required.")
        if not 0 < timeout_seconds <= 15:
            raise ValueError("Robotics API request timeout must be in (0, 15] seconds.")
        self._base_url = f"{api_base_url.rstrip('/')}/crystal/robotics"
        self._access_token = access_token
        self._timeout_seconds = timeout_seconds

    def list_jobs(self, *, status: str = "queued") -> list[dict[str, Any]]:
        query = urlencode({"status": status, "limit": 100})
        payload = self._request("GET", f"/jobs?{query}")
        if not isinstance(payload, list) or any(not isinstance(item, dict) for item in payload):
            raise RoboticsApiError("Robotics API returned an invalid job list.")
        return payload

    def get_job(self, job_id: str) -> dict[str, Any]:
        return self._request("GET", f"/jobs/{quote(job_id, safe='')}")

    def get_job_result(self, job_id: str) -> dict[str, Any]:
        return self._request("GET", f"/jobs/{quote(job_id, safe='')}/result")

    def get_configuration(self, configuration_id: str) -> dict[str, Any]:
        return self._request("GET", f"/configurations/{quote(configuration_id, safe='')}")

    def create_job(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/jobs", payload=payload)

    def claim_job(self, job_id: str) -> dict[str, Any]:
        return self._request("POST", f"/jobs/{quote(job_id, safe='')}/claim", payload={})

    def transition(self, job_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/jobs/{quote(job_id, safe='')}/transition",
            payload=payload,
        )

    def cancel_job(self, job_id: str) -> dict[str, Any]:
        return self._request(
            "POST",
            f"/jobs/{quote(job_id, safe='')}/cancel",
            payload={},
        )

    def _request(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
    ) -> Any:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8") if payload else None
        request = Request(
            f"{self._base_url}{path}",
            data=body,
            headers={
                "Accept": "application/json",
                "Authorization": f"Bearer {self._access_token}",
                **({"Content-Type": "application/json"} if body is not None else {}),
            },
            method=method,
        )
        try:
            with urlopen(request, timeout=self._timeout_seconds) as response:
                return json.loads(response.read())
        except HTTPError as exc:
            raise RoboticsApiError(
                f"Robotics API rejected the request with HTTP {exc.code}.",
                status_code=exc.code,
            ) from exc
        except (URLError, TimeoutError, OSError) as exc:
            raise RoboticsApiError("Robotics API request failed.") from exc
        except json.JSONDecodeError as exc:
            raise RoboticsApiError("Robotics API returned invalid JSON.") from exc
