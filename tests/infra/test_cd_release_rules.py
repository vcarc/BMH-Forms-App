"""The release rules of cd.yml and the gate of ci.yml, run through a GitHub-expression evaluator on the workflows' own text; no network.

Run from the repo root with `python -m unittest discover -s tests/infra -t .`.
"""
import itertools
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

import yaml

from tests.infra.gh_expressions import ExpressionError, condition, evaluate, interpolate, job_runs, runs

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = ROOT / ".github/workflows"


def load(name):
    return yaml.safe_load((WORKFLOWS / name).read_text())


class TestExpressionEvaluator(unittest.TestCase):
    def test_github_truthiness_and_value_returning_operators(self):
        context = {"a": {"b": "x"}, "n": None}
        for expression, expected in [("'' || 'x'", "x"), ("'a' && 'b'", "b"), ("'' && 'b'", ""), ("0 || false || null", None),
                                     ("'0' && 'yes'", "yes"), ("!''", True), ("!'false'", False), ("a.b == 'X'", True),
                                     ("a['b'] != 'x'", False), ("n.deep.value == null", True), ("1 == '1'", True),
                                     ("contains(fromJSON('[\"a\",\"b\"]'), 'B')", True), ("contains('Hello', 'ell')", True),
                                     ("format('{0}-{1}-{{2}}', 'a', 3)", "a-3-{2}"), ("(true || false) && !false", True)]:
            with self.subTest(expression):
                self.assertEqual(evaluate(expression, context), expected)

    def test_text_with_expressions_is_interpolated_and_a_lone_expression_keeps_its_value(self):
        self.assertEqual(interpolate("a ${{ 1 }} b ${{ 'x' }}", {}), "a 1 b x")
        self.assertIs(interpolate("${{ true }}", {}), True)
        self.assertTrue(condition("${{ always() }}", {}))
        self.assertFalse(condition("!cancelled()", {}, cancelled=True))

    def test_the_wildcard_collects_a_property_of_every_object(self):
        needs = {"needs": {"a": {"result": "success"}, "b": {"result": "failure"}}}
        self.assertTrue(evaluate("contains(needs.*.result, 'failure')", needs))
        self.assertFalse(evaluate("contains(needs.*.result, 'cancelled')", needs))

    def test_anything_unsupported_raises_instead_of_guessing(self):
        for expression in ("startsWith('a', 'b')", "1 < 2", "a ? b : c", "unknown.value", "'a' == ", "toJSON(1)", "hashFiles('x')", "success(1)", "format()"):
            with self.subTest(expression), self.assertRaises(ExpressionError):
                evaluate(expression, {})

    def test_status_functions_read_the_status_of_the_job_or_step(self):
        for status, expected in [("success", (True, False, False)), ("failure", (False, True, False)), ("cancelled", (False, False, True)),
                                 ("skipped", (False, False, False))]:
            with self.subTest(status):
                self.assertEqual(tuple(evaluate(f"{name}()", {}, status=status) for name in ("success", "failure", "cancelled")), expected)
                self.assertTrue(evaluate("always()", {}, status=status))

    def test_an_if_without_a_status_function_also_needs_success(self):
        self.assertTrue(runs("${{ true }}", {}, "success"))
        self.assertFalse(runs("${{ true }}", {}, "failure"))
        self.assertFalse(runs("${{ true }}", {}, "cancelled"))
        self.assertTrue(runs(None, {}, "success"))
        self.assertFalse(runs(None, {}, "failure"))
        self.assertTrue(runs("always()", {}, "cancelled"))
        self.assertTrue(runs("${{ always() && true }}", {}, "failure"))
        self.assertTrue(runs("failure()", {}, "failure"))
        self.assertFalse(runs("!cancelled()", {}, "cancelled"))

    def test_a_job_whose_needs_did_not_all_succeed_is_skipped_unless_its_if_has_a_status_function(self):
        for results, plain, with_status in [(["success", "success"], True, True), (["success", "skipped"], False, True),
                                            (["success", "failure"], False, True), (["cancelled", "success"], False, True)]:
            with self.subTest(results=results):
                self.assertEqual(job_runs("${{ true }}", {}, results), plain)
                self.assertEqual(job_runs("!cancelled()", {}, results), with_status if "cancelled" not in results else False)
                self.assertTrue(job_runs("always()", {}, results))
        needs = {"needs": {"a": {"result": "failure"}}}
        self.assertFalse(job_runs("needs.a.result == 'failure'", needs))
        self.assertTrue(job_runs("always() && needs.a.result == 'failure'", needs))

    def test_and_and_or_short_circuit_so_the_unused_side_is_never_evaluated(self):
        context = {"outputs": {"value": ""}}
        for expression, expected in [("false && fromJSON('')", False), ("true || fromJSON('')", True), ("'' && outputs.value.deep.x", ""),
                                     ("true || format('{0', 1)", True), ("false && format('{3}', 1)", False), ("true || nope.value", True)]:
            with self.subTest(expression):
                self.assertEqual(evaluate(expression, context), expected)
        for expression in ("true && fromJSON('')", "false || format('{3}', 1)"):
            with self.subTest(expression), self.assertRaises(ExpressionError):
                evaluate(expression, context)
        with self.assertRaises(ExpressionError):  # the unused side must still be valid syntax and use only supported functions
            evaluate("true || hashFiles('x')", context)

    def test_missing_properties_and_empty_outputs_are_null_and_an_empty_string_is_not_json(self):
        self.assertTrue(evaluate("needs.a.outputs.deployed != 'true'", {"needs": {"a": {"result": "skipped", "outputs": {}}}}))
        self.assertTrue(evaluate("needs.a.outputs.deployed == null", {"needs": {"a": {"result": "skipped"}}}))
        with self.assertRaises(ExpressionError):
            evaluate("fromJSON('')", {})

    def test_property_names_and_strings_ignore_case(self):
        context = {"GitHub": {"Event_Name": "push"}, "needs": {"Job": {"Result": "success"}}}
        self.assertTrue(evaluate("github.event_name == 'PUSH'", context))
        self.assertTrue(evaluate("NEEDS.job.RESULT == 'success'", context))
        self.assertTrue(evaluate("needs['JOB'].result == 'success'", context))
        self.assertTrue(evaluate("contains(needs.*.result, 'SUCCESS')", context))

    def test_format_rejects_unbalanced_braces_and_out_of_range_indexes(self):
        self.assertEqual(evaluate("format('{{{0}}}', 'x')", {}), "{x}")
        for expression in ("format('{0', 'a')", "format('0}', 'a')", "format('{', 'a')", "format('{1}', 'a')", "format('{0} {2}', 'a', 'b')", "format('{}', 'a')"):
            with self.subTest(expression), self.assertRaises(ExpressionError):
                evaluate(expression, {})


