"""Polite HTTP access to the Internet Archive: rate limit, retries with backoff, archive-only redirects."""
import gzip
import time
import urllib.error
import urllib.request
import zlib

ARCHIVE = "https://web.archive.org/"
DEFAULT_UA = "wayback-homepages/0.1 (+https://github.com/hana-kwon/wayback-homepages)"
RETRY_STATUS = {429, 500, 502, 503, 504}


class LeftArchive(Exception):
    """A capture redirected to a page outside web.archive.org (for example the live site)."""


class _ArchiveOnly(urllib.request.HTTPRedirectHandler):
    # ★ a capture can redirect to the live site; never leave the archive
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith(ARCHIVE):
            raise LeftArchive(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Client:
    """Sequential client. `delay` is the minimum time between requests, in seconds."""

    def __init__(self, delay=1.5, timeout=60, retries=4, user_agent=DEFAULT_UA, opener=None, sleep=time.sleep, clock=time.monotonic):
        self.delay, self.timeout, self.retries, self.ua = delay, timeout, retries, user_agent
        self.opener = opener or urllib.request.build_opener(_ArchiveOnly)
        self.sleep, self.clock = sleep, clock
        self._last = None
        self.requests = 0

    def _wait(self):
        if self._last is not None:
            gap = self.delay - (self.clock() - self._last)
            if gap > 0:
                self.sleep(gap)
        self._last = self.clock()

    def get(self, url):
        """Return (status, headers, body bytes). Raises after the last retry; 404 and other client errors return."""
        backoff = 10.0
        for attempt in range(self.retries + 1):
            self._wait()
            self.requests += 1
            try:
                req = urllib.request.Request(url, headers={"User-Agent": self.ua, "Accept-Encoding": "gzip"})
                with self.opener.open(req, timeout=self.timeout) as r:
                    return r.status, dict(r.headers), decode_body(r.read(), r.headers.get("Content-Encoding"))
            except urllib.error.HTTPError as e:
                if e.code in RETRY_STATUS and attempt < self.retries:
                    wait = _retry_after(e.headers) or backoff
                    self.sleep(wait)
                    backoff *= 2
                    continue
                return e.code, dict(e.headers or {}), b""
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                if attempt < self.retries:
                    self.sleep(backoff)
                    backoff *= 2
                    continue
                raise
        raise RuntimeError(f"unreachable: {url}")


def decode_body(raw, encoding=None):
    if (encoding or "").lower() == "gzip" or raw[:2] == b"\x1f\x8b":
        try:
            return gzip.decompress(raw)
        except OSError:
            return raw
    if (encoding or "").lower() == "deflate":
        try:
            return zlib.decompress(raw)
        except zlib.error:
            return raw
    return raw


def _retry_after(headers):
    try:
        return float((headers or {}).get("Retry-After"))
    except (TypeError, ValueError):
        return None
