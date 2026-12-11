#!/usr/bin/env python3
"""Maintain the digest site: keep the newest digests, link them together, and
make index.html mirror the latest one.

Every page - the index and each digest - carries the same strip of day links,
so any day is one click from any other. Only about a week of digests is kept,
so the strip is simply rewritten into each of them on every run: it stays
current without any JavaScript.

Usage:
    python3 build_index.py --repo /path/to/archive-repo [--keep-days 7]

Scans <repo>/digests/ for hn-digest-YYYY-MM-DD.html and deletes those dated
outside the --keep-days window that ends at the newest digest (0 keeps
everything; the newest is never deleted, so the site can't go empty after a run
of failed days). Then rewrites the day strip in the rest and writes
<repo>/index.html. Stdlib only.
"""

import argparse
import datetime
import re
from pathlib import Path

# The strip carries its own styles (built on the digest's colour variables), so
# it drops into a digest written from any version of the template.
NAV_START, NAV_END = "<!--days-nav-->", "<!--/days-nav-->"
NAV_STYLE = """<style>
  .days { display: flex; flex-wrap: wrap; gap: 5px; margin: 0 0 10px; }
  .days a {
    display: flex; flex-direction: column; align-items: center; min-width: 42px;
    padding: 3px 6px; border: 1px solid var(--border); border-radius: 6px;
    background: var(--card); color: var(--muted); text-decoration: none; line-height: 1.2;
  }
  .days a small { font-size: 10px; text-transform: uppercase; letter-spacing: .04em; }
  .days a b { font-size: 14px; color: var(--text); }
  .days a:hover { border-color: var(--accent); }
  .days a[aria-current="page"] { border-color: var(--accent); background: var(--badge-bg); }
  .days a[aria-current="page"] b, .days a[aria-current="page"] small { color: var(--badge-text); }
</style>"""

INDEX_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Hacker News Daily Digest</title>
<style>
{{DIGEST_STYLE}}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>Hacker News Daily Digest</h1>
    <div class="sub">{{SUB}}</div>
  </header>

  <div class="controls">
    <button onclick="setAll(true)">Expand all</button>
    <button onclick="setAll(false)">Collapse all</button>
  </div>

{{CARDS}}

  <footer>latest digest shown · summaries by Claude · source: news.ycombinator.com</footer>
</div>
<script>
function setAll(open) {
  document.querySelectorAll('details.card').forEach(d => d.open = open);
}
</script>
</body>
</html>
"""


def digests(repo):
    """(date, path) for every digest, newest first."""
    found = []
    for f in (repo / "digests").glob("hn-digest-*.html"):
        m = re.fullmatch(r"hn-digest-(\d{4}-\d{2}-\d{2})\.html", f.name)
        if m:
            found.append((datetime.date.fromisoformat(m.group(1)), f))
    return sorted(found, reverse=True)


def nav_block(days, current, href_prefix):
    links = []
    for d in days:
        attrs = ' aria-current="page"' if d == current else ""
        title = f"{d:%A, %B} {d.day}"
        links.append(f'    <a href="{href_prefix}hn-digest-{d.isoformat()}.html" '
                     f'title="{title}"{attrs}><small>{d:%a}</small><b>{d.day}</b></a>')
    return "\n".join([
        f"  {NAV_START}",
        NAV_STYLE,
        '  <nav class="days" aria-label="Recent digests">',
        *links,
        "  </nav>",
        f"  {NAV_END}",
    ])


def set_nav(page, block, where):
    """Put the strip right after the header, replacing any earlier copy."""
    page = re.sub(rf"\n?[ \t]*{re.escape(NAV_START)}.*?{re.escape(NAV_END)}", "",
                  page, flags=re.DOTALL)
    if "</header>" not in page:
        raise SystemExit(f"no </header> in {where} - markup drifted from the template")
    return page.replace("</header>", "</header>\n\n" + block, 1)


def extract(pattern, text, what, path):
    m = re.search(pattern, text, re.DOTALL)
    if not m:
        raise SystemExit(f"could not extract {what} from {path} - "
                         "digest markup may have drifted from the template")
    return m.group(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True, help="archive repo root (contains digests/)")
    ap.add_argument("--keep-days", type=int, default=7,
                    help="days of digests to keep, ending at the newest; 0 keeps all")
    args = ap.parse_args()
    repo = Path(args.repo)

    found = digests(repo)
    if not found:
        raise SystemExit(f"no digest files found in {repo / 'digests'}")
    pruned = 0
    if args.keep_days > 0:
        newest = found[0][0]
        kept = [(d, p) for d, p in found if (newest - d).days < args.keep_days]
        for _, path in found[len(kept):]:
            path.unlink()
        pruned, found = len(found) - len(kept), kept
    days = [d for d, _ in found]

    for d, path in found:
        page = set_nav(path.read_text(), nav_block(days, d, ""), path)
        path.write_text(page)

    latest, latest_path = found[0]
    # Comments are stripped first so a leftover template comment (which holds
    # example card markup) can't leak into the extraction.
    digest = re.sub(r"<!--.*?-->", "", latest_path.read_text(), flags=re.DOTALL)
    digest = re.sub(r"<nav class=\"days\".*?</nav>", "", digest, flags=re.DOTALL)
    style = extract(r"<style>(.*?)</style>", digest, "stylesheet", latest_path)
    sub = extract(r'<div class="sub">(.*?)</div>', digest, "subtitle", latest_path)
    cards = extract(r'(<details class="card">.*</details>)', digest, "story cards", latest_path)

    index = (INDEX_PAGE.replace("{{DIGEST_STYLE}}", style)
             .replace("{{SUB}}", sub)
             .replace("{{CARDS}}", "  " + cards))
    index = set_nav(index, nav_block(days, latest, "digests/"), "index.html")
    (repo / "index.html").write_text(index)
    print(f"wrote {repo / 'index.html'}: mirrors {latest.isoformat()}, "
          f"{len(found)} digests linked, {pruned} pruned")


if __name__ == "__main__":
    main()
