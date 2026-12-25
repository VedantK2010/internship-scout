"""Every outside call goes through SourceClient.call(): Crustdata and Claude alike.

Each call ends in one of: FOUND, NOT_FOUND (the source answered "nothing"), UNAVAILABLE (timeout, 5xx or 429
after retries) or ERROR (our request was rejected). Only FOUND and NOT_FOUND are answers; silence is never
read as "nothing exists". Responses are cached for cache_days, and every call's cost goes to the ledger:
Crustdata credits, or Claude tokens and dollars.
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
CLAUDE_URL = "https://api.anthropic.com/v1/messages"
CLAUDE = "/v1/messages"


class NotRecorded(ConnectionError):
    """Replay mode has no recorded answer for this request: unavailable at once, no retries."""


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


_claude = None


def claude_transport(method, url, headers, body, timeout):
    """Sends a Messages request through Anthropic's SDK and returns it in the same (status, headers, text)
    shape as every other source, so caching, retries, recording and replay work unchanged. The SDK's own
    retries are off: SourceClient retries, and logs every attempt."""
    global _claude
    import anthropic                     # only needed for live Claude calls; demo mode and tests never import it
    if _claude is None:
        _claude = anthropic.Anthropic(max_retries=0)    # reads ANTHROPIC_API_KEY
    try:
        raw = _claude.with_options(timeout=timeout).messages.with_raw_response.create(**json.loads(body))
        return raw.status_code, {k.lower(): v for k, v in raw.headers.items()}, raw.read().decode("utf-8")
    except anthropic.APITimeoutError as e:
        raise TimeoutError(str(e)) from e
    except anthropic.APIConnectionError as e:
        raise ConnectionError(str(e)) from e
    except anthropic.APIStatusError as e:
        # 429 and 5xx are retried by SourceClient; other 4xx (bad request, auth) are recorded as ERROR.
        return e.status_code, {k.lower(): v for k, v in e.response.headers.items()}, e.response.text


def default_transport(method, url, headers, body, timeout):
    if url.startswith(CLAUDE_URL):
        return claude_transport(method, url, headers, body, timeout)
    return urllib_transport(method, url, headers, body, timeout)


def claude_cost(data, cfg: dict) -> tuple[int, int, float]:
    """(input tokens, output tokens, US dollars) of one Messages response. Thinking is billed as output."""
    u = (data or {}).get("usage") or {} if isinstance(data, dict) else {}
    tin = int(u.get("input_tokens") or 0) + int(u.get("cache_creation_input_tokens") or 0) \
        + int(u.get("cache_read_input_tokens") or 0)
    tout = int(u.get("output_tokens") or 0)
    p = cfg.get("llm", {})
    long = tin > p.get("long_prompt_tokens", 100_000)
    pin = p.get("price_input_long" if long else "price_input", 0.10)
    pout = p.get("price_output_long" if long else "price_output", 0.50)
    return tin, tout, round((tin * pin + tout * pout) / 1e6, 6)


class SourceClient:
    def __init__(self, store: Store, run_id: str, cfg: dict, transport=default_transport, sleep=time.sleep):
        self.store, self.run_id, self.cfg, self.transport, self.sleep = store, run_id, cfg, transport, sleep
        self.limits = cfg["limits"]

    def _over_budget(self, endpoint: str) -> str:
        if endpoint == CLAUDE:
            est = float(self.cfg.get("llm", {}).get("estimate_usd_per_call", 0.01))
            spent, cap = self.store.usd_spent(self.run_id), float(self.limits.get("max_llm_usd_per_run", 1.0))
            return f"Claude budget ${cap:g} reached (spent ${spent:.4f})" if spent + est > cap else ""
        est = float(self.cfg.get("credit_estimates", {}).get(endpoint, 1))
        spent, cap = self.store.credits_spent(self.run_id), self.limits["max_credits_per_run"]
        return f"credit limit {cap} reached (spent {spent:g})" if spent + est > cap else ""

    def call(self, endpoint: str, method: str, url: str, payload=None, headers=None, not_found=None) -> Result:
        body = json.dumps(payload, sort_keys=True).encode() if payload is not None else None
        key = request_key(method, url, body)
        cached = self.store.cached_call(key, self.limits.get("cache_days", 7) * 86400)
        if cached:
            return self._result(cached, url)

        over = self._over_budget(endpoint)
        if over:
            cid = self.store.record_call(run_id=self.run_id, endpoint=endpoint, request_key=key,
                                         request_json=json.dumps(payload), status=SKIPPED_BUDGET, error=over,
                                         retrieved_at=now_iso())
            return Result(SKIPPED_BUDGET, None, cid, url, now_iso(), over)

        estimate = float(self.cfg.get("credit_estimates", {}).get(endpoint, 1))
        timeout = self.cfg.get("llm", {}).get("timeout_s", 120) if endpoint == CLAUDE else self.limits["http_timeout_s"]
        status, http_status, text, error, credits, attempts = UNAVAILABLE, None, None, "", 0.0, 0
        while attempts < 1 + int(self.limits["max_retries"]):
            attempts += 1
            try:
                http_status, rh, text = self.transport(method, url, headers or {}, body, timeout)
            except NotRecorded as e:
                error = str(e)
                break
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
        tin = tout = 0
        usd = 0.0
        if endpoint == CLAUDE and text and http_status and http_status < 400:
            try:
                tin, tout, usd = claude_cost(json.loads(text), self.cfg)
            except ValueError:
                pass
        cid = self.store.record_call(run_id=self.run_id, endpoint=endpoint, request_key=key,
                                     request_json=json.dumps(payload), status=status, http_status=http_status,
                                     response_text=text, error=error, credits=credits, attempts=attempts,
                                     tokens_in=tin, tokens_out=tout, usd=usd, retrieved_at=now_iso())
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
