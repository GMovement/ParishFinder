"""Polite, cached HTTP fetching with robots.txt, ETag and retry support."""

import hashlib
import json
import time
from pathlib import Path
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

import httpx


class FetchError(Exception):
    pass


class Fetcher:
    def __init__(
        self,
        *,
        user_agent: str,
        timeout: float,
        delay: float,
        cache_dir: Path,
        cache_ttl: int,
        respect_robots: bool = True,
        max_retries: int = 2,
        retry_backoff: float = 1.5,
    ) -> None:
        self.user_agent = user_agent
        self.delay = delay
        self.cache_dir = cache_dir
        self.cache_ttl = cache_ttl
        self.respect_robots = respect_robots
        self.max_retries = max_retries
        self.retry_backoff = retry_backoff
        self.delay_overrides: dict[str, float] = {}
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._client = httpx.Client(
            headers={"User-Agent": user_agent},
            timeout=timeout,
            follow_redirects=True,
        )
        self._robots: dict[str, RobotFileParser | None] = {}
        self._last_request: dict[str, float] = {}

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "Fetcher":
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def set_host_delay(self, url: str, delay: float) -> None:
        """Apply a per-source crawl delay to every request for this host."""
        self.delay_overrides[urlparse(url).netloc] = delay

    def _throttle(self, url: str) -> None:
        host = urlparse(url).netloc
        delay = self.delay_overrides.get(host, self.delay)
        last = self._last_request.get(host)
        if last is not None:
            elapsed = time.monotonic() - last
            if elapsed < delay:
                time.sleep(delay - elapsed)
        self._last_request[host] = time.monotonic()

    def _request(self, url: str, headers: dict[str, str] | None = None) -> httpx.Response:
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self._throttle(url)
            try:
                response = self._client.get(url, headers=headers or {})
                if response.status_code in {429, 500, 502, 503, 504}:
                    if attempt >= self.max_retries:
                        response.raise_for_status()
                    retry_after = response.headers.get("Retry-After", "")
                    try:
                        wait = float(retry_after)
                    except ValueError:
                        wait = self.retry_backoff * (2**attempt)
                    time.sleep(min(wait, 30.0))
                    continue
                response.raise_for_status()
                return response
            except httpx.HTTPError as exc:
                last_error = exc
                if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code < 500:
                    raise FetchError(f"Failed to fetch {url}: {exc}") from exc
                if attempt < self.max_retries:
                    time.sleep(self.retry_backoff * (2**attempt))
                    continue
        raise FetchError(f"Failed to fetch {url}: {last_error}")

    def _robots_for(self, url: str) -> RobotFileParser | None:
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin in self._robots:
            return self._robots[origin]
        parser: RobotFileParser | None = None
        try:
            response = self._request(f"{origin}/robots.txt")
            if response.status_code == 200:
                parser = RobotFileParser()
                parser.parse(response.text.splitlines())
        except FetchError:
            parser = None
        self._robots[origin] = parser
        return parser

    def _allowed(self, url: str) -> bool:
        if not self.respect_robots:
            return True
        parser = self._robots_for(url)
        return True if parser is None else parser.can_fetch(self.user_agent, url)

    def _cache_key(self, url: str) -> Path:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
        return self.cache_dir / digest

    def _read_cache(self, url: str) -> tuple[str, dict]:
        body_path = self._cache_key(url).with_suffix(".html")
        meta_path = self._cache_key(url).with_suffix(".json")
        html = body_path.read_text(encoding="utf-8")
        meta: dict = {}
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                meta = {}
        return html, meta

    def _write_cache(self, url: str, html: str, response: httpx.Response) -> None:
        body_path = self._cache_key(url).with_suffix(".html")
        meta_path = self._cache_key(url).with_suffix(".json")
        body_path.write_text(html, encoding="utf-8")
        meta_path.write_text(
            json.dumps(
                {
                    "etag": response.headers.get("ETag"),
                    "last_modified": response.headers.get("Last-Modified"),
                    "fetched_at": time.time(),
                    "url": str(response.url),
                }
            ),
            encoding="utf-8",
        )

    def get(self, url: str, headers: dict[str, str] | None = None) -> str:
        """Fetch *url*, optionally adding request headers for a single site."""
        if not self._allowed(url):
            raise FetchError(f"robots.txt disallows fetching {url}")

        force = self.cache_ttl <= 0
        cached: tuple[str, dict] | None = None
        if not force:
            try:
                cached = self._read_cache(url)
            except (OSError, UnicodeDecodeError):
                cached = None
            if cached is not None:
                age = time.time() - cached[1].get("fetched_at", 0)
                if age < self.cache_ttl:
                    return cached[0]

        request_headers: dict[str, str] = dict(headers or {})
        if cached is not None:
            if cached[1].get("etag"):
                request_headers["If-None-Match"] = cached[1]["etag"]
            if cached[1].get("last_modified"):
                request_headers["If-Modified-Since"] = cached[1]["last_modified"]

        response = self._request(url, headers=request_headers)
        if response.status_code == 304 and cached is not None:
            body_path = self._cache_key(url).with_suffix(".html")
            meta_path = self._cache_key(url).with_suffix(".json")
            body_path.touch()
            meta = dict(cached[1])
            meta["fetched_at"] = time.time()
            meta_path.write_text(json.dumps(meta), encoding="utf-8")
            return cached[0]

        html = response.text
        self._write_cache(url, html, response)
        return html

    def post(self, url: str, data: dict) -> str:
        """POST form data (for sites whose finder results are AJAX-only)."""
        if not self._allowed(url):
            raise FetchError(f"robots.txt disallows fetching {url}")

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self._throttle(url)
            try:
                response = self._client.post(url, data=data)
                if response.status_code in {429, 500, 502, 503, 504}:
                    if attempt >= self.max_retries:
                        response.raise_for_status()
                    retry_after = response.headers.get("Retry-After", "")
                    try:
                        wait = float(retry_after)
                    except ValueError:
                        wait = self.retry_backoff * (2**attempt)
                    time.sleep(min(wait, 30.0))
                    continue
                response.raise_for_status()
                return response.text
            except httpx.HTTPError as exc:
                last_error = exc
                if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code < 500:
                    raise FetchError(f"Failed to POST {url}: {exc}") from exc
                if attempt < self.max_retries:
                    time.sleep(self.retry_backoff * (2**attempt))
                    continue
        raise FetchError(f"Failed to POST {url}: {last_error}")
