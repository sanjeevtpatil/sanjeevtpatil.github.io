#!/usr/bin/env python3
"""Keep the Google Scholar figures on the site in step with the profile.

Run daily by .github/workflows/doi-watch.yml after doi_watch.py. Reads the
public profile page once and updates:
  publications.html  citations / h-index / i10-index block, "cited N x" pill
                     of every paper it can match by title, and their dates
  index.html         the citations / h-index / i10-index tile
The site changes when a number changes, or, with unchanged numbers, once the
"as of" date is a week old. Standard library only.

Google Scholar refuses GitHub's servers, so the figures are read through
SerpApi when the repository has a SERPAPI_KEY secret; without one the script
tries Scholar directly and only warns when that is refused.

Exit status 0 when the site is current or was updated, or when Scholar could
not be read today; 1 when the page no longer has the expected shape, or when
(with a SerpApi key) Scholar has not been readable for three weeks, so that
GitHub reports it.
"""
import argparse
import datetime
import difflib
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from doi_watch import IST, norm, read, stamp, write  # noqa: E402

AUTHOR_ID = "W6-CSSYAAAAJ"
PROFILE = f"https://scholar.google.com/citations?user={AUTHOR_ID}&hl=en"
SERPAPI = "https://serpapi.com/search.json"
UA = "Mozilla/5.0 (compatible; scholar-sync/1.0; +https://sanjeevtpatil.github.io/)"
STALE_DAYS = 7      # refresh the "as of" date this often even without changes
ALARM_DAYS = 21     # fail the run if Scholar has been unreadable this long


class ShapeError(Exception):
    pass


