"""Pinned Alpaca paper client. Stdlib HTTPS only.

Credentials are read from the environment at call time and are never written
to disk, logged, or copied into exceptions. A missing variable or any host
other than ``paper-api.alpaca.markets`` fails closed before a socket opens
when the failure can be decided locally.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request

from benchmarks.paper_trader.control_plane import PAPER_BASE, homeostat, validate_paper_endpoint


class PaperCredentialsMissing(RuntimeError):
    """The process environment has no paper credentials."""

    code = "E_PAPER_CREDENTIALS_MISSING"

    def __init__(self):
        super().__init__("Alpaca paper credentials are absent from the environment")


class PaperRequestError(RuntimeError):
    """The paper endpoint failed. The message never includes credentials."""

    code = "E_PAPER_REQUEST"


class AlpacaPaperClient:
    """HTTPS client fixed to ``https://paper-api.alpaca.markets/v2``."""

    def __init__(self, base_url: str = PAPER_BASE):
        cleaned = base_url.rstrip("/")
        validate_paper_endpoint(cleaned)
        path = urllib.parse.urlsplit(cleaned).path.rstrip("/")
        if path != "/v2":
            raise homeostat().IntegrityViolation(
                "order_execution",
                PAPER_BASE,
                cleaned,
                "client is pinned to the paper v2 root",
            )
        self.base_url = PAPER_BASE

    def _credentials(self) -> tuple[str, str]:
        # Names are read here, at call time, and are not copied onto the instance.
        key_id = os.environ.get("ALPACA_API_KEY", "")
        key_secret = os.environ.get("ALPACA_SECRET_KEY", "")
        if not key_id or not key_secret:
            raise PaperCredentialsMissing()
        return key_id, key_secret

    def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        key, secret = self._credentials()
        if not path.startswith("/"):
            path = "/" + path
        url = validate_paper_endpoint(self.base_url + path)
        data = None if body is None else json.dumps(body).encode("utf-8")
        request = urllib.request.Request(url, data=data, method=method)
        request.add_header("APCA-API-KEY-ID", key)
        request.add_header("APCA-API-SECRET-KEY", secret)
        if body is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(request, timeout=10.0) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            raise PaperRequestError(f"paper endpoint returned HTTP {exc.code}") from None
        except urllib.error.URLError:
            raise PaperRequestError("paper endpoint unreachable") from None
        if not raw:
            return {}
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            raise PaperRequestError("paper endpoint returned a non-JSON body") from None
        if not isinstance(parsed, (dict, list)):
            raise PaperRequestError("paper endpoint returned an unexpected document")
        return parsed

    def get_account(self) -> dict:
        return self._request("GET", "/account")

    def list_positions(self) -> dict:
        return self._request("GET", "/positions")

    def submit_order(self, order: dict) -> dict:
        symbol = str(order.get("symbol", ""))
        side = str(order.get("side", ""))
        if side not in ("buy", "sell") or not symbol:
            raise PaperRequestError("order is missing a paper side or symbol")
        if float(order.get("qty", 0) or 0) < 0.0:
            raise PaperRequestError("short and negative quantities are refused")
        payload = {
            "symbol": symbol,
            "side": side,
            "type": "market",
            "time_in_force": "day",
            "qty": order.get("qty"),
        }
        return self._request("POST", "/orders", payload)
