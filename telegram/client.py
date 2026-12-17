"""Minimal client of the telegram-bridge JSON API."""

from typing import Any

import requests

from shelfmark.plugin_api import config

DEFAULT_BRIDGE_URL = "http://telegram-bridge:8080"
DEFAULT_DOWNLOAD_DIR = "/downloads"

# (connect, read). Searches run several Telegram queries per chat, so the read side is long.
SEARCH_TIMEOUT = (5, 120)
QUICK_TIMEOUT = (5, 20)


class BridgeError(Exception):
    """The bridge answered with an error, or could not be reached.

    ``code`` is the bridge's ``error`` value (``flood_wait``, ``session_invalid``,
    ``not_ready``, ``not_found``, ``bad_request``, ``internal``) or ``unreachable``.
    """

    def __init__(self, code: str, message: str, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after


class BridgeClient:
    """One bridge, addressed by base URL. The API has no authentication."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self._session = requests.Session()
        # The bridge is on the private stack network. HTTP(S)_PROXY from the environment is
        # meant for the internet and would send these requests to the proxy.
        self._session.trust_env = False

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        params: dict[str, str] | None = None,
        timeout: tuple[int, int] = QUICK_TIMEOUT,
    ) -> dict[str, Any]:
        try:
            response = self._session.request(
                method, self.base_url + path, json=body, params=params, timeout=timeout
            )
        except requests.RequestException as exc:
            msg = f"Cannot reach the Telegram bridge at {self.base_url} ({type(exc).__name__})"
            raise BridgeError("unreachable", msg) from exc

        try:
            data = response.json()
        except ValueError:
            data = None
        if not isinstance(data, dict):
            msg = f"The Telegram bridge answered HTTP {response.status_code} without JSON"
            raise BridgeError("internal", msg)
        if response.status_code >= 400:
            retry_after = data.get("retry_after")
            raise BridgeError(
                str(data.get("error") or "internal"),
                str(data.get("message") or f"HTTP {response.status_code}"),
                retry_after if isinstance(retry_after, int) else None,
            )
        return data

    def health(self) -> dict[str, Any]:
        return self._request("GET", "/health")

    def chats(self) -> list[dict[str, Any]]:
        return list(self._request("GET", "/chats").get("chats") or [])

    def index(self) -> list[dict[str, Any]]:
        return list(self._request("GET", "/index").get("chats") or [])

    def search(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/search", body=payload, timeout=SEARCH_TIMEOUT)

    def start_download(self, chat: str, message_id: int) -> dict[str, Any]:
        return self._request("POST", "/download", body={"chat": chat, "message_id": message_id})

    def job(self, job_id: str) -> dict[str, Any]:
        return self._request("GET", f"/download/{job_id}")

    def delete_job(self, job_id: str) -> dict[str, Any]:
        return self._request("DELETE", f"/download/{job_id}")


def build_client(base_url: str | None = None) -> BridgeClient | None:
    """A client for the configured bridge, or None when no URL is set."""
    url = (
        base_url if base_url is not None else config.get("TELEGRAM_BRIDGE_URL", DEFAULT_BRIDGE_URL)
    )
    url = str(url or "").strip()
    return BridgeClient(url) if url.startswith(("http://", "https://")) else None
