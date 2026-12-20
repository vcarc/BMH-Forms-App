#!/usr/bin/env bash
# Puts the previous release back after a failed deploy or a failed acceptance check, once the new release may have taken traffic: its images and the same
# release folder (the earlier commit's files, still on the server or archived again from the runner's checkout), so the Compose definition, scripts and
# units are the ones that ran with those images. It never puts old images back under the new release's files, nor images of different releases together:
# the release ID of the web image and the OCI revision labels of both images must name the same commit, and when the previous release cannot be
# established that way it stops with an error and leaves the server as it is.
# Interface (environment variables; run it from any folder, it changes into the release folder itself):
#   DEPLOY_OUTCOME     outcome of the deploy step: failure, success or skipped (the acceptance step failed when it is not failure).
#   RUNNER_TEMP        folder with release.json (the release settings) and previous-images.json, which tasks/release.yml wrote before the deploy:
#                      the image digests that were running and the commit each was built from: the web image's release ID (`revision`) and the OCI revision
#                      label of the web and Nginx images (`image_revision`, `nginx_revision`). An empty web image means no application was running.
#   BMH_SSH_CONFIG     the ssh configuration written by the ssh-access action (host bmh-target).
#   GHCR_USERNAME, GHCR_TOKEN   registry sign-in for the playbook (the server pulls the older digests).
#   ANSIBLE_CONFIG, ANSIBLE_INVENTORY  set by ssh-access (from the checkout of main, not the release folder).
# The playbooks come from the worktree of the revision that was deployed: $RUNNER_TEMP/release.
# deploy.sh puts back what it changed itself unless the new release already took traffic, and then it leaves the marker
# /opt/bmh-forms-app/.deploy/new-release-live on the server. Only a connection error (exit 255) leaves the question open: then roll back anyway.
# Exit 0 when there is nothing to put back (no marker after a failed deploy, nothing recorded, or no application running before it, as on a first deploy);
# exit 1 when the previous release cannot be established (not recorded by digest, no valid or no agreeing revisions, or a revision the checkout does not have) or when the
# playbook that puts it back fails. deploy.sh refuses the older image when it no longer fits the database schema.
set -euo pipefail

marker=0
ssh -F "$BMH_SSH_CONFIG" bmh-target test -e /opt/bmh-forms-app/.deploy/new-release-live || marker=$?
if [ "$DEPLOY_OUTCOME" = failure ] && [ "$marker" = 1 ]; then
  echo "::notice::The new release is not marked as taking traffic (deploy.sh stopped before the switch, or finished); nothing to put back."
  exit 0
fi
[ -f "$RUNNER_TEMP/previous-images.json" ] || { echo "::warning::The deploy failed before the running release was recorded; nothing to put back."; exit 0; }
image=$(jq -r '.image // ""' "$RUNNER_TEMP/previous-images.json")
nginx=$(jq -r '.nginx_image // ""' "$RUNNER_TEMP/previous-images.json")
revision=$(jq -r '.revision // ""' "$RUNNER_TEMP/previous-images.json")
image_revision=$(jq -r '.image_revision // ""' "$RUNNER_TEMP/previous-images.json")
nginx_revision=$(jq -r '.nginx_revision // ""' "$RUNNER_TEMP/previous-images.json")
if [ -z "$image" ]; then
  echo "::notice::The application was not running before this deploy (a first deploy, or a stopped restore window): there is no previous release to put back, and the site stays on the new one."
  exit 0
fi
digest='^ghcr\.io/[a-z0-9_./-]+@sha256:[0-9a-f]{64}$'
if ! [[ "$image" =~ $digest && "$nginx" =~ $digest ]]; then
  echo "::error::The previous release was not recorded by image digest, so it cannot be put back consistently. The site may still run the new release: check the server."
  exit 1
fi
if ! [[ "$revision" =~ ^[0-9a-f]{40}$ ]]; then
  echo "::error::The previous images carry no release revision, so the files that go with them cannot be chosen. The site may still run the new release: check the server."
  exit 1
fi
commit='^[0-9a-f]{40}$'
if ! [[ "$image_revision" =~ $commit && "$nginx_revision" =~ $commit ]]; then
  echo "::error::The running images do not both say which commit they were built from (application image: ${image_revision:-none}, Nginx image: ${nginx_revision:-none}), so their release cannot be established and no files can be chosen for them. The site may still run the new release: recover by deploying an authorized release by hand."
  exit 1
fi
if [ "$revision" != "$image_revision" ] || [ "$revision" != "$nginx_revision" ]; then
  echo "::error::The running images belong to different releases (release ID of the application image: $revision, application image: $image_revision, Nginx image: $nginx_revision); putting them back would combine them with the files of one release. The site may still run the new release: recover by deploying an authorized release by hand."
  exit 1
fi
cd "$RUNNER_TEMP/release"
if ! git cat-file -e "$revision^{commit}" 2> /dev/null; then
  echo "::error::The previous release ($revision) is not in this checkout, so its files cannot be used. The site may still run the new release: check the server."
  exit 1
fi
ansible-playbook infra/ansible/deploy.yml --extra-vars "@$RUNNER_TEMP/release.json" --extra-vars "bmh_image=$image bmh_nginx_image=$nginx" --extra-vars "bmh_commit=$revision" \
  --extra-vars bmh_allow_planned_downtime=true \
  || { echo "::error::Putting the previous release back failed; the site may still run the new release. Check the server."; exit 1; }
