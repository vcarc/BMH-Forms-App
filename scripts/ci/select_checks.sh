#!/usr/bin/env bash
# Decide which check groups a change needs, for the CI workflow's Select Checks job.
#   app_checks   unit, integration, recovery and visual tests (any file that is not documentation)
#   infra_checks Terraform, Ansible, workflow and CI script checks (infrastructure, workflows, scripts/ci, pinned tool versions)
#
# Usage: select_checks.sh            reads EVENT_NAME, BASE_SHA (pull request base) and HEAD_SHA, prints both outputs as name=value lines
#        select_checks.sh classify   reads changed paths from stdin, prints both outputs as name=value lines
# A manual run, or a change whose base commit is unknown, selects everything. Unknown files select the app checks.
set -euo pipefail

fail() { printf '%s\n' "$*" >&2; exit 1; }

print_outputs() { printf 'app_checks=%s\ninfra_checks=%s\n' "$1" "$2"; }

classify() {
  local app_checks=false infra_checks=false path
  while IFS= read -r path; do
    [ -n "$path" ] || continue
    case "$path" in
      # Used by both the application tests and the infrastructure scripts (the setup_credentials tests and the parameter table in the guide run with the app checks).
      infra/README.md|scripts/setup_credentials.py|scripts/runner_access.py|tests/staging/acceptance.py)
        app_checks=true
        infra_checks=true
        ;;
      infra/*|scripts/ci/*|.github/workflows/infra.yml|.github/workflows/reusable-*|.github/actions/infra-*|tests/unit/test_infrastructure_workflow.py|tests/unit/test_terraform_layout.py|tests/unit/test_ansible_host.py|tests/unit/test_select_checks.py|tests/unit/test_require_checks.py|tests/unit/test_publish_images.py|tests/unit/test_deploy_scripts.py|tests/unit/test_check_syntax.py|tests/unit/test_update_references.py|versions.env|requirements/base.txt)
        infra_checks=true
        ;;
      docs/*|README.md|CONTRIBUTING.md|CHANGELOG.md)
        ;;
      *)
        app_checks=true
        ;;
    esac
    # Workflows, actions and shared build inputs affect every environment, so they also select the infrastructure checks.
    case "$path" in
      .github/workflows/*|.github/actions/*|docker-bake.hcl)
        infra_checks=true
        ;;
    esac
  done
  print_outputs "$app_checks" "$infra_checks"
}

changed_paths() {
  git diff --name-only "${BASE_SHA:?}...${HEAD_SHA:?}"
}

command="${1:-select}"
case "$command" in
  classify)
    classify
    ;;
  select)
    if [ "${EVENT_NAME:?}" = workflow_dispatch ] || [ -z "${BASE_SHA:-}" ]; then
      print_outputs true true
    else
      changed_paths | classify
    fi
    ;;
  *) fail "Unknown command: $command" ;;
esac
