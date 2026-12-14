"""Base adapter: every feed pull persists the RAW response, with a UTC
timestamp, under data/<feed>/ before any parsing happens. Parsed values
always reference the raw file they came from (provenance rule).

Reliability (v2): every feed request goes through one retry policy —
bounded retries with exponential backoff on transient failures
(timeouts, connection errors, HTTP 429 and 5xx) and an explicit
per-request timeout. Non-retryable HTTP errors (other 4xx) and
unparseable bodies fail immediately and loudly with the typed
FeedError subclasses below — an adapter never returns guessed data.

Policy knobs (environment, read at call time):
  DELHI_LOOP_HTTP_TIMEOUT_S    per-request timeout, seconds (default 30)
  DELHI_LOOP_HTTP_MAX_RETRIES  retries after the first attempt (default 3)
  DELHI_LOOP_HTTP_BACKOFF_S    base backoff, seconds (default 0.5;
                               doubled per attempt, capped at 30 s)
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import httpx


def make_client(timeout_s: float) -> httpx.Client:
    """Build an httpx client that honours an ambient egress proxy.

    The proxy URL (if any) is read from the environment at call time and
    passed explicitly: some sandboxes export a NO_PROXY list whose bracketed
    IPv6 entries crash httpx's env-derived proxy parsing, while an explicit
    proxy works. On a normal machine no proxy var is set and the client
    connects directly.
    """
    proxy = (
        os.environ.get("HTTPS_PROXY")
        or os.environ.get("https_proxy")
        or os.environ.get("ALL_PROXY")
        or os.environ.get("all_proxy")
    )
    kwargs: dict = {"timeout": timeout_s}
    if proxy:
        kwargs["proxy"] = proxy
    return httpx.Client(**kwargs)


class MissingKeyError(RuntimeError):
    """Raised by keyed adapters when their env key is not configured."""


class FeedError(RuntimeError):
    """Base class for feed failures — always loud, never guessed past."""


class FeedHTTPError(FeedError):
    """The feed answered with a non-retryable HTTP status, or kept
    answering a retryable one until the retry budget ran out."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class FeedUnavailableError(FeedError):
    """The feed could not be reached at all (timeout / connection error)
    after the full retry budget."""


class FeedParseError(FeedError):
    """The feed answered, but the body is not what the adapter parses
    (not JSON, an error page, an error string, the wrong shape)."""


def http_timeout_s() -> float:
    try:
        return float(os.environ.get("DELHI_LOOP_HTTP_TIMEOUT_S", "30"))
    except ValueError:
        return 30.0


def http_max_retries() -> int:
    try:
        return max(0, int(os.environ.get("DELHI_LOOP_HTTP_MAX_RETRIES", "3")))
    except ValueError:
        return 3


def http_backoff_s() -> float:
    try:
        return max(0.0, float(os.environ.get("DELHI_LOOP_HTTP_BACKOFF_S", "0.5")))
    except ValueError:
        return 0.5


RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


def request_with_retries(do_request: Callable[[], httpx.Response],
                         label: str) -> httpx.Response:
    """Run one HTTP request under the shared retry policy.

    `do_request` performs a single attempt. Timeouts and transport
    errors are retried; HTTP 429/5xx are retried; any other 4xx raises
    FeedHTTPError at once (retrying a bad key or a bad range only delays
    the same answer). Exhaustion raises FeedUnavailableError (transport)
    or FeedHTTPError (status) — the caller never sees a silent None.
    """
    attempts = http_max_retries() + 1
    backoff = http_backoff_s()
    last_exc: Exception | None = None
    for attempt in range(attempts):
        if attempt:
            time.sleep(min(backoff * (2 ** (attempt - 1)), 30.0))
        try:
            resp = do_request()
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_exc = exc
            continue
        if resp.status_code in RETRYABLE_STATUS:
            if attempt < attempts - 1:
                continue
            raise FeedHTTPError(
                f"{label}: HTTP {resp.status_code} after {attempts} attempts",
                status_code=resp.status_code,
            )
        if resp.status_code >= 400:
            raise FeedHTTPError(
                f"{label}: HTTP {resp.status_code} (not retryable)",
                status_code=resp.status_code,
            )
        return resp
    raise FeedUnavailableError(
        f"{label}: unreachable after {attempts} attempts "
        f"({type(last_exc).__name__}: {last_exc})"
    )


class BaseAdapter:
    name: str = "base"
    requires_key: str | None = None  # env var name, if any

    def __init__(self, data_dir: Path, timeout_s: float | None = None):
        self.data_dir = Path(data_dir) / self.name
        self.timeout_s = http_timeout_s() if timeout_s is None else timeout_s

    def persist_raw(self, label: str, payload: Any) -> Path:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        path = self.data_dir / f"{stamp}_{label}.json"
        path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        return path

    def _request(self, url: str, params: dict[str, Any] | None,
                 headers: dict[str, str] | None) -> httpx.Response:
        with make_client(self.timeout_s) as client:
            return request_with_retries(
                lambda: client.get(url, params=params, headers=headers),
                label=f"{self.name} GET {url}",
            )

    def get_json(self, url: str, params: dict[str, Any] | None = None,
                 headers: dict[str, str] | None = None) -> Any:
        resp = self._request(url, params, headers)
        try:
            return resp.json()
        except ValueError as exc:
            raise FeedParseError(
                f"{self.name}: response from {url} is not valid JSON "
                f"({exc}); first bytes: {resp.text[:120]!r}"
            ) from exc

    def get_text(self, url: str, params: dict[str, Any] | None = None,
                 headers: dict[str, str] | None = None) -> str:
        return self._request(url, params, headers).text
