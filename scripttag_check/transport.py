"""HTTP transport, domain validation, retry/backoff, and GraphQL client."""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple

DEFAULT_API_VERSION = "2026-10"
BACKOFF_SECONDS: Tuple[float, ...] = (1.0, 2.0, 4.0)
SHOP_DOMAIN_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9-]*\.myshopify\.com$")

Transport = Callable[
    [str, str, Optional[bytes], Dict[str, str], float],
    Tuple[int, bytes],
]


class ScriptTagKitError(Exception):
    """Base exception for scripttag_check."""


class InvalidShopDomainError(ScriptTagKitError, ValueError):
    """Raised when a shop domain fails myshopify.com validation."""


class ShopRequestError(ScriptTagKitError):
    """Raised when a Shopify Admin GraphQL request fails with a classified status."""

    def __init__(
        self,
        shop_status: str,
        message: str,
        http_status: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.shop_status = shop_status
        self.message = message
        self.http_status = http_status


def validate_shop_domain(shop: str) -> str:
    """Validate that *shop* is a safe ``*.myshopify.com`` domain."""
    if not isinstance(shop, str) or not SHOP_DOMAIN_RE.match(shop):
        raise InvalidShopDomainError(
            f"Invalid shop domain {shop!r}; expected <store>.myshopify.com"
        )
    return shop


def mask_token(token: str) -> str:
    """Mask an access token showing only first 4 and last 4 characters."""
    if not token:
        return ""
    if len(token) <= 8:
        return "***"
    return f"{token[:4]}...{token[-4:]}"


def urllib_transport(
    method: str,
    url: str,
    body_bytes: Optional[bytes],
    headers: Dict[str, str],
    timeout: float,
) -> Tuple[int, bytes]:
    """Default stdlib urllib transport returning ``(status, body_bytes)``."""
    req = urllib.request.Request(
        url=url,
        data=body_bytes,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", None) or resp.getcode()
            return int(status), resp.read()
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read()
        except Exception:
            body = b""
        return int(exc.code), body or b""


def _extract_graphql_errors(payload: Any) -> List[Dict[str, Any]]:
    if not isinstance(payload, dict):
        return []
    raw_errors = payload.get("errors")
    if isinstance(raw_errors, list):
        return [e for e in raw_errors if isinstance(e, dict)]
    if isinstance(raw_errors, str):
        return [{"message": raw_errors}]
    return []


def _is_throttled(errors: List[Dict[str, Any]], body_text: str) -> bool:
    for err in errors:
        ext = err.get("extensions")
        if isinstance(ext, dict) and str(ext.get("code", "")).upper() == "THROTTLED":
            return True
        if "THROTTLED" in str(err.get("message", "")).upper():
            return True
    return "THROTTLED" in body_text.upper()


def _has_missing_scope_signal(
    body_text: str,
    errors: Optional[List[Dict[str, Any]]] = None,
) -> bool:
    if "access scope" in body_text.lower() or "ACCESS_DENIED" in body_text:
        return True
    for err in errors or []:
        ext = err.get("extensions")
        if isinstance(ext, dict) and str(ext.get("code", "")).upper() == "ACCESS_DENIED":
            return True
        msg = str(err.get("message", ""))
        if "access scope" in msg.lower() or "ACCESS_DENIED" in msg:
            return True
    return False


def classify_error_status(
    http_status: int,
    body_text: str,
    errors: Optional[List[Dict[str, Any]]] = None,
) -> Optional[str]:
    """Classify an HTTP/GraphQL error into a per-shop status string."""
    if http_status in (401, 403):
        if _has_missing_scope_signal(body_text, errors):
            return "missing_scope"
        return "auth_failed"
    if http_status in (402, 404, 423):
        return "frozen_or_closed"
    if http_status == 200 and errors:
        if _has_missing_scope_signal(body_text, errors):
            return "missing_scope"
        return "error"
    if http_status < 200 or http_status >= 300:
        return "error"
    return None


def _summarize_errors(body_text: str, errors: List[Dict[str, Any]]) -> str:
    if errors:
        messages = [str(e.get("message") or e) for e in errors]
        return "; ".join(messages)[:300]
    cleaned = body_text.strip().replace("\n", " ")
    return cleaned[:300] if cleaned else "unknown error"


def _scrub_token(text: str, token: str) -> str:
    if token and token in text:
        return text.replace(token, mask_token(token))
    return text


class ShopifyGraphQLClient:
    """Minimal Shopify Admin GraphQL client with retries and error classification."""

    def __init__(
        self,
        api_version: str = DEFAULT_API_VERSION,
        timeout: float = 30.0,
        transport: Optional[Transport] = None,
        sleep: Optional[Callable[[float], None]] = None,
        rate: float = 0.0,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        self.api_version = api_version or DEFAULT_API_VERSION
        self.timeout = float(timeout)
        self.transport: Transport = transport or urllib_transport
        self.sleep: Callable[[float], None] = sleep or time.sleep
        self.rate = float(rate)
        self.clock: Callable[[], float] = clock or time.monotonic
        self._last_request_at: Optional[float] = None

    def _pace(self) -> None:
        if self.rate <= 0:
            return
        min_interval = 1.0 / self.rate
        now = self.clock()
        if self._last_request_at is not None:
            elapsed = now - self._last_request_at
            if elapsed < min_interval:
                self.sleep(min_interval - elapsed)
        self._last_request_at = self.clock()

    def execute(
        self,
        shop: str,
        access_token: str,
        query: str,
        variables: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Execute a GraphQL query/mutation against *shop* and return ``data``."""
        validate_shop_domain(shop)
        url = f"https://{shop}/admin/api/{self.api_version}/graphql.json"
        headers = {
            "X-Shopify-Access-Token": access_token,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        payload_bytes = json.dumps(
            {"query": query, "variables": variables or {}}
        ).encode("utf-8")

        max_attempts = len(BACKOFF_SECONDS) + 1
        for attempt in range(max_attempts):
            self._pace()
            try:
                status, raw_body = self.transport(
                    "POST",
                    url,
                    payload_bytes,
                    headers,
                    self.timeout,
                )
            except Exception as exc:
                raise ShopRequestError(
                    "error",
                    _scrub_token(f"transport error: {exc}", access_token),
                    http_status=None,
                ) from exc

            body_text = raw_body.decode("utf-8", errors="replace") if raw_body else ""

            if status == 429 or 500 <= status < 600:
                if attempt < len(BACKOFF_SECONDS):
                    self.sleep(BACKOFF_SECONDS[attempt])
                    continue
                raise ShopRequestError(
                    "error",
                    f"HTTP {status} after {len(BACKOFF_SECONDS)} retries",
                    http_status=status,
                )

            if status in (401, 403):
                parsed_err: List[Dict[str, Any]] = []
                try:
                    parsed_err = _extract_graphql_errors(json.loads(body_text))
                except ValueError:
                    pass
                shop_status = classify_error_status(status, body_text, parsed_err) or "auth_failed"
                raise ShopRequestError(
                    shop_status,
                    f"HTTP {status}: {_summarize_errors(body_text, parsed_err)}",
                    http_status=status,
                )

            if status in (402, 404, 423):
                raise ShopRequestError(
                    "frozen_or_closed",
                    f"HTTP {status}: store frozen or closed",
                    http_status=status,
                )

            if status < 200 or status >= 300:
                raise ShopRequestError(
                    "error",
                    f"HTTP {status}: {_summarize_errors(body_text, [])}",
                    http_status=status,
                )

            try:
                parsed = json.loads(body_text) if body_text else {}
            except ValueError as exc:
                raise ShopRequestError(
                    "error",
                    "invalid JSON in GraphQL response",
                    http_status=status,
                ) from exc

            if not isinstance(parsed, dict):
                raise ShopRequestError(
                    "error",
                    "unexpected non-object GraphQL JSON response",
                    http_status=status,
                )

            errors = _extract_graphql_errors(parsed)
            if errors or (
                isinstance(parsed.get("errors"), str) and parsed.get("errors")
            ):
                if _is_throttled(errors, body_text):
                    if attempt < len(BACKOFF_SECONDS):
                        self.sleep(BACKOFF_SECONDS[attempt])
                        continue
                    raise ShopRequestError(
                        "error",
                        f"GraphQL THROTTLED after {len(BACKOFF_SECONDS)} retries",
                        http_status=status,
                    )
                shop_status = classify_error_status(200, body_text, errors) or "error"
                raise ShopRequestError(
                    shop_status,
                    _summarize_errors(body_text, errors),
                    http_status=status,
                )

            data = parsed.get("data")
            return data if isinstance(data, dict) else {}

        raise ShopRequestError("error", "request failed after retries")
