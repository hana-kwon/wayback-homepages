"""Command line: a list of companies (or any sites) in, one archived homepage per row out, as JSON lines.

  wayback-homepages firms.csv out.jsonl --before 2022-11-30
  wayback-homepages firms.csv out.jsonl --between 2023-07-01 2024-06-30
  wayback-homepages firms.csv out.jsonl --nearest 2021-12-31 --window-days 180

The input CSV needs an `id` column and a `url` (or `domain`) column. Columns `before`, `start`/`end` or `nearest`
in the CSV override the command-line date for that row, so each firm can have its own date (for example its
founding date or an event date). The run can be stopped and restarted: rows whose id is already in the output
file are skipped.
"""
import argparse
import csv
import hashlib
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import __version__
from .captures import find_capture, normalize_target
from .http import Client, LeftArchive
from .text import decode_html, extract, mask_emails


def parse_args(argv=None):
    ap = argparse.ArgumentParser(prog="wayback-homepages", description=__doc__.split("\n\n")[0])
    ap.add_argument("input", help="CSV with columns id and url (or domain)")
    ap.add_argument("output", help="JSON lines file; appended to, never overwritten")
    when = ap.add_mutually_exclusive_group()
    when.add_argument("--before", metavar="DATE", help="latest capture strictly before DATE (YYYY-MM-DD)")
    when.add_argument("--between", nargs=2, metavar=("START", "END"), help="latest capture from START to END, inclusive")
    when.add_argument("--nearest", metavar="DATE", help="capture closest to DATE, within --window-days")
    ap.add_argument("--earliest", action="store_true", help="with --between: earliest instead of latest capture")
    ap.add_argument("--since", metavar="DATE", default="1996-01-01", help="with --before: ignore captures before DATE")
    ap.add_argument("--window-days", type=int, default=365, help="with --nearest: search this many days either side")
    ap.add_argument("--delay", type=float, default=1.5, help="seconds between requests (default 1.5; please be polite)")
    ap.add_argument("--max-chars", type=int, default=50000, help="truncate page text to this length (0 = no limit)")
    ap.add_argument("--mask-emails", action="store_true", help="replace e-mail addresses in the text with [email]")
    ap.add_argument("--drop-nav", action="store_true", help="drop <nav> and <footer> blocks")
    ap.add_argument("--min-chars", type=int, default=200, help="flag pages with less text than this as 'thin'")
    ap.add_argument("--exclude", metavar="FILE", help="text file of domains or substrings to skip without any request")
    ap.add_argument("--user-agent", help="User-Agent header (default names this tool)")
    ap.add_argument("--limit", type=int, help="stop after this many new rows (for a trial run)")
    return ap.parse_args(argv)


def window(row, a):
    """-> (start, end, rule, target) for one row; per-row CSV columns override command-line options."""
    if row.get("start") and row.get("end"):
        return row["start"], row["end"], "earliest" if a.earliest else "latest", None
    if row.get("before"):
        return a.since, _day_before(row["before"]), "latest", None
    if row.get("nearest"):
        t = date.fromisoformat(row["nearest"])
        return t - timedelta(days=a.window_days), t + timedelta(days=a.window_days), "nearest", row["nearest"]
    if a.between:
        return a.between[0], a.between[1], "earliest" if a.earliest else "latest", None
    if a.before:
        return a.since, _day_before(a.before), "latest", None
    if a.nearest:
        t = date.fromisoformat(a.nearest)
        return t - timedelta(days=a.window_days), t + timedelta(days=a.window_days), "nearest", a.nearest
    raise SystemExit("give --before, --between or --nearest, or before / start,end / nearest columns in the CSV")


def _day_before(d):
    # CDX "to" is inclusive; "before 2022-11-30" means captures up to 2022-11-29 23:59:59
    return date.fromisoformat(d) - timedelta(days=1)


def excluded(target, patterns):
    return any(p == target or p in target for p in patterns)


def done_ids(path):
    ids = set()
    if Path(path).exists():
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    ids.add(str(json.loads(line)["id"]))
                except (ValueError, KeyError):
                    continue
    return ids


