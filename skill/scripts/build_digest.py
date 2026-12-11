#!/usr/bin/env python3
"""Turn fetch_hn.py output into a finished digest page.

The model does one narrow job per story: return a category, a summary and a few
comment bullets as schema-validated JSON (one `claude -p` call, no tools).
Everything else - ordering, retries, fallbacks, HTML - is plain code. This
replaces having Claude drive the whole multi-turn run, which intermittently
stopped early and wrote nothing.

Usage:
    python3 build_digest.py --data DIR --out FILE [--model ID] [--workers 4]

DIR is a fetch_hn.py output directory (index.json + story_NN.json). Needs the
`claude` CLI signed in, or CLAUDE_CODE_OAUTH_TOKEN set (as in CI).
"""

import argparse
import html
import json
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

DEFAULT_TEMPLATE = Path(__file__).resolve().parent.parent / "assets" / "template.html"

CALL_TIMEOUT = 240        # seconds for one story's summary
ATTEMPTS = 3              # tries per story before falling back
BACKOFF = (15, 45)        # seconds to wait before the 2nd and 3rd tries
MAX_FAILED = 3            # more fallback cards than this fails the whole run

SYSTEM_PROMPT = """\
You write entries for a daily digest of the Hacker News front page. For the \
story you are given, return:

- category: a short label (1-3 words) for the kind of story, e.g. "AI & ML", \
"Databases", "Security", "Space", "Show HN", "Programming", "Business", \
"Science", "Policy". Invent an apt label when none of these fit.
- summary: 2-4 sentences on what the piece actually says - its argument, \
findings or announcement - not a restatement of the headline. The article text \
is a crude extraction, so skip navigation and boilerplate. If no article text \
is provided, summarize from the title and what commenters say the piece \
contains, and say briefly that the summary is based on the discussion.
- comments: 3-5 bullets, each a sentence or two, capturing the shape of the \
conversation: the dominant opinions, major disagreements, notable first-hand \
anecdotes or expert corrections. Synthesize across threads rather than \
summarizing the first comment, and note when the room disagrees with the \
article. Attribute views to "commenters", never to usernames. If there is \
little discussion, say so in a single bullet.

Write plain text only: no Markdown, no HTML."""

