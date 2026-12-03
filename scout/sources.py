"""Every outside call goes through SourceClient.call().

Each call ends in one of: FOUND, NOT_FOUND (the source answered "nothing"), UNAVAILABLE (timeout, 5xx or 429
after retries) or ERROR (our request was rejected). Only FOUND and NOT_FOUND are answers; silence is never
read as "nothing exists". Responses are cached for cache_days, and every call's credits go to the ledger.
"""
import hashlib
import json
import socket
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from .store import Store, now_iso

FOUND, NOT_FOUND, UNAVAILABLE, ERROR, SKIPPED_BUDGET = "FOUND", "NOT_FOUND", "UNAVAILABLE", "ERROR", "SKIPPED_BUDGET"


@dataclass
class Result:
    status: str
    data: object = None
    call_id: int | None = None
    url: str = ""
    retrieved_at: str = ""
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.status == FOUND


def request_key(method: str, url: str, body: bytes | None) -> str:
    return hashlib.sha256(f"{method} {url} {body or b''!r}".encode()).hexdigest()[:16]


def urllib_transport(method, url, headers, body, timeout):
    """Returns (http_status, headers, text). Raises TimeoutError or ConnectionError."""
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8", "replace") if e.fp else ""
        return e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, text
    except (socket.timeout, TimeoutError) as e:
        raise TimeoutError(str(e)) from e
    except urllib.error.URLError as e:
        if isinstance(e.reason, (socket.timeout, TimeoutError)):
            raise TimeoutError(str(e.reason)) from e
        raise ConnectionError(str(e.reason)) from e


class SourceClient:
    def __init__(self, store: Store, run_id: str, cfg: dict, transport=urllib_transport, sleep=time.sleep):
        self.store, self.run_id, self.cfg, self.transport, self.sleep = store, run_id, cfg, transport, sleep
        self.limits = cfg["limits"]

    def call(self, endpoint: str, method: str, url: str, payload=None, headers=None, not_found=None) -> Result:
        body = json.dumps(payload, sort_keys=True).encode() if payload is not None else None
        key = request_key(method, url, body)
        cached = self.store.cached_call(key, self.limits.get("cache_days", 7) * 86400)
        if cached:
            return self._result(cached, url)

        estimate = float(self.cfg.get("credit_estimates", {}).get(endpoint, 1))
        spent = self.store.credits_spent(self.run_id)
        if spent + estimate > self.limits["max_credits_per_run"]:
            reason = f"credit limit {self.limits['max_credits_per_run']} reached (spent {spent:g})"
            cid = self.store.record_call(run_id=self.run_id, endpoint=endpoint, request_key=key,
                                         request_json=json.dumps(payload), status=SKIPPED_BUDGET, error=reason,
                                         retrieved_at=now_iso())
            return Result(SKIPPED_BUDGET, None, cid, url, now_iso(), reason)

        status, http_status, text, error, credits, attempts = UNAVAILABLE, None, None, "", 0.0, 0
        while attempts < 1 + int(self.limits["max_retries"]):
            attempts += 1
            try:
                http_status, rh, text = self.transport(method, url, headers or {}, body, self.limits["http_timeout_s"])
            except (TimeoutError, ConnectionError) as e:
                error = f"{type(e).__name__}: {e}"
                self.sleep(self.limits["backoff_s"] * attempts)
                continue
            if http_status == 429 or http_status >= 500:
                wait = float(rh.get("x-ratelimit-reset") or rh.get("retry-after") or self.limits["backoff_s"] * attempts)
                error = f"HTTP {http_status}"
                self.sleep(min(wait, 60))
                continue
            credits = float(rh.get("x-credits-used") or (estimate if 200 <= http_status < 300 else 0))
            if http_status == 404:
                status, error = NOT_FOUND, ""
            elif http_status >= 400:
                status, error = ERROR, f"HTTP {http_status}: {text[:300]}"
            else:
                status, error = FOUND, ""
                if not_found:
                    try:
                        if not_found(json.loads(text)):
                            status = NOT_FOUND
                    except (ValueError, TypeError):
                        pass
            break
        cid = self.store.record_call(run_id=self.run_id, endpoint=endpoint, request_key=key,
                                     request_json=json.dumps(payload), status=status, http_status=http_status,
                                     response_text=text, error=error, credits=credits, attempts=attempts,
                                     retrieved_at=now_iso())
        return self._result(self.store.call(cid), url)

    @staticmethod
    def _result(row, url) -> Result:
        data = None
        if row["response_text"]:
            try:
                data = json.loads(row["response_text"])
            except ValueError:
                data = row["response_text"]
        return Result(row["status"], data, row["id"], url, row["retrieved_at"], row["error"] or "")