class ProfileParser(HTMLParser):
    """Collect the summary table numbers and (title, citations) per article."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stats, self.rows = [], []
        self._field, self._buf = None, []

    def handle_starttag(self, tag, attrs):
        cls = (dict(attrs).get("class") or "").split()
        if tag == "td" and "gsc_rsb_std" in cls:
            self._field = "stat"
        elif tag == "a" and "gsc_a_at" in cls:
            self._field = "title"
        elif tag == "a" and "gsc_a_ac" in cls:
            self._field = "cites"
        else:
            return
        self._buf = []

    def handle_data(self, data):
        if self._field:
            self._buf.append(data)

    def handle_endtag(self, tag):
        if not self._field or tag not in ("td", "a"):
            return
        text = "".join(self._buf).strip()
        if self._field == "stat":
            self.stats.append(text)
        elif self._field == "title":
            self.rows.append([text, 0])
        elif self._field == "cites" and self.rows:
            self.rows[-1][1] = int(text) if text.isdigit() else 0
        self._field = None


def fetch_profile():
    last = None
    for attempt in range(2):
        try:
            req = urllib.request.Request(PROFILE, headers={"User-Agent": UA, "Accept-Language": "en"})
            with urllib.request.urlopen(req, timeout=60) as r:
                page = r.read().decode("utf-8", "replace")
                title = re.search(r"<title>(.*?)</title>", page, re.S | re.I)
                print(f"Scholar answered {r.status} from {r.geturl()}: {len(page)} bytes, "
                      f"title {title.group(1).strip()[:80] if title else '(none)'!r}, "
                      f"{page.count('gsc_rsb_std')} stat cells, {page.count('gsc_a_tr')} article rows")
                return page
        except urllib.error.HTTPError as e:
            last = e
            print(f"Scholar answered {e.code} from {e.geturl()}")
            time.sleep(30)
        except (urllib.error.URLError, TimeoutError) as e:
            last = e
            time.sleep(30)
    raise ConnectionError(str(last))


def fetch_serpapi(key):
    """Same figures through SerpApi, which reads Scholar on our behalf.

    Google Scholar refuses requests from GitHub's servers (HTTP 403), so with
    a SERPAPI_KEY secret the job asks SerpApi instead (free plan: 250 lookups a
    month; this job uses one a day). The key never appears in the log.
    """
    query = urllib.parse.urlencode({"engine": "google_scholar_author", "author_id": AUTHOR_ID,
                                    "hl": "en", "num": 100, "api_key": key})
    try:
        req = urllib.request.Request(f"{SERPAPI}?{query}", headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=90) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        raise ConnectionError(f"SerpApi answered {e.code}") from None
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        raise ConnectionError(f"SerpApi not reachable ({type(e).__name__})") from None
    if data.get("error"):
        raise ConnectionError(f"SerpApi: {str(data['error'])[:200]}")
    table = {}
    for row in (data.get("cited_by") or {}).get("table", []):
        for k, v in row.items():
            table[k] = (v or {}).get("all")
    rows = []
    for art in data.get("articles", []):
        value = (art.get("cited_by") or {}).get("value")
        rows.append([art.get("title", ""), int(value) if str(value).isdigit() else 0])
    if not all(isinstance(table.get(k), int) for k in ("citations", "h_index", "i10_index")) or not rows:
        return None
    print(f"SerpApi answered: {len(rows)} articles")
    return {"citations": table["citations"], "h": table["h_index"], "i10": table["i10_index"], "rows": rows}


def parse_profile(page):
    p = ProfileParser()
    p.feed(page)
    nums = [int(s) for s in p.stats if s.isdigit()]
    if len(p.stats) != 6 or len(nums) != 6 or not p.rows:
        return None
    # Table rows: citations, h-index, i10-index; columns: all, since year.
    return {"citations": nums[0], "h": nums[2], "i10": nums[4], "rows": p.rows}


def site_entries(pubs):
    """Yield (match, id, title) for each journal and conference entry."""
    for m in re.finditer(r'<li><span class="n">([JC]\d+)</span>.*?</div></li>', pubs, re.S):
        t = re.search(r'<div class="pub-title">(.*?)</div>', m.group(0), re.S)
        title = re.sub(r'<span class="pill">.*?</span>', "", t.group(1)) if t else ""
        yield m, m.group(1), html.unescape(re.sub(r"<[^>]+>", "", title)).strip()


def match_counts(pubs, rows):
    counts = {}
    for _, pid, title in site_entries(pubs):
        want, best, best_ratio = norm(title), None, 0.0
        for row_title, cites in rows:
            ratio = difflib.SequenceMatcher(None, want, norm(row_title)).ratio()
            if ratio >= 0.85 and (ratio > best_ratio or (ratio == best_ratio and cites > (best or 0))):
                best, best_ratio = cites, ratio
        if best is not None:
            counts[pid] = best
    return counts


PILL = '<span class="pill cite" title="Google Scholar citations, {d}">cited {n}×</span>'
PILL_RE = re.compile(r'<span class="pill cite" title="Google Scholar citations, [^"]*">cited (\d+)×</span>')


def current_numbers(pubs):
    m = re.search(r'<div class="metrics" aria-label="Google Scholar metrics"><div><b>(\d+)</b><span>Citations</span></div>'
                  r'<div><b>(\d+)</b><span>h-index</span></div><div><b>(\d+)</b><span>i10-index</span></div>'
                  r'<small>Google Scholar, <time datetime="([0-9-]+)">', pubs)
    if not m:
        raise ShapeError("publications.html: Google Scholar metrics block not found")
    pills = {}
    for entry, pid, _ in site_entries(pubs):
        pm = PILL_RE.search(entry.group(0))
        pills[pid] = int(pm.group(1)) if pm else 0
    return {"citations": int(m.group(1)), "h": int(m.group(2)), "i10": int(m.group(3)),
            "date": datetime.date.fromisoformat(m.group(4)), "pills": pills}


def rewrite_pubs(pubs, data, counts, today):
    iso, label = today.isoformat(), f"{today.day} {today.strftime('%b')} {today.year}"
    pubs, n = re.subn(
        r'(<div class="metrics" aria-label="Google Scholar metrics">).*?(</div>\s*<div class="jump">)',
        lambda m: (f'{m.group(1)}<div><b>{data["citations"]}</b><span>Citations</span></div>'
                   f'<div><b>{data["h"]}</b><span>h-index</span></div>'
                   f'<div><b>{data["i10"]}</b><span>i10-index</span></div>'
                   f'<small>Google Scholar, <time datetime="{iso}">{label}</time></small>{m.group(2)}'),
        pubs, count=1, flags=re.S)
    if n != 1:
        raise ShapeError("publications.html: could not rewrite the metrics block")
    out, pos = [], 0
    for entry, pid, _ in site_entries(pubs):
        block, cites = entry.group(0), counts.get(pid)
        if cites is not None:
            pill = PILL.format(d=label, n=cites)
            if PILL_RE.search(block):
                block = PILL_RE.sub(pill if cites else "", block, count=1)
            elif cites:
                if '<div class="tags">' in block:
                    block = re.sub(r'(<div class="tags">.*?)(</div>)', lambda m: m.group(1) + pill + m.group(2),
                                   block, count=1, flags=re.S)
                else:
                    block = re.sub(r'(<div class="pub-meta">.*?</div>)',
                                   lambda m: f'{m.group(1)}\n          <div class="tags">{pill}</div>',
                                   block, count=1, flags=re.S)
        else:
            block = PILL_RE.sub(lambda m: PILL.format(d=label, n=m.group(1)), block)
        out.append(pubs[pos:entry.start()] + block)
        pos = entry.end()
    return "".join(out) + pubs[pos:]


def rewrite_home(home, data, today):
    iso, label = today.isoformat(), f"{today.day} {today.strftime('%b')} {today.year}"
    home, n = re.subn(
        r'<div class="stat"><b>\d+</b><span>citations on (<a href="[^"]*">Google Scholar</a>), '
        r'<span class="nw">h-index \d+</span>, <span class="nw">i10-index \d+</span> \(<time datetime="[0-9-]+">[^<]*</time>\)</span></div>',
        lambda m: (f'<div class="stat"><b>{data["citations"]}</b><span>citations on {m.group(1)}, '
                   f'<span class="nw">h-index {data["h"]}</span>, <span class="nw">i10-index {data["i10"]}</span> '
                   f'(<time datetime="{iso}">{label}</time>)</span></div>'),
        home, count=1)
    if n != 1:
        raise ShapeError("index.html: Google Scholar stat tile not found")
    return home


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--message-file", help="append a line here when the site changed")
    ap.add_argument("--page", help="read the profile from this saved HTML file (testing)")
    ap.add_argument("--today", help="override today's date, YYYY-MM-DD (testing)")
    args = ap.parse_args()
    today = (datetime.date.fromisoformat(args.today) if args.today
             else datetime.datetime.now(IST).date())

    pubs = read("publications.html")
    try:
        now = current_numbers(pubs)
    except ShapeError as e:
        print(f"::error::{e}")
        return 1
    age = (today - now["date"]).days

    key = os.environ.get("SERPAPI_KEY", "").strip()
    try:
        if args.page:
            data = parse_profile(open(args.page, encoding="utf-8").read())
        elif key:
            data = fetch_serpapi(key)
        else:
            data = parse_profile(fetch_profile())
        why = "the answer did not contain the profile figures" if not data else ""
    except (ConnectionError, OSError) as e:
        data, why = None, f"not reachable ({e})"
    if not data:
        msg = f"Google Scholar: {why}; site figures are from {now['date']} ({age} days old)"
        if not key and not args.page:
            print(f"::warning::{msg}. Scholar refuses GitHub's servers; add a SERPAPI_KEY secret to read it through SerpApi.")
            return 0
        if age >= ALARM_DAYS:
            print(f"::error::{msg}")
            return 1
        print(f"::warning::{msg}")
        return 0

    counts = match_counts(pubs, data["rows"])
    with_pill = [pid for pid, n in now["pills"].items() if n]
    matched = [pid for pid in with_pill if pid in counts]
    if with_pill and len(matched) < 0.75 * len(with_pill):
        print(f"::error::Google Scholar: only {len(matched)} of {len(with_pill)} cited papers matched by title")
        return 1
    if data["citations"] < 0.8 * now["citations"]:
        print(f"::warning::Google Scholar shows {data['citations']} citations against {now['citations']} on the site; "
              "left unchanged in case Scholar is mid-update")
        return 0

    changes = []
    for key, name in (("citations", "citations"), ("h", "h-index"), ("i10", "i10-index")):
        if data[key] != now[key]:
            changes.append(f"{name} {now[key]} -> {data[key]}")
    for pid, n in sorted(counts.items(), key=lambda kv: (kv[0][0], -int(kv[0][1:]))):
        if n != now["pills"].get(pid, 0):
            changes.append(f"{pid} cited {now['pills'].get(pid, 0)} -> {n}")
    unmatched = [t for t, n in data["rows"] if n and not any(
        difflib.SequenceMatcher(None, norm(t), norm(title)).ratio() >= 0.85 for _, _, title in site_entries(pubs))]
    print(f"Google Scholar: {data['citations']} citations, h-index {data['h']}, i10-index {data['i10']}; "
          f"{len(counts)} papers matched")
    for t in unmatched:
        print(f"  cited on Scholar but not on the site: {t}")
    top = max(data["rows"], key=lambda r: r[1])
    if norm(top[0]) and "nitrogen dioxide sensing" not in norm(top[0]):
        print(f"::notice::Most cited paper on Scholar is now '{top[0]}'; index.html still calls the ACS Omega paper the most cited")

    if not changes and age < STALE_DAYS:
        print("No change.")
        return 0

    write("publications.html", rewrite_pubs(pubs, data, counts, today))
    write("index.html", rewrite_home(read("index.html"), data, today))
    stamp(["index.html", "publications.html"], today.isoformat())
    note = "Google Scholar: " + ("; ".join(changes) if changes else f"no change, date refreshed to {today}")
    print(note)
    if args.message_file:
        with open(args.message_file, "a", encoding="utf-8") as f:
            f.write(note + "\n")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(f"- {note}\n")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ShapeError as e:
        print(f"::error::{e}")
        sys.exit(1)
