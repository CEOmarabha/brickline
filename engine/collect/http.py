"""One GET with a timeout and retries, shared by the bulk collectors, plus per-host request counters."""

from __future__ import annotations

import http.client
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from functools import lru_cache

RETRY_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})
# URLError, TimeoutError and ConnectionError are all OSError; a body cut short raises IncompleteRead instead.
TRANSIENT = (OSError, http.client.HTTPException)
USER_AGENT = "BricklineResearchBot/0.1 (public-records research; +contact: founder)"
ROBOT_TOKEN = "BricklineResearchBot"

_STATS_LOCK = threading.Lock()
_STATS: dict[str, dict[str, float]] = {}


def record_request(
    url: str, *, ok: bool, nbytes: int = 0, seconds: float = 0.0, retried: bool = False
) -> None:
    """Count one HTTP attempt for `url`'s host. A failed attempt that will be retried counts as a retry, not a failure."""
    host = urllib.parse.urlsplit(url).netloc or "unknown"
    with _STATS_LOCK:
        stats = _STATS.setdefault(
            host, {"requests": 0, "ok": 0, "retries": 0, "failed": 0, "bytes": 0, "seconds": 0.0}
        )
        stats["requests"] += 1
        stats["seconds"] += seconds
        if ok:
            stats["ok"] += 1
            stats["bytes"] += nbytes
        elif retried:
            stats["retries"] += 1
        else:
            stats["failed"] += 1


def request_stats() -> dict[str, dict[str, float]]:
    """Per-host counters since the last reset: requests, ok, retries, failed, bytes, seconds."""
    with _STATS_LOCK:
        return {
            host: {k: round(v, 3) if isinstance(v, float) else v for k, v in stats.items()}
            for host, stats in sorted(_STATS.items())
        }


def reset_request_stats() -> None:
    with _STATS_LOCK:
        _STATS.clear()


class FetchError(RuntimeError):
    """A download that failed for good. `status` is the HTTP status when the server answered, else None."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


def default_headers(extra: dict[str, str] | None = None) -> dict[str, str]:
    headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    if extra:
        headers.update(extra)
    return headers


def robots_allowed(url: str, user_agent: str = ROBOT_TOKEN) -> bool:
    """True when robots.txt allows this path, or when robots.txt is missing/unreadable.

    A 401/403 on robots.txt is treated as no crawl (same rule as engine.enrich.web).
    robots.txt is fetched once per host and scheme for the life of the process.
    """
    parts = urllib.parse.urlsplit(url)
    rules = _robots_rules(f"{parts.scheme}://{parts.netloc}/robots.txt")
    if isinstance(rules, bool):
        return rules
    return rules.can_fetch(user_agent, url)


@lru_cache(maxsize=256)
def _robots_rules(robots_url: str) -> urllib.robotparser.RobotFileParser | bool:
    """Parsed robots.txt, or True (missing/unreadable: allowed) or False (401/403: no crawl)."""
    parser = urllib.robotparser.RobotFileParser()
    started = time.monotonic()
    try:
        req = urllib.request.Request(robots_url, headers=default_headers())
        with urllib.request.urlopen(req, timeout=15) as resp:
            status = getattr(resp, "status", 200)
            body = resp.read()
        record_request(robots_url, ok=True, nbytes=len(body), seconds=time.monotonic() - started)
        if status in {401, 403}:
            return False
        parser.parse(body.decode("utf-8", "replace").splitlines())
    except urllib.error.HTTPError as exc:
        record_request(robots_url, ok=False, seconds=time.monotonic() - started)
        if exc.code in {401, 403}:
            return False
        return True
    except (OSError, http.client.HTTPException, UnicodeError):
        record_request(robots_url, ok=False, seconds=time.monotonic() - started)
        return True
    return parser


def get_bytes(
    url: str,
    *,
    timeout: float = 600,
    attempts: int = 5,
    headers: dict[str, str] | None = None,
    sleep=time.sleep,
) -> bytes:
    """Body of `url`. Retries timeouts, dropped connections and 408/425/429/5xx with exponential backoff
    (4, 8, 16, ... seconds); any other HTTP error (400, 403, 404) is final at once."""
    req = urllib.request.Request(url, headers=default_headers(headers))
    for attempt in range(attempts):
        started = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read()
            record_request(url, ok=True, nbytes=len(body), seconds=time.monotonic() - started)
            return body
        except urllib.error.HTTPError as exc:
            final = exc.code not in RETRY_STATUS or attempt == attempts - 1
            record_request(url, ok=False, seconds=time.monotonic() - started, retried=not final)
            if final:
                raise FetchError(f"HTTP {exc.code} for {url}", exc.code) from exc
        except TRANSIENT as exc:
            final = attempt == attempts - 1
            record_request(url, ok=False, seconds=time.monotonic() - started, retried=not final)
            if final:
                raise FetchError(f"download failed after {attempts} attempts: {url} ({exc})") from exc
        sleep(4 * 2**attempt)
    raise AssertionError("unreachable")


def get_text(
    url: str, *, timeout: float = 60, attempts: int = 4, headers: dict[str, str] | None = None
) -> str:
    return get_bytes(url, timeout=timeout, attempts=attempts, headers=headers).decode("utf-8", "replace")


def get_json(url: str, *, timeout: float = 60, attempts: int = 4, headers: dict[str, str] | None = None):
    return json.loads(get_text(url, timeout=timeout, attempts=attempts, headers=headers))
