#!/usr/bin/env python3
"""Fill in DOIs, volumes and pages of papers on the site once Crossref has them.

Run daily by .github/workflows/doi-watch.yml. For each paper in
.github/doi-watch.json that is not yet final it asks Crossref:
  accepted -> once the DOI exists: DOI link, "(year), online Month year"
  online   -> once volume and pages exist: "vol(issue), pages (year)"
and edits publications.html (entry and structured data), index.html (news
link) and sitemap.xml to match. Standard library only.

Exit status: 0 when nothing needed doing or the edits were made, 1 when the
site's HTML no longer has the expected shape (so GitHub reports a failed run).
A Crossref outage is reported but is not a failure; tomorrow's run retries.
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

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WATCH = os.path.join(ROOT, ".github", "doi-watch.json")
SITE = "https://sanjeevtpatil.github.io/"
UA = "sanjeevtpatil.github.io doi-watch/1.0 (+https://sanjeevtpatil.github.io/)"
API = "https://api.crossref.org/works"
SELECT = ("DOI,title,author,container-title,volume,issue,page,article-number,"
          "published-print,published-online,published,issued,created")
MONTHS = ["January", "February", "March", "April", "May", "June", "July",
          "August", "September", "October", "November", "December"]
IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


class ShapeError(Exception):
    """The HTML no longer looks the way this script expects."""


# ---------------------------------------------------------------- Crossref

def http_json(url):
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if 400 <= e.code < 500 and e.code != 429:
                raise RuntimeError(f"Crossref refused the request ({e.code}): {url}")
            last = e
        except (urllib.error.URLError, TimeoutError, ValueError) as e:
            last = e
        time.sleep(15 * (attempt + 1))
    raise ConnectionError(f"{url}: {last}")


def norm(text):
    text = html.unescape(re.sub(r"<[^>]+>", "", text or ""))
    text = re.sub(r"[^0-9a-z]+", " ", text.casefold())
    return " ".join(text.split())


def by_doi(doi):
    data = http_json(f"{API}/{urllib.parse.quote(doi)}")
    return data["message"] if data else None


def search(paper):
    """Find the paper's record by title, journal ISSN and creation date."""
    filters = [f"issn:{i}" for i in paper["issn"]]
    filters.append(f"from-created-date:{paper['since']}")
    query = urllib.parse.urlencode({
        "query.bibliographic": paper["title"],
        "filter": ",".join(filters),
        "rows": 20,
        "select": SELECT,
    })
    data = http_json(f"{API}?{query}")
    want = norm(paper["title"])
    best, best_ratio = None, 0.0
    for item in (data or {}).get("message", {}).get("items", []):
        title = norm((item.get("title") or [""])[0])
        ratio = difflib.SequenceMatcher(None, want, title).ratio()
        authors = {norm(a.get("family", "")) for a in item.get("author", [])}
        if ratio >= 0.85 and "patil" in authors and ratio > best_ratio:
            best, best_ratio = item, ratio
    return best


def date_parts(rec, *keys):
    for key in keys:
        parts = (rec.get(key) or {}).get("date-parts") or [[]]
        if parts[0] and parts[0][0]:
            p = parts[0]
            return p[0], (p[1] if len(p) > 1 else None)
    return None, None


def pages_of(rec):
    pages = rec.get("page") or rec.get("article-number") or ""
    return pages.replace("--", "-").replace("-", "–").strip()


# ------------------------------------------------------------------- edits

def read(name):
    with open(os.path.join(ROOT, name), encoding="utf-8") as f:
        return f.read()


def write(name, text):
    with open(os.path.join(ROOT, name), "w", encoding="utf-8") as f:
        f.write(text)


def entry_span(text, pid):
    m = re.search(r'<li><span class="n">%s</span>.*?</div></li>' % re.escape(pid), text, re.S)
    if not m:
        raise ShapeError(f"publications.html has no entry {pid}")
    return m


def edit_entry(text, paper, meta_tail, doi):
    m = entry_span(text, paper["id"])
    block = m.group(0)
    # Status pill in the title goes once the paper is online.
    block = block.replace(' <span class="pill">in press</span></div>', "</div>", 1)
    meta = re.search(r'<div class="pub-meta">(.*?)</div>', block, re.S)
    if not meta or "<i>" not in meta.group(1):
        raise ShapeError(f"{paper['id']} has no pub-meta line with the journal in <i>")
    authors = meta.group(1).split("<i>", 1)[0]
    new_meta = f'<div class="pub-meta">{authors}<i>{paper["journal"]}</i>{meta_tail}</div>'
    block = block[:meta.start()] + new_meta + block[meta.end():]
    if 'class="doi"' not in block:
        link = f'<a class="doi" href="https://doi.org/{doi}">doi:{doi}</a>'
        block = block[:-len("</div></li>")] + f"\n          {link}</div></li>"
    return text[:m.start()] + block + text[m.end():]