class TestReleaseProdCondition(unittest.TestCase):
    """The real `if` of the release-prod job. The named scenarios are the specification; the full run only checks the expression against a second formulation."""

    # (name, event, staging result, staging deployed, rehearsal required, prod in scope, images result) -> released?; the last text is why.
    SCENARIOS = [
        ("staging off, harmless change", ("push", "skipped", "", "false", "true", "success"), True, "prod has its own server and nothing risky changed"),
        ("staging has no server, harmless change", ("push", "success", "", "false", "true", "success"), True, "staging deployed nothing but nothing risky changed"),
        ("staging deployed, harmless change", ("push", "success", "true", "false", "true", "success"), True, "the normal path"),
        ("staging failed, harmless change", ("push", "failure", "", "false", "true", "success"), False, "a failing staging holds prod"),
        ("staging cancelled, harmless change", ("push", "cancelled", "", "false", "true", "success"), False, "a cancelled staging holds prod"),
        ("risky change, staging off", ("push", "skipped", "", "true", "true", "success"), False, "a risky change must be rehearsed on a real host first"),
        ("risky change, staging deployed nothing", ("push", "success", "false", "true", "true", "success"), False, "staging ran but did not deploy it"),
        ("risky change, staging deployed", ("push", "success", "true", "true", "true", "success"), True, "staging rehearsed it"),
        ("images missing", ("push", "success", "true", "false", "true", "failure"), False, "nothing to deploy without digests"),
        ("images skipped", ("push", "success", "true", "false", "true", "skipped"), False, "nothing to deploy without digests"),
        ("prod out of scope", ("push", "success", "true", "false", "false", "success"), False, "this run does not work on prod"),
        ("manual run, staging off", ("workflow_dispatch", "skipped", "", "false", "true", "success"), True, "a manual run does not depend on staging"),
        ("manual run, images skipped", ("workflow_dispatch", "skipped", "", "false", "true", "skipped"), False, "a manual deploy needs the images"),
        ("pull request, everything else failing", ("pull_request", "failure", "", "true", "true", "skipped"), True, "a pull request only plans prod"),
        ("pull request, prod out of scope", ("pull_request", "success", "true", "false", "false", "skipped"), False, "nothing to plan"),
    ]

    def setUp(self):
        self.condition = load("cd.yml")["jobs"]["release-prod"]["if"]

    def releases(self, event, staging_result="success", deployed="true", rehearsal="false", prod="true", images="success", targets="success", job_status="success"):
        context = {"github": {"event_name": event},
                   "needs": {"targets": {"result": targets, "outputs": {"prod": prod, "rehearsal_required": rehearsal}},
                             "images": {"result": images},
                             "release-staging": {"result": staging_result, "outputs": {"deployed": deployed}}}}
        return runs(self.condition, context, job_status)

    def test_named_scenarios(self):
        for name, arguments, expected, reason in self.SCENARIOS:
            with self.subTest(name, reason=reason):
                self.assertEqual(self.releases(*arguments), expected, reason)

    def test_every_combination_agrees_with_the_rules_as_a_decision(self):
        def decision(event, staging, deployed, rehearsal, prod, images):
            if prod != "true":
                return False
            if event == "pull_request":
                return True
            if images != "success" or staging in ("failure", "cancelled"):
                return False
            return not (rehearsal == "true" and deployed != "true")

        for combination in itertools.product(("push", "pull_request", "workflow_dispatch"), ("success", "skipped", "failure", "cancelled"), ("true", "", "false"),
                                             ("true", "false"), ("true", "false"), ("success", "skipped", "failure")):
            with self.subTest(combination=combination):
                self.assertEqual(self.releases(*combination), decision(*combination))

    def test_a_failed_selection_or_a_cancelled_run_releases_nothing(self):
        self.assertFalse(self.releases("push", targets="failure"))
        self.assertFalse(self.releases("pull_request", targets="skipped"))
        self.assertFalse(self.releases("push", job_status="cancelled"))


