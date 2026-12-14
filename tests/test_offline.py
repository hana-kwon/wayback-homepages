"""Offline tests: no network. A fake client stands in for the Internet Archive."""
import json
from datetime import date

import pytest

from wayback_homepages import cli
from wayback_homepages.captures import Capture, cdx_query, choose, normalize_target, parse_cdx
from wayback_homepages.http import Client, decode_body
from wayback_homepages.text import decode_html, extract, mask_emails

CDX_BODY = json.dumps([
    ["timestamp", "original", "mimetype", "statuscode", "digest"],
    ["20221001120000", "https://www.example.com/", "text/html", "200", "A"],
    ["20221128090000", "https://example.com/", "text/html", "200", "B"],
    ["20220101000000", "http://example.com/", "text/html", "200", "C"],
]).encode()

PAGE = b"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title> Example AI \xe2\x80\x93 Home </title>
<meta name="description" content="We train our own models &amp; sell them.">
<style>body{color:red}</style><script>var x = "hidden";</script></head>
<body><nav>Home | Pricing | Login</nav><h1>Proprietary models for retail</h1>
<p>Our team built the models in house. Contact sales@example.com or ceo@example.com</p>
<svg><text>logo</text></svg><img src="a.png" alt="Product screenshot"><footer>Copyright 2022</footer></body></html>"""


class FakeClient:
    def __init__(self, responses):
        self.responses, self.requests, self.urls = responses, 0, []

    def get(self, url):
        self.requests += 1
        self.urls.append(url)
        for key, resp in self.responses.items():
            if key in url:
                return resp
        return 404, {}, b""


def test_normalize_target():
    assert normalize_target("Example.com") == "example.com"
    assert normalize_target("https://www.Example.com/") == "example.com"
    assert normalize_target("example.com/about/") == "example.com/about"
    with pytest.raises(ValueError):
        normalize_target("not a url")
    with pytest.raises(ValueError):
        normalize_target("  ")


def test_parse_and_choose():
    caps = parse_cdx(CDX_BODY)
    assert [c.timestamp for c in caps] == ["20220101000000", "20221001120000", "20221128090000"]
    assert choose(caps, "latest").digest == "B"
    assert choose(caps, "earliest").digest == "C"
    assert choose(caps, "nearest", "2022-10-03").digest == "A"
    assert choose([], "latest") is None
    assert parse_cdx(b"") == [] and parse_cdx(b"[]") == []
    c = caps[-1]
    assert c.raw_url == "https://web.archive.org/web/20221128090000id_/https://example.com/"
    assert c.view_url == "https://web.archive.org/web/20221128090000/https://example.com/"


def test_cdx_query_window_is_inclusive_day_prefix():
    q = cdx_query("example.com", "1996-01-01", date(2022, 11, 29))
    assert "url=example.com%2F" in q and "from=19960101" in q and "to=20221129" in q
    assert "filter=statuscode%3A200" in q and "filter=mimetype%3Atext%2Fhtml" in q


def test_extract_text():
    p = extract(decode_html(PAGE))
    assert p["title"] == "Example AI – Home"
    assert p["meta_description"] == "We train our own models & sell them."
    assert p["lang"] == "en"
    assert "Proprietary models for retail" in p["text"]
    assert "hidden" not in p["text"] and "color:red" not in p["text"] and "logo" not in p["text"]
    assert "Product screenshot" not in p["text"]          # alt text is opt-in
    assert "Home | Pricing" in p["text"]                  # nav kept by default
    q = extract(decode_html(PAGE), drop_nav=True, include_alt=True)
    assert "Home | Pricing" not in q["text"] and "Copyright" not in q["text"]
    assert "Product screenshot" in q["text"]


def test_mask_emails():
    t, n = mask_emails("write to sales@example.com or a.b@x.co.uk; glued: x@y.comz@w.org")
    assert "@" not in t.replace("[email]", "") and n >= 3


def test_decode_html_charsets():
    latin = "<meta charset='iso-8859-1'><p>Caf\xe9</p>".encode("latin-1")
    assert "Café" in decode_html(latin)
    assert "Café" in decode_html("<p>Café</p>".encode("utf-8"))


def test_decode_body_gzip():
    import gzip
    assert decode_body(gzip.compress(b"hello")) == b"hello"
    assert decode_body(b"plain") == b"plain"


def test_client_rate_limit_and_retry():
    import urllib.error

    class Resp:
        def __init__(self, status, body):
            self.status, self.headers, self._b = status, {"Content-Type": "text/html"}, body

        def read(self):
            return self._b

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    calls = []

    class Opener:
        def open(self, req, timeout):
            calls.append(req.full_url)
            if len(calls) == 1:
                raise urllib.error.HTTPError(req.full_url, 503, "busy", {"Retry-After": "2"}, None)
            return Resp(200, b"ok")

    slept = []
    t = [0.0]
    c = Client(delay=1.5, opener=Opener(), sleep=lambda s: (slept.append(s), t.__setitem__(0, t[0] + s)), clock=lambda: t[0])
    assert c.get("https://web.archive.org/x") == (200, {"Content-Type": "text/html"}, b"ok")
    assert slept[0] == 2.0                      # honoured Retry-After
    assert c.requests == 2


def run_cli(tmp_path, rows, args, responses):
    inp = tmp_path / "in.csv"
    head = list(rows[0])
    inp.write_text(",".join(head) + "\n" + "\n".join(",".join(r[h] for h in head) for r in rows) + "\n")
    out = tmp_path / "out.jsonl"
    fake = FakeClient(responses)
    counts = cli.main([str(inp), str(out), *args], client=fake)
    recs = [json.loads(l) for l in out.read_text().splitlines()]
    return counts, recs, fake


def test_cli_end_to_end(tmp_path):
    responses = {"cdx/search/cdx": (200, {}, CDX_BODY),
                 "20221128090000id_/https://example.com/": (200, {"Content-Type": "text/html; charset=utf-8"}, PAGE)}
    rows = [{"id": "ex", "url": "https://www.example.com"}, {"id": "bad", "url": "nope"}, {"id": "skip", "url": "casino-site.com"}]
    excl = tmp_path / "exclude.txt"
    excl.write_text("# adult and gambling\ncasino\n")
    counts, recs, fake = run_cli(tmp_path, rows, ["--before", "2022-11-30", "--mask-emails", "--min-chars", "10", "--exclude", str(excl)], responses)
    assert counts == {"ok": 1, "bad_url": 1, "excluded": 1}
    r = recs[0]
    assert r["capture_timestamp"] == "20221128090000" and r["captures_in_window"] == 3
    assert r["window_end"] == "2022-11-29" and r["emails_masked"] == 2 and "[email]" in r["text"]
    assert fake.requests == 2                    # excluded and bad rows send no request
    # restart: nothing left to do
    counts2, recs2, fake2 = run_cli(tmp_path, rows, ["--before", "2022-11-30"], responses)
    assert counts2 == {} and fake2.requests == 0 and len(recs2) == 3


def test_cli_per_row_dates_and_no_capture(tmp_path):
    responses = {"cdx/search/cdx": (200, {}, b"[]")}
    rows = [{"id": "a", "url": "example.com", "start": "2023-07-01", "end": "2024-06-30"}]
    counts, recs, fake = run_cli(tmp_path, rows, [], responses)
    assert counts == {"no_capture": 1}
    assert recs[0]["window_start"] == "2023-07-01" and recs[0]["rule"] == "latest"
    assert "from=20230701" in fake.urls[0] and "to=20240630" in fake.urls[0]


def test_cli_needs_columns(tmp_path):
    inp = tmp_path / "in.csv"
    inp.write_text("name,site\na,b.com\n")
    with pytest.raises(SystemExit):
        cli.main([str(inp), str(tmp_path / "o.jsonl"), "--before", "2022-11-30"], client=FakeClient({}))
