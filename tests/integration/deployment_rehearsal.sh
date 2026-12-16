#!/usr/bin/env bash
# Run every deployment rehearsal at the same time, each in its own process with its own Compose project, images, ports and folder.
# One output per rehearsal is printed when all have ended, and one failure fails the run. Run from the repository root with the
# variables test_deployment_rehearsal.py reads. Memory and CPU use is saved next to the test reports.
set -euo pipefail

suite=tests.integration.infrastructure.test_deployment_rehearsal.TestDeploymentRehearsal
reports=${BMH_VERIFICATION_ARTIFACTS:-test-artifacts/verification}
mkdir -p "$reports"

# The names come from the class, so a new rehearsal is never left out.
names=$(python -c 'import sys, unittest
for test in unittest.defaultTestLoader.loadTestsFromName(sys.argv[1]): print(test.id().rsplit(".", 1)[1])' "$suite")
[ -n "$names" ] || { echo 'No rehearsal was found.' >&2; exit 1; }

vmstat -t 5 > "$reports/rehearsal-resources.log" &
monitor=$!
trap 'kill "$monitor" 2> /dev/null || true' EXIT

declare -A running
for name in $names; do
  python -m unittest "$suite.$name" -v > "$reports/rehearsal-$name.log" 2>&1 &
  running[$name]=$!
done

failed=0
for name in $names; do
  wait "${running[$name]}" || failed=1
  cat "$reports/rehearsal-$name.log"
  # A skipped rehearsal must not pass for one that ran.
  grep -qx 'OK' "$reports/rehearsal-$name.log" || { echo "$name did not run and pass." >&2; failed=1; }
done
exit "$failed"
