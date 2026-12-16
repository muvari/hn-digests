# HN Daily Digest

A daily digest of the Hacker News front page, published with GitHub Pages at
`https://muvari.github.io/hn-digests/`. Each `digests/hn-digest-YYYY-MM-DD.html`
summarizes that day's 30 front-page stories: headline, category, a short summary
of the article, and a synthesis of the top comment threads. Cards are
collapsible, so you can skim the headers and expand what interests you.
`index.html` mirrors the latest digest. Every page has a strip of links to the
last 7 days. Light/dark follows your system setting.

Only the last 7 days are kept; older digests are deleted on each run.

## How the daily run works

`.github/workflows/daily-digest.yml` builds the digest for yesterday (Pacific
time, the latest-ending US day, so it's finished whenever a run starts) via
`.github/build_site.sh`. It's started each morning by a Raspberry Pi (below);
GitHub's own schedule is a backup: it has started runs 17-22 hours late, so
it fires every 2 hours and whichever run lands first after the day is over
builds it. A run for a day that's already published exits in seconds, so all
of these can fire safely. The steps:

1. `skill/scripts/fetch_hn.py --day <day>` fetches the front page, each
   article's text and the top comment threads.
2. `skill/scripts/build_digest.py` makes one `claude -p` call per story (no
   tools; schema-checked JSON), retrying a story up to 3 times and falling back
   to a title-only card if it still fails. More than 3 fallbacks fails the run
   rather than publishing a hollow digest.
3. `skill/scripts/build_index.py --keep-days 7` deletes older digests, writes
   the day strip into every page and rebuilds `index.html`.
4. `.github/verify_digest.sh` checks that the day's digest exists with a full
   set of cards.

The workflow then commits and pushes, which redeploys Pages. Everything the
pipeline does is printed in the run log, including each story's time and
equivalent usage.

**Auth:** `claude -p` uses your Claude subscription through the
`CLAUDE_CODE_OAUTH_TOKEN` repo secret. These tokens expire after about a year;
when that happens the run fails within seconds with "Claude CLI is not signed
in". Mint a new one with `claude setup-token`, then
`gh secret set CLAUDE_CODE_OAUTH_TOKEN`.

**Testing a change:** the manual **Digest dry run** workflow runs the same
build for any day without committing, and uploads the site as an artifact:

```bash
gh workflow run dry-run.yml -f day=2026-12-10
```

**Turning the daily run on or off:** `gh workflow enable daily-digest.yml` /
`gh workflow disable daily-digest.yml`. To rebuild a day that's already
published: `gh workflow run daily-digest.yml -f force=true`.

## Morning trigger (Raspberry Pi)

`trigger/dispatch.sh` starts the workflow through GitHub's API; a dispatched
run starts within seconds. It needs only `curl` and a token that can do nothing
but start workflows in this repo.

1. **Token:** GitHub → Settings → Developer settings → Fine-grained tokens →
   Generate. Repository access: *Only select repositories* →
   `muvari/hn-digests`. Permissions: *Actions* → *Read and write*. Nothing else.
2. **On the Pi:**

   ```bash
   sudo timedatectl set-timezone America/New_York
   mkdir -p ~/.config/hn-digest && chmod 700 ~/.config/hn-digest
   curl -fsSL https://raw.githubusercontent.com/muvari/hn-digests/main/trigger/dispatch.sh -o ~/hn-dispatch.sh
   chmod +x ~/hn-dispatch.sh
   read -rs t && printf '%s\n' "$t" > ~/.config/hn-digest/token && chmod 600 ~/.config/hn-digest/token
   ```

   (`read -rs` takes the token without echoing it or saving it in shell
   history: paste it, press Enter.)
3. **Test:** `~/hn-dispatch.sh` should print `dispatched daily-digest.yml`, and
   a run should appear in the Actions tab.
4. **Schedule** with `crontab -e`:

   ```
   0 6 * * * $HOME/hn-dispatch.sh >> $HOME/.config/hn-digest/dispatch.log 2>&1
   ```

When the token expires, the log shows `HTTP 401`; generate a new one and
overwrite the token file.

## What's in this repo

```
index.html                 latest digest + day strip (rebuilt daily)
digests/                   the last 7 days of digests
skill/                     the Claude skill (canonical copy)
├── SKILL.md                 instructions for generating a digest interactively
├── scripts/fetch_hn.py      fetcher (Python 3 stdlib only)
├── scripts/build_digest.py  per-story summaries + page rendering
├── scripts/build_index.py   retention, day strip, index
└── assets/template.html     digest page template
.github/
├── build_site.sh            the build, shared by both workflows
├── verify_digest.sh         the "did we actually produce a digest" gate
└── workflows/               daily run + manual dry run
trigger/dispatch.sh          morning trigger, run from cron on the Pi
```

## Using the skill interactively

Copy the skill to where Claude Code discovers personal skills:

```bash
mkdir -p ~/.claude/skills && cp -r skill/ ~/.claude/skills/hn-daily-digest/
```

Then in any session ask for "yesterday's HN digest", a specific date, or a
different size ("just the top 10"). Edit the skill here in the repo; that's
what the daily run uses.
