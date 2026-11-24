#!/usr/bin/env bash
# Says in one line of GITHUB_STEP_SUMMARY why a push did not release prod (a skipped job shows no reason on its own).
# Reads STAGING_RESULT and IMAGES_RESULT (job results), REHEARSAL_REQUIRED (true|false, from select_targets.sh) and STAGING_DEPLOYED (true when staging really deployed).
set -euo pipefail

# A job result in words for a sentence.
in_words() {
  case "${1:-}" in
    failure) echo "failed" ;;
    cancelled) echo "was cancelled" ;;
    skipped) echo "was skipped" ;;
    *) echo "did not run" ;;
  esac
}

if [ "${STAGING_RESULT:-}" = failure ] || [ "${STAGING_RESULT:-}" = cancelled ]; then
  reason="the staging release $(in_words "$STAGING_RESULT"). Fix staging, then re-run all jobs of this run."
elif [ "${IMAGES_RESULT:-}" != success ]; then
  reason="the image digests were not found (the images job $(in_words "${IMAGES_RESULT:-}")). Re-run all jobs of this run."
elif [ "${REHEARSAL_REQUIRED:-}" = true ] && [ "${STAGING_DEPLOYED:-}" != true ]; then
  reason="files that CI never runs against a real host (infra, nginx, deploy script, versions or migrations) changed since prod last released (tag deployed/prod), and staging did not deploy them in this run. Turn staging on with Infra - Terraform Apply, then re-run the jobs of the LATEST run (re-running an older run is refused by the downgrade guard)."
else
  reason="its conditions were not met. Look at the release jobs above."
fi
echo "- **prod** was not released: $reason" >> "$GITHUB_STEP_SUMMARY"
