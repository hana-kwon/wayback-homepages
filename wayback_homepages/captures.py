"""Find captures of a page in the Wayback Machine CDX index and choose one."""
import json
import urllib.parse
from dataclasses import dataclass
from datetime import date, datetime

CDX = "https://web.archive.org/cdx/search/cdx"


@dataclass(frozen=True)
class Capture:
    timestamp: str      # YYYYMMDDhhmmss
    original: str       # URL as captured
    mimetype: str
    status: str
    digest: str

    @property
    def raw_url(self):
        """The archived bytes as served at capture time, without the Wayback toolbar or rewritten links."""
        return f"https://web.archive.org/web/{self.timestamp}id_/{self.original}"

    @property
    def view_url(self):
        return f"https://web.archive.org/web/{self.timestamp}/{self.original}"

    @property
    def when(self):
        return datetime.strptime(self.timestamp[:14].ljust(14, "0"), "%Y%m%d%H%M%S")


def normalize_target(s):
    """'Example.com', 'https://www.example.com/', 'example.com/about' -> 'example.com' (+ path if any)."""
    s = s.strip()
    if not s:
        raise ValueError("empty url")
    u = urllib.parse.urlparse(s if "://" in s else "https://" + s)
    host = (u.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if not host or "." not in host:
        raise ValueError(f"not a web address: {s!r}")
    path = u.path.rstrip("/")
    return host + path


def ts(d):
    """date, datetime or 'YYYY-MM-DD' -> CDX timestamp prefix."""
    if isinstance(d, str):
        d = date.fromisoformat(d)
    return d.strftime("%Y%m%d") + ("%02d%02d%02d" % (d.hour, d.minute, d.second) if isinstance(d, datetime) else "")


def cdx_query(target, start=None, end=None, html_only=True):
    p = {"url": target + ("/" if "/" not in target else ""), "output": "json",
         "fl": "timestamp,original,mimetype,statuscode,digest", "filter": "statuscode:200"}
    if start:
        p["from"] = ts(start)
    if end:
        p["to"] = ts(end)
    q = urllib.parse.urlencode(p)
    if html_only:
        q += "&" + urllib.parse.urlencode({"filter": "mimetype:text/html"})
    return f"{CDX}?{q}"


def parse_cdx(body):
    """CDX JSON output (header row first) -> list of Capture, oldest first."""
    text = body.decode("utf-8", errors="replace").strip() if isinstance(body, bytes) else body.strip()
    if not text:
        return []
    rows = json.loads(text)
    if not rows:
        return []
    head = rows[0]
    out = []
    for r in rows[1:]:
        d = dict(zip(head, r))
        out.append(Capture(d.get("timestamp", ""), d.get("original", ""), d.get("mimetype", ""), d.get("statuscode", ""), d.get("digest", "")))
    return sorted(out, key=lambda c: c.timestamp)


def choose(captures, rule, target_date=None):
    """Pick one capture.

    rule = "latest"   : latest capture in the queried window (use with an end date for "latest before")
           "earliest" : earliest capture in the queried window
           "nearest"  : capture closest in time to target_date
    """
    if not captures:
        return None
    if rule == "latest":
        return captures[-1]
    if rule == "earliest":
        return captures[0]
    if rule == "nearest":
        t = datetime.combine(date.fromisoformat(target_date), datetime.min.time()) if isinstance(target_date, str) else target_date
        return min(captures, key=lambda c: (abs((c.when - t).total_seconds()), c.timestamp))
    raise ValueError(f"unknown rule {rule!r}")


def find_capture(client, target, start=None, end=None, rule="latest", target_date=None):
    """Query the CDX index and return (capture or None, number of captures in the window)."""
    status, _, body = client.get(cdx_query(target, start, end))
    if status != 200:
        raise RuntimeError(f"CDX query failed with HTTP {status}")
    caps = parse_cdx(body)
    return choose(caps, rule, target_date), len(caps)
