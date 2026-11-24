#!/usr/bin/env bash
# Records which revision an environment runs: moves the lightweight tag deployed/<environment> to the revision through the GitHub REST API.
# select_targets.sh reads that tag as the baseline for the staging rehearsal, so it must move only after a deploy succeeded.
# Needs ENVIRONMENT (staging or prod), REVISION (the full 40-character commit), GH_TOKEN (a token with contents: write) and GH_REPO (owner/name).
# Needs the gh CLI. Writes one line to GITHUB_STEP_SUMMARY when that variable is set. Exits non-zero when the revision is invalid or gh fails.
set -euo pipefail

[[ "${REVISION:-}" =~ ^[0-9a-f]{40}$ ]] || { echo "::error::The revision must be a full 40-character commit hash."; exit 1; }
[ -n "${ENVIRONMENT:-}" ] || { echo "::error::ENVIRONMENT is empty."; exit 1; }

ref="tags/deployed/$ENVIRONMENT"
if gh api "repos/$GH_REPO/git/ref/$ref" > /dev/null 2>&1; then
  gh api --method PATCH "repos/$GH_REPO/git/refs/$ref" -f "sha=$REVISION" -F force=true > /dev/null
else
  gh api --method POST "repos/$GH_REPO/git/refs" -f "ref=refs/$ref" -f "sha=$REVISION" > /dev/null
fi

if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  echo "Recorded $ENVIRONMENT as deployed at $REVISION (tag deployed/$ENVIRONMENT)." >> "$GITHUB_STEP_SUMMARY"
fi
