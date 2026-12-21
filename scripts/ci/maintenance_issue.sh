#!/usr/bin/env bash
# Keeps one GitHub issue per environment, "Planned maintenance: <environment>", open while a release needs planned downtime there that was not allowed.
# Run by the Report Planned Maintenance job of deploy-environment.yml after the deploy job, with what that job found on the environment's own server:
#   deferred           create the issue (assigned to the repository owner, which notifies them), or update it for this release and comment;
#                      a release older than the one the issue names only adds a comment, so the issue keeps the newest requirement.
#   deployed (success) close the issue, but only when this release is the one the issue names or a later one: a verified deploy of it shows that the
#                      environment no longer needs the maintenance (it was done, or a later release no longer needs it). An older release leaves it open.
#   failed             comment that the maintenance is still pending; the issue stays open.
# The release the issue names is kept in its body as <!-- bmh-pending-revision: <commit> -->; "later" means GitHub's compare of the two commits says ahead or identical.
# Interface (environment): GH_TOKEN, GITHUB_REPOSITORY, ENVIRONMENT, REVISION, RESULT (success or failure), DEFERRED (true or empty), MAINTENANCE (JSON from
# deploy.sh), ASSIGNEE, RUN_URL.
set -euo pipefail
trap 'echo "::warning::The planned maintenance issue for $ENVIRONMENT could not be updated; the deploy result above is unaffected."' ERR

export GH_REPO=$GITHUB_REPOSITORY TITLE="Planned maintenance: $ENVIRONMENT"
number=$(gh issue list --state open --limit 200 --json number,title --jq 'map(select(.title == env.TITLE)) | .[0].number // empty')

pending_revision() {
  gh issue view "$number" --json body --jq .body | sed -n 's/^<!-- bmh-pending-revision: \([0-9a-f]\{40\}\) -->$/\1/p' | head -n 1
}

# Whether REVISION is the pending release or a later one.
includes_pending() {
  local pending=$1 status
  [ -n "$pending" ] || return 1
  status=$(gh api "repos/$GITHUB_REPOSITORY/compare/$pending...$REVISION" --jq .status)
  [ "$status" = ahead ] || [ "$status" = identical ]
}

# One fact of what deploy.sh reported, with ~ escaped: package versions (5:29.9.3-1~ubuntu.24.04~noble) would otherwise render as strikethrough.
field() { jq -r --arg key "$1" '.[$key] // "unknown" | gsub("~"; "\\~")' <<< "$MAINTENANCE"; }

body() {
  cat <<EOF
Release \`$REVISION\` needs planned downtime on **$ENVIRONMENT**, which was not allowed, so it was deferred: the application was not stopped and the running release was kept.

- **Why:** $(field reason)
- **Affected services:** $(field services)
- **Estimated downtime:** $(field downtime)
- **Maintenance page:** $(field maintenance_page)
- **Database backup:** $(field backup)
- **Deferred by:** $RUN_URL

To carry it out, run CD by hand with this release or a later one and tick **Allow planned downtime**. This issue closes when a deploy of this release or a later one succeeds and passes the acceptance check on $ENVIRONMENT.

<!-- bmh-pending-revision: $REVISION -->
EOF
}

if [ "${DEFERRED:-}" = true ]; then
  if [ -z "$number" ]; then
    body | gh issue create --title "$TITLE" --body-file - --assignee "$ASSIGNEE"
  elif includes_pending "$(pending_revision)"; then
    body | gh issue edit "$number" --body-file -
    gh issue comment "$number" --body "Deferred again by $RUN_URL: release \`$REVISION\` needs planned downtime, which was not allowed. The description now describes this release."
  else
    gh issue comment "$number" --body "Release \`$REVISION\`, older than the one this issue names, was deferred by $RUN_URL. The pending maintenance is unchanged."
  fi
elif [ -n "$number" ] && [ "$RESULT" = success ]; then
  if includes_pending "$(pending_revision)"; then
    gh issue close "$number" --comment "Release \`$REVISION\` was deployed to $ENVIRONMENT and passed the acceptance check ($RUN_URL): the planned maintenance is done, or the environment no longer needs it."
  else
    echo "Release $REVISION is older than the one issue #$number names; the issue stays open."
  fi
elif [ -n "$number" ]; then
  gh issue comment "$number" --body "The deploy of release \`$REVISION\` to $ENVIRONMENT failed ($RUN_URL). The planned maintenance is still pending."
fi
