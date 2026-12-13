#!/usr/bin/env bash
# Start the daily digest workflow on GitHub. Run from cron on an always-on box
# (a Raspberry Pi): a dispatched run starts within seconds, while GitHub's own
# schedule can start hours late. Safe to run more than once a day - the
# workflow does nothing if that day's digest is already published.
#
# Needs only curl and a fine-grained GitHub token limited to muvari/hn-digests
# with "Actions: Read and write", stored on its own line in $TOKEN_FILE.
set -euo pipefail

REPO="${REPO:-muvari/hn-digests}"
WORKFLOW="${WORKFLOW:-daily-digest.yml}"
TOKEN_FILE="${TOKEN_FILE:-$HOME/.config/hn-digest/token}"

token=$(tr -d '[:space:]' < "$TOKEN_FILE")
body=$(mktemp)
trap 'rm -f "$body"' EXIT

for attempt in 1 2 3 4 5; do
  code=$(curl -sS -o "$body" -w '%{http_code}' --max-time 30 -X POST \
           -H "Authorization: Bearer $token" \
           -H "Accept: application/vnd.github+json" \
           -H "X-GitHub-Api-Version: 2022-11-28" \
           -d '{"ref":"main"}' \
           "https://api.github.com/repos/$REPO/actions/workflows/$WORKFLOW/dispatches") || code=000
  if [ "$code" = 204 ]; then
    echo "$(date '+%F %T') dispatched $WORKFLOW"
    exit 0
  fi
  echo "$(date '+%F %T') attempt $attempt: HTTP $code $(head -c 200 "$body")" >&2
  case "$code" in
    401|403|404|422) exit 1 ;;   # bad/expired token or wrong permissions: retrying won't help
  esac
  sleep $((attempt * 60))        # network not up yet (e.g. just after boot)
done
exit 1