SCHEMA = {
    "type": "object",
    "properties": {
        "category": {"type": "string"},
        "summary": {"type": "string"},
        "comments": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["category", "summary", "comments"],
    "additionalProperties": False,
}


class SummaryError(Exception):
    """One attempt failed in a way worth retrying."""


class FatalError(Exception):
    """Every call would fail the same way (e.g. auth), so stop the run."""


def story_prompt(s):
    lines = [
        f"Title: {s['title']}",
        f"URL: {s['url']}",
        f"Points: {s.get('points')} - Comments: {s.get('num_comments')}",
        "",
    ]
    if s.get("article_text"):
        lines += ["Article text:", s["article_text"]]
    else:
        lines.append(f"Article text: unavailable ({s.get('article_fetch_error') or 'unknown reason'})")
    lines += ["", "Top comment threads:"]
    for i, t in enumerate(s.get("comment_threads") or [], 1):
        lines.append(f"[{i}] {t['text']}")
        lines += [f"    reply: {r['text']}" for r in t.get("replies") or []]
    if not s.get("comment_threads"):
        lines.append("(none)")
    return "\n".join(lines)


def _validate(data):
    if not isinstance(data, dict):
        raise SummaryError(f"output is not an object: {str(data)[:200]}")
    cat, summ, coms = data.get("category"), data.get("summary"), data.get("comments")
    if not (isinstance(cat, str) and cat.strip() and len(cat) <= 40):
        raise SummaryError(f"bad category: {cat!r}")
    if not (isinstance(summ, str) and summ.strip()):
        raise SummaryError("empty summary")
    if not (isinstance(coms, list) and 1 <= len(coms) <= 6
            and all(isinstance(c, str) and c.strip() for c in coms)):
        raise SummaryError(f"bad comments: {str(coms)[:200]}")
    return {"category": cat.strip(), "summary": summ.strip(),
            "comments": [c.strip() for c in coms]}


def summarize_once(story, model, claude_bin, workdir):
    cmd = [
        claude_bin, "-p",
        "--model", model,
        "--tools", "",                 # a single answer, no agent loop
        "--setting-sources", "",       # ignore user/project settings and memory
        "--strict-mcp-config",
        "--no-session-persistence",
        "--system-prompt", SYSTEM_PROMPT,
        "--output-format", "json",
        "--json-schema", json.dumps(SCHEMA),
    ]
    proc = subprocess.run(cmd, input=story_prompt(story), capture_output=True,
                          text=True, timeout=CALL_TIMEOUT, cwd=workdir)
    try:
        out = json.loads(proc.stdout)
    except json.JSONDecodeError:
        tail = (proc.stdout or proc.stderr or "").strip()[-300:]
        raise SummaryError(f"unreadable CLI output (exit {proc.returncode}): {tail}")
    if out.get("is_error"):
        msg = str(out.get("result") or "unknown error")
        if "authenticat" in msg.lower() or "oauth" in msg.lower():
            raise FatalError(f"Claude CLI is not signed in: {msg}")
        raise SummaryError(msg[:300])
    data = out.get("structured_output")
    if data is None:  # older CLIs return the JSON as text
        m = re.search(r"\{.*\}", out.get("result") or "", re.DOTALL)
        try:
            data = json.loads(m.group(0)) if m else None
        except json.JSONDecodeError:
            data = None
    return _validate(data), float(out.get("total_cost_usd") or 0)


def summarize(story, model, claude_bin, workdir):
    """Returns (summary or None, cost, seconds). Raises FatalError."""
    start, cost = time.monotonic(), 0.0
    for attempt in range(ATTEMPTS):
        try:
            result, c = summarize_once(story, model, claude_bin, workdir)
            return result, cost + c, time.monotonic() - start
        except (SummaryError, subprocess.TimeoutExpired) as e:
            print(f"  [retry] story {story['rank']} attempt {attempt + 1}/{ATTEMPTS}: "
                  f"{type(e).__name__}: {e}", file=sys.stderr)
            if attempt < ATTEMPTS - 1:
                time.sleep(BACKOFF[attempt])
    return None, cost, time.monotonic() - start


def _esc(text):
    return html.escape(text, quote=True)


def render_card(s, summary):
    host = (urlparse(s["url"]).hostname or "").removeprefix("www.")
    n = s.get("num_comments") or 0
    comments = f"{n:,} comment{'' if n == 1 else 's'}"
    points = f"{s['points']:,} points · " if s.get("points") is not None else ""
    category = summary["category"] if summary else "No summary"
    lines = [
        '  <details class="card">',
        '    <summary class="card-head">',
        '      <div class="card-top">',
        f'        <span class="rank">{s["rank"]}</span>',
        f'        <span class="badge">{_esc(category)}</span>',
        "      </div>",
        f'      <h2><a href="{_esc(s["url"])}">{_esc(s["title"])}</a></h2>',
        f'      <div class="meta">{points}<a href="{_esc(s["hn_url"])}">{comments}</a> · {_esc(host)}</div>',
        "    </summary>",
        '    <div class="card-body">',
    ]
    if summary:
        lines.append(f'      <p class="summary">{_esc(summary["summary"])}</p>')
        lines += [
            '      <div class="discussion">',
            "        <h3>What the comments said</h3>",
            "        <ul>",
            *[f"          <li>{_esc(c)}</li>" for c in summary["comments"]],
            "        </ul>",
            "      </div>",
        ]
    else:
        lines.append(f'      <p class="summary">Summary unavailable — see the '
                     f'<a href="{_esc(s["hn_url"])}">discussion on Hacker News</a>.</p>')
    lines += ["    </div>", "  </details>"]
    return "\n".join(lines)


def render_page(template, index, cards):
    day = date.fromisoformat(index["date"])
    page = re.sub(r"\n[ \t]*<!-- One collapsible .*?-->[ \t]*\n", "\n", template,
                  count=1, flags=re.DOTALL)  # instructions for hand-written runs
    page = re.sub(r"^[ \t]*\{\{CARDS\}\}[ \t]*$", lambda _: "\n\n".join(cards), page,
                  count=1, flags=re.MULTILINE)
    replacements = {
        "{{DATE}}": index["date"],
        "{{DATE_HUMAN}}": f"{day:%A, %B} {day.day}, {day.year}",
        "{{TOP_N}}": str(len(cards)),
        "{{FRONT_URL}}": _esc(index["front_url"]),
        "{{GENERATED_AT}}": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
    }
    for key, value in replacements.items():
        page = page.replace(key, value)
    leftover = re.findall(r"\{\{[A-Z_]+\}\}", page)
    if leftover:
        raise SystemExit(f"template placeholders left unfilled: {sorted(set(leftover))}")
    return page


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, help="fetch_hn.py output directory")
    ap.add_argument("--out", required=True, help="digest HTML file to write")
    ap.add_argument("--template", default=str(DEFAULT_TEMPLATE))
    ap.add_argument("--model", default="claude-sonnet-5-5")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--claude-bin", default="claude")
    args = ap.parse_args()

    data = Path(args.data)
    index = json.loads((data / "index.json").read_text())
    stories = [json.loads((data / e["story_file"]).read_text()) for e in index["stories"]]
    workdir = tempfile.mkdtemp(prefix="hn-digest-")  # no project context for the CLI
    print(f"Summarizing {len(stories)} stories for {index['date']} with {args.model}")

    def run(s):
        summary, cost, secs = summarize(s, args.model, args.claude_bin, workdir)
        status = "ok  " if summary else "FAIL"
        print(f"  {status} {s['rank']:2d}. {secs:5.1f}s  ${cost:.4f}  {s['title'][:70]}", flush=True)
        return summary, cost

    try:
        # One story first: an auth or CLI problem then stops the run in seconds
        # instead of failing 30 times in parallel.
        results = [run(stories[0])]
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            results += list(pool.map(run, stories[1:]))
    except FatalError as e:
        sys.exit(f"ERROR: {e}")

    failed = [s["rank"] for s, (summary, _) in zip(stories, results) if summary is None]
    total = sum(cost for _, cost in results)
    print(f"Done: {len(stories) - len(failed)}/{len(stories)} summarized, "
          f"{len(failed)} fallback, ${total:.2f} equivalent usage")
    if len(failed) > MAX_FAILED:
        sys.exit(f"ERROR: {len(failed)} stories failed (ranks {failed}); more than "
                 f"{MAX_FAILED}, so not writing a mostly-empty digest")

    cards = [render_card(s, summary) for s, (summary, _) in zip(stories, results)]
    page = render_page(Path(args.template).read_text(), index, cards)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(page)
    print(f"Wrote {out}")


if __name__ == "__main__":
    main()