def edit_jsonld(text, paper, doi, year):
    m = re.search(r'(<script type="application/ld\+json">)(.*?)(</script>)', text, re.S)
    if not m:
        raise ShapeError("publications.html has no structured data block")
    data = json.loads(m.group(2))
    for node in data.get("@graph", []):
        for i, art in enumerate(node.get("hasPart", [])):
            if art.get("headline") == paper["title"]:
                node["hasPart"][i] = {
                    "@type": "ScholarlyArticle",
                    "headline": art["headline"],
                    "name": art.get("name", art["headline"]),
                    "datePublished": str(year),
                    "author": art["author"],
                    "isPartOf": art["isPartOf"],
                    "sameAs": f"https://doi.org/{doi}",
                    "identifier": {"@type": "PropertyValue", "propertyID": "DOI", "value": doi},
                }
                blob = json.dumps(data, ensure_ascii=False)
                return text[:m.start(2)] + blob + text[m.end(2):]
    raise ShapeError(f"structured data has no article titled {paper['title']!r}")


def stamp(files, today):
    """Update dateModified in each changed page and its sitemap lastmod."""
    for name in files:
        text = read(name)
        text = re.sub(r'"dateModified": "[^"]*"', f'"dateModified": "{today}T00:00:00+05:30"', text)
        write(name, text)
    sitemap = read("sitemap.xml")
    for name in files:
        loc = SITE + ("" if name == "index.html" else name)
        sitemap = re.sub(r"(<loc>%s</loc><lastmod>)[^<]*(</lastmod>)" % re.escape(loc),
                         r"\g<1>%s\g<2>" % today, sitemap)
    write("sitemap.xml", sitemap)


def apply(paper, rec, changed):
    """Bring the site up to date with Crossref's record; return a note or None."""
    doi = rec["DOI"].lower()
    volume, pages = (rec.get("volume") or "").strip(), pages_of(rec)
    final = bool(volume and pages)
    if paper["state"] == "online" and not final:
        return None
    if final:
        year, _ = date_parts(rec, "published-print", "issued", "published", "published-online", "created")
        issue = (rec.get("issue") or "").strip()
        tail = f" {volume}{f'({issue})' if issue else ''}, {pages} ({year})"
        note = f"{paper['id']}: {paper['journal']} {volume}{f'({issue})' if issue else ''}, {pages} ({year}), doi:{doi}"
    else:
        year, month = date_parts(rec, "published-online", "created", "issued", "published")
        when = f"{MONTHS[month - 1]} {year}" if month else str(year)
        tail = f" ({year}), online {when}"
        note = f"{paper['id']}: DOI assigned, doi:{doi}"

    pubs = read("publications.html")
    pubs = edit_entry(pubs, paper, tail, doi)
    pubs = edit_jsonld(pubs, paper, doi, year)
    write("publications.html", pubs)
    changed.add("publications.html")

    home = read("index.html")
    old = f'<a class="ref" href="publications.html#journals">{paper["journal"]}</a>'
    if old in home:
        write("index.html", home.replace(old, f'<a class="ref" href="https://doi.org/{doi}">{paper["journal"]}</a>'))
        changed.add("index.html")

    got = norm((rec.get("title") or [""])[0])
    if got and got != norm(paper["title"]):
        note += f" (Crossref title differs: {html.unescape(re.sub(r'<[^>]+>', '', rec['title'][0]))})"
    paper["doi"] = doi
    paper["state"] = "final" if final else "online"
    return note


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--message-file", help="write a commit message here when the site changed")
    args = ap.parse_args()

    with open(WATCH, encoding="utf-8") as f:
        watch = json.load(f)
    today = datetime.datetime.now(IST).date().isoformat()
    changed, notes = set(), []

    pending = [p for p in watch["papers"] if p["state"] != "final"]
    if not pending:
        print("Nothing to watch: every paper in .github/doi-watch.json has its volume and pages.")

    # Canary: the title search, which finds new DOIs, must find a paper whose
    # DOI is already known; otherwise a silent change at Crossref would leave
    # an accepted paper waiting forever.
    known = [p for p in watch["papers"] if p.get("doi")]
    if known and any(p["state"] == "accepted" for p in pending):
        try:
            hit = search(known[0])
        except ConnectionError as e:
            hit = None
            print(f"Search check skipped, Crossref not reachable ({e})")
        else:
            if not hit or hit["DOI"].lower() != known[0]["doi"].lower():
                print(f"::error::Crossref title search did not find {known[0]['id']} ({known[0]['doi']})")
                return 1
            print(f"Search check: found {known[0]['id']} by title")

    for paper in pending:
        try:
            rec = by_doi(paper["doi"]) if paper.get("doi") else search(paper)
        except ConnectionError as e:
            print(f"{paper['id']}: Crossref not reachable, will retry tomorrow ({e})")
            continue
        if not rec:
            print(f"{paper['id']}: no DOI on Crossref yet")
            continue
        try:
            note = apply(paper, rec, changed)
        except ShapeError as e:
            print(f"::error::{e}")
            return 1
        print(note or f"{paper['id']}: doi:{paper['doi']}, volume and pages not assigned yet")
        if note:
            notes.append(note)

    if not changed:
        return 0
    stamp(sorted(changed), today)
    with open(WATCH, "w", encoding="utf-8") as f:
        json.dump(watch, f, ensure_ascii=False, indent=2)
        f.write("\n")
    if args.message_file:
        with open(args.message_file, "w", encoding="utf-8") as f:
            f.write("Publications: update from Crossref\n\n" + "\n".join(notes) + "\n")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("\n".join(f"- {n}" for n in notes) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
