#!/usr/bin/env bash
# Build one day's digest into the working tree: fetch, summarize, render, drop
# digests older than $KEEP_DAYS days, re-link every page, verify. Shared by the daily
# workflow and the manual dry run so the two can't drift. Never touches git.
#
# Usage: bash .github/build_site.sh [YYYY-MM-DD]   (default: yesterday, Pacific)
set -euo pipefail

DAY="${1:-$(TZ=America/Los_Angeles date -d yesterday +%F)}"
KEEP_DAYS="${KEEP_DAYS:-7}"
DATA="$(mktemp -d)"

echo "::group::Fetch HN front page for $DAY"
python3 skill/scripts/fetch_hn.py --day "$DAY" --out "$DATA"
echo "::endgroup::"

echo "::group::Summarize and render"
python3 skill/scripts/build_digest.py --data "$DATA" --out "digests/hn-digest-$DAY.html"
echo "::endgroup::"

python3 skill/scripts/build_index.py --repo . --keep-days "$KEEP_DAYS"
bash .github/verify_digest.sh "$DAY"
