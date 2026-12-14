# wayback-homepages

Fetch what a list of companies said on their homepages at a chosen date, from the Internet Archive's Wayback
Machine, as clean text with the capture date and link for every page.

Researchers often need a firm's own words from *before* an event: what startups claimed before ChatGPT's release,
how firms described themselves before a regulation, a merger or a funding round. Current websites cannot show this,
and the Wayback Machine has no bulk export. This tool takes a CSV of firms and a date rule, finds one capture per
firm in the Wayback CDX index, downloads the archived page as it was served, and writes one JSON line per firm.

It grew out of code written for a study of AI startups' homepages (Kwon, *AI Moats? Proprietary AI and Durability
of Startup Advantage*, 2026), which coded each firm's latest homepage before November 30, 2022 for claims to build
its own AI models.

## Install

```bash
pip install git+https://github.com/hana-kwon/wayback-homepages
# or, from a clone: pip install -e .
```

Python 3.9 or later; no other dependencies.

## Use

```bash
# latest homepage strictly before ChatGPT's release
wayback-homepages firms.csv pre.jsonl --before 2022-11-30

# latest homepage in a window
wayback-homepages firms.csv post.jsonl --between 2023-07-01 2024-06-30

# homepage closest to a date, within 180 days either side
wayback-homepages firms.csv dec2021.jsonl --nearest 2021-12-31 --window-days 180
```

The input CSV needs `id` and `url` (or `domain`) columns. To give each firm its own date, add a `before`,
`nearest`, or `start` and `end` column; a value in the CSV overrides the command-line option for that row.

```csv
id,url,before
acme,acme.ai,2022-11-30
beta,https://www.beta.com/,2021-06-15
```

The output is appended to and never overwritten; if a run stops, run the same command again and it continues with
the firms not yet in the file. Try `--limit 5` first.

### Output (one JSON object per input row)

```json
{"id": "acme", "input": "acme.ai", "target": "acme.ai",
 "window_start": "1996-01-01", "window_end": "2022-11-29", "rule": "latest", "captures_in_window": 41,
 "capture_timestamp": "20221127014348", "archived_url": "https://web.archive.org/web/20221127014348/https://acme.ai/",
 "original_url": "https://acme.ai/", "title": "Acme - ...", "meta_description": "...", "lang": "en",
 "text": "Acme ...\nWe build ...", "n_chars": 5321, "text_sha256": "...", "status": "ok",
 "tool": "wayback-homepages 0.1.0", "retrieved_utc": "2026-12-14T05:00:00+00:00"}
```

`status` is one of `ok`, `thin` (fewer than `--min-chars` characters of text, often a page built by JavaScript),
`no_capture`, `bad_url`, `excluded`, `cdx_error`, `fetch_error` or `redirect_outside_archive`. Every row of the
input appears in the output, so coverage can be reported.

### Options

| Option | Default | Effect |
|---|---|---|
| `--delay` | 1.5 | seconds between requests; HTTP 429 and 5xx responses are retried with backoff and `Retry-After` is honoured |
| `--mask-emails` | off | replace e-mail addresses in the text with `[email]` (the hash of the unmasked text is kept in `text_sha256`) |
| `--drop-nav` | off | drop `<nav>` and `<footer>` blocks |
| `--exclude FILE` | none | skip domains matching any line of FILE (for example adult or gambling keywords) before any request |
| `--max-chars` | 50000 | truncate long pages (`truncated: true` is recorded) |
| `--since` | 1996-01-01 | with `--before`, ignore older captures |
| `--earliest` | off | with `--between`, take the earliest capture in the window |

## How it works

1. The address is normalized (`https://www.Acme.ai/` becomes `acme.ai`) and the CDX index is queried for HTML
   captures with HTTP status 200 in the date window. CDX date bounds are inclusive, so `--before 2022-11-30` searches
   up to the end of November 29.
2. One capture is chosen by the rule: latest, earliest, or nearest to the date.
3. The page is downloaded from `https://web.archive.org/web/<timestamp>id_/<url>`, which returns the archived bytes
   without the Wayback toolbar or rewritten links. Redirects that would leave web.archive.org are refused, so the
   live site is never read by accident.
4. Text is taken from the HTML with the standard library: title, meta description, and body text with one line per
   block; scripts, styles and SVG are dropped. The character set comes from the HTTP header, then `<meta charset>`,
   then UTF-8.

## Python

```python
from wayback_homepages import Client, find_capture, extract
from wayback_homepages.text import decode_html

client = Client(delay=1.5)
cap, n = find_capture(client, "acme.ai", end="2022-11-29", rule="latest")
status, headers, body = client.get(cap.raw_url)
page = extract(decode_html(body))
print(cap.timestamp, page["title"], page["text"][:500])
```

## Limits

- Coverage depends on the Wayback Machine: small or new firms may have no capture in a window, and captures can be
  months apart. Report `captures_in_window` and the share with `status == "ok"`.
- Pages that render their content with JavaScript leave little text in the archived HTML (`thin`).
- The tool reads one page per firm (the homepage, or the path you give). It does not crawl.
- Respect the Internet Archive's terms of use and keep the request rate low. For very large lists, contact the
  Internet Archive about bulk access.

## Tests

```bash
pip install -e ".[test]" && pytest
```

The tests run offline with a fake client.

## Licence

MIT.