class TestRunName(unittest.TestCase):
    def title(self, event, **inputs):
        context = {"github": {"event_name": event, "event": {"pull_request": {"number": 12}}}, "inputs": inputs}
        return interpolate(load("cd.yml")["run-name"], context)

    def test_each_event_gets_its_title(self):
        self.assertEqual(self.title("pull_request"), "PR #12 → staging, prod: Terraform Plan")
        self.assertEqual(self.title("push"), "main → staging → prod: Build & Deploy")
        self.assertEqual(self.title("workflow_dispatch", environment="prod", action="Deploy Existing Image"), "prod: Deploy Existing Image")
        self.assertEqual(self.title("workflow_dispatch", environment="staging", action="Build & Deploy"), "staging: Build & Deploy")


def strings_of(node, path=""):
    """Every string of a loaded workflow with a name for it, only where an expression decides something."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield from strings_of(value, f"{path}/{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from strings_of(value, f"{path}/{index}")
    elif isinstance(node, str):
        yield path, node


class TestNoFalsyStringPitfall(unittest.TestCase):
    def test_no_condition_input_or_title_ends_an_and_in_a_falsy_value_before_an_or(self):
        """`A && '' || B` always gives B, because '' is falsy; so does `A && false || B` and `A && 0 || B`."""
        pitfall = re.compile(r"&&\s*(?:''|false\b|0(?![.\w]))\s*\|\|")
        checked = 0
        for workflow in sorted(WORKFLOWS.glob("*.yml")) + sorted((ROOT / ".github/actions").glob("*/action.yml")):
            for path, text in strings_of(yaml.safe_load(workflow.read_text())):
                if path.endswith("/if") or "/with/" in path or path == "/run-name" or "${{" in text:
                    checked += 1
                    self.assertIsNone(pitfall.search(text), f"{workflow.name} {path}: {text}")
        self.assertGreater(checked, 20)


class TestAllCiJobsPassed(unittest.TestCase):
    def setUp(self):
        self.jobs = load("ci.yml")["jobs"]
        self.gate = self.jobs["all-ci-jobs-passed"]

    def test_it_waits_for_every_other_job_and_always_runs(self):
        self.assertEqual(set(self.gate["needs"]), set(self.jobs) - {"all-ci-jobs-passed"})
        self.assertEqual(list(self.jobs)[-1], "all-ci-jobs-passed")
        self.assertTrue(runs(self.gate["if"], {}, "cancelled"))
        self.assertEqual(self.gate["permissions"], {})
        self.assertEqual(len(self.gate["steps"]), 1)
        self.assertNotIn("uses", self.gate["steps"][0])

    def test_its_name_is_unique_so_one_required_check_means_this_gate(self):
        for workflow in sorted(WORKFLOWS.glob("*.yml")):
            names = [job.get("name") for job in load(workflow.name)["jobs"].values()]
            self.assertEqual(names.count("All CI Jobs Passed"), 1 if workflow.name == "ci.yml" else 0, workflow.name)

    def test_the_failing_step_runs_only_for_a_failed_or_cancelled_job(self):
        step = self.gate["steps"][0]
        self.assertIn("exit 1", step["run"])
        for results, fails in [(["success", "success"], False), (["success", "skipped", "skipped"], False), (["success", "failure"], True),
                               (["cancelled", "success"], True), (["skipped", "failure", "cancelled"], True)]:
            needs = {f"job{index}": {"result": result} for index, result in enumerate(results)}
            with self.subTest(results=results):
                self.assertEqual(job_runs(self.gate["if"], {"needs": needs}, results), True)
                self.assertEqual(runs(step["if"], {"needs": needs}, "success"), fails)

    def test_a_cancelled_run_cannot_leave_the_gate_green(self):
        # In a cancelled run the gate job still runs (always()) with job status cancelled; its failing step must still run.
        needs = {"needs": {"a": {"result": "cancelled"}, "b": {"result": "success"}}}
        self.assertTrue(runs(self.gate["steps"][0]["if"], needs, "cancelled"))
        self.assertTrue(runs(self.gate["steps"][0]["if"], needs, "failure"))
        self.assertFalse(runs(self.gate["steps"][0]["if"], {"needs": {"a": {"result": "success"}}}, "cancelled"))


class TestRecordReleaseCondition(unittest.TestCase):
    """record-release moves the deployed tag only after a successful deploy of an environment that may hold real data (its synthetic_data is not true)."""

    def setUp(self):
        self.job = load("release-environment.yml")["jobs"]["record-release"]

    def runs(self, deploy_result, configuration):
        context = {"needs": {"deploy": {"result": deploy_result}, "host": {"result": "success", "outputs": {"configuration": configuration}}}}
        return job_runs(self.job["if"], context)

    def test_it_needs_the_deploy_and_the_host_job(self):
        self.assertEqual(sorted(self.job["needs"]), ["deploy", "host"])

    def test_only_a_successful_deploy_of_an_environment_that_may_hold_real_data_is_recorded(self):
        for synthetic, absent in ((True, False), (False, False), (None, True)):
            configuration = "{}" if absent else json.dumps({"bmh_synthetic_data": synthetic})
            for result in ("success", "failure", "cancelled", "skipped"):
                with self.subTest(deploy=result, synthetic_data="absent" if absent else synthetic):
                    self.assertEqual(self.runs(result, configuration), result == "success" and synthetic is not True)


class TestExplainProdHold(unittest.TestCase):
    def reason(self, **env):
        with tempfile.TemporaryDirectory(prefix="prod-hold-") as directory:
            summary = Path(directory) / "summary"
            summary.touch()
            clean = {key: value for key, value in os.environ.items() if not key.startswith(("STAGING_", "IMAGES_", "REHEARSAL_"))}
            result = subprocess.run(["bash", str(ROOT / "scripts/ci/explain_prod_hold.sh")], capture_output=True, text=True,
                                    env=dict(clean, GITHUB_STEP_SUMMARY=str(summary), **env))
            self.assertEqual(result.returncode, 0, result.stderr)
            lines = summary.read_text().splitlines()
            self.assertEqual(len(lines), 1)
            return lines[0]

    def test_each_cause_gets_its_own_accurate_line(self):
        for result, words in (("failure", "failed"), ("cancelled", "was cancelled")):
            with self.subTest("staging " + result):
                line = self.reason(STAGING_RESULT=result, IMAGES_RESULT="success", REHEARSAL_REQUIRED="false", STAGING_DEPLOYED="")
                self.assertIn(f"the staging release {words}. Fix staging", line)
        line = self.reason(STAGING_RESULT="skipped", IMAGES_RESULT="success", REHEARSAL_REQUIRED="true", STAGING_DEPLOYED="")
        self.assertIn("did not deploy", line)
        self.assertIn("Infra - Terraform Apply", line)
        self.assertIn("changed since prod last released (tag deployed/prod)", line)
        self.assertIn("re-run the jobs of the LATEST run", line)
        for result, words in (("failure", "failed"), ("skipped", "was skipped"), ("cancelled", "was cancelled"), ("", "did not run")):
            with self.subTest("images " + result):
                line = self.reason(STAGING_RESULT="success", IMAGES_RESULT=result, REHEARSAL_REQUIRED="false", STAGING_DEPLOYED="true")
                self.assertIn(f"image digests were not found (the images job {words})", line)
        line = self.reason(STAGING_RESULT="success", IMAGES_RESULT="success", REHEARSAL_REQUIRED="false", STAGING_DEPLOYED="true")
        self.assertIn("its conditions were not met", line)

    def test_a_failed_staging_wins_over_the_other_causes(self):
        line = self.reason(STAGING_RESULT="failure", IMAGES_RESULT="failure", REHEARSAL_REQUIRED="true", STAGING_DEPLOYED="")
        self.assertIn("the staging release failed", line)
        self.assertNotIn("image digests", line)

    def test_the_job_passes_the_four_values_the_script_reads(self):
        step = next(step for step in load("cd.yml")["jobs"]["prod-not-released"]["steps"] if "run" in step)
        self.assertEqual(step["run"], "bash scripts/ci/explain_prod_hold.sh")
        self.assertEqual(set(step["env"]), {"STAGING_RESULT", "IMAGES_RESULT", "REHEARSAL_REQUIRED", "STAGING_DEPLOYED"})

    def test_the_job_fires_for_a_skipped_prod_release_on_a_push_or_manual_run_but_never_in_a_cancelled_run(self):
        job_if = load("cd.yml")["jobs"]["prod-not-released"]["if"]
        for event, prod, release, status, expected in [("push", "true", "skipped", "success", True), ("push", "true", "success", "success", False),
                                                       ("push", "false", "skipped", "success", False), ("pull_request", "true", "skipped", "success", False),
                                                       ("workflow_dispatch", "true", "skipped", "success", True), ("push", "true", "skipped", "cancelled", False),
                                                       ("push", "true", "skipped", "failure", True)]:
            context = {"github": {"event_name": event}, "needs": {"targets": {"outputs": {"prod": prod}}, "release-prod": {"result": release}}}
            with self.subTest(event=event, prod=prod, release=release, status=status):
                self.assertEqual(runs(job_if, context, status), expected)


if __name__ == "__main__":
    unittest.main()