def process(row, a, client, patterns):
    rid = str(row["id"])
    src = row.get("url") or row.get("domain") or ""
    rec = {"id": rid, "input": src, "tool": f"wayback-homepages {__version__}",
           "retrieved_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    try:
        target = normalize_target(src)
    except ValueError as e:
        return {**rec, "status": "bad_url", "error": str(e)}
    rec["target"] = target
    if excluded(target, patterns):
        return {**rec, "status": "excluded"}
    start, end, rule, tgt = window(row, a)
    rec.update(window_start=str(start), window_end=str(end), rule=rule)
    try:
        cap, n = find_capture(client, target, start, end, rule, tgt)
    except Exception as e:  # network or index errors are recorded, not fatal
        return {**rec, "status": "cdx_error", "error": f"{type(e).__name__}: {e}"}
    rec["captures_in_window"] = n
    if cap is None:
        return {**rec, "status": "no_capture"}
    rec.update(capture_timestamp=cap.timestamp, archived_url=cap.view_url, original_url=cap.original)
    try:
        status, headers, body = client.get(cap.raw_url)
    except LeftArchive as e:
        return {**rec, "status": "redirect_outside_archive", "error": str(e)}
    except Exception as e:
        return {**rec, "status": "fetch_error", "error": f"{type(e).__name__}: {e}"}
    if status != 200:
        return {**rec, "status": "fetch_error", "error": f"HTTP {status}"}
    ctype = headers.get("Content-Type", "")
    charset = ctype.split("charset=")[-1].strip() if "charset=" in ctype else None
    page = extract(decode_html(body, charset), drop_nav=a.drop_nav)
    text = page["text"]
    rec["text_sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if a.mask_emails:
        text, n_mask = mask_emails(text)
        rec["emails_masked"] = n_mask
        page["title"], _ = mask_emails(page["title"])
        page["meta_description"], _ = mask_emails(page["meta_description"])
    rec["n_chars"] = len(text)
    if a.max_chars and len(text) > a.max_chars:
        text, rec["truncated"] = text[: a.max_chars], True
    rec.update(title=page["title"], meta_description=page["meta_description"], lang=page["lang"], text=text,
               status="ok" if rec["n_chars"] >= a.min_chars else "thin")
    return rec


def main(argv=None, client=None):
    a = parse_args(argv)
    rows = list(csv.DictReader(open(a.input, newline="", encoding="utf-8-sig")))
    if not rows or "id" not in rows[0] or not ({"url", "domain"} & set(rows[0])):
        raise SystemExit("input CSV needs an 'id' column and a 'url' or 'domain' column")
    ids = [str(r["id"]) for r in rows]
    if len(ids) != len(set(ids)):
        raise SystemExit("ids in the input CSV must be unique")
    patterns = []
    if a.exclude:
        patterns = [l.strip().lower() for l in open(a.exclude, encoding="utf-8") if l.strip() and not l.startswith("#")]
    seen = done_ids(a.output)
    client = client or Client(delay=a.delay, **({"user_agent": a.user_agent} if a.user_agent else {}))
    todo = [r for r in rows if str(r["id"]) not in seen]
    if a.limit:
        todo = todo[: a.limit]
    print(f"{len(rows)} rows, {len(seen & set(ids))} already in {a.output}, {len(todo)} to fetch", file=sys.stderr)
    counts = {}
    with open(a.output, "a", encoding="utf-8") as out:
        for i, r in enumerate(todo, 1):
            rec = process(r, a, client, patterns)
            out.write(json.dumps(rec, ensure_ascii=False) + "\n")
            out.flush()
            counts[rec["status"]] = counts.get(rec["status"], 0) + 1
            print(f"[{i}/{len(todo)}] {rec['id']} {rec.get('target', '')} {rec['status']} {rec.get('capture_timestamp', '')}", file=sys.stderr)
    print("summary:", json.dumps(counts), f"({client.requests} requests)", file=sys.stderr)
    return counts


if __name__ == "__main__":
    main()
