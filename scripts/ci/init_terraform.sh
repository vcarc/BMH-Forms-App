#!/usr/bin/env bash
# Initializes Terraform for one environment: the shared root in TF_ROOT with that environment's own state key (bmh/<environment>/terraform.tfstate).
# Needs ENVIRONMENT and TF_ROOT (infra/environments); run it from the repository root. The backend has no key in code, so this is the only place that sets it.
set -euo pipefail

: "${ENVIRONMENT:?ENVIRONMENT is required: it selects the state key.}"
: "${TF_ROOT:?TF_ROOT is required.}"

terraform -chdir="$TF_ROOT" init -input=false -lockfile=readonly -reconfigure -backend-config="key=bmh/$ENVIRONMENT/terraform.tfstate"
