from typing import Any

import httpx

from app.config import get_settings
from app.observability import current_trace_id

ToolResult = dict[str, Any]


def error_result(code: str, message: str) -> ToolResult:
    return {"error": {"code": code, "message": message}}


def not_found(what: str = "Order") -> ToolResult:
    return error_result("not_found", f"{what} not found")


class ServiceClient:
    """HTTP client for the backend services. Failures come back as error results."""

    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    @classmethod
    def from_settings(cls) -> "ServiceClient":
        return cls(httpx.AsyncClient(base_url=get_settings().services_base_url, timeout=10.0))

    async def aclose(self) -> None:
        await self._http.aclose()

    async def request(
        self,
        method: str,
        path: str,
        *,
        customer_id: str,
        op_id: str | None = None,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        not_found_label: str = "Order",
    ) -> ToolResult:
        headers = {"X-Customer-Id": customer_id}
        if op_id is not None:
            headers["Idempotency-Key"] = op_id
        if trace_id := current_trace_id():
            headers["X-Trace-Id"] = trace_id

        try:
            response = await self._http.request(
                method, path, headers=headers, params=params, json=json
            )
        except httpx.RequestError:
            return self._unavailable(method)

        if response.is_success:
            return response.json()
        if response.status_code == 404:
            return not_found(not_found_label)
        if response.status_code == 409:
            return error_result("conflict", "This operation key was already used differently.")
        if response.status_code == 422:
            detail = response.json().get("detail")
            message = detail if isinstance(detail, str) else "The request was not valid."
            return error_result("invalid_request", message)
        if response.status_code == 429:
            return error_result("rate_limited", "Too many attempts. Try again later.")
        if response.status_code == 401:
            return error_result("unauthorized", "The customer session was not accepted.")
        return self._unavailable(method)

    @staticmethod
    def _unavailable(method: str) -> ToolResult:
        if method == "GET":
            return error_result("service_unavailable", "The service is unavailable.")
        return error_result(
            "service_unavailable",
            "The service did not confirm this request, so its outcome is unknown. "
            "Do not tell the customer it succeeded or failed.",
        )
