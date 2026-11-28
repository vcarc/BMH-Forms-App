"""The release rules of cd.yml and the gate of ci.yml, run through a GitHub-expression evaluator on the workflows' own text; no network.

Run from the repo root with `python -m unittest discover -s tests/infra -t .`.
"""
from pathlib import Path
import re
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


class TestReleaseConditions(unittest.TestCase):
    """The real `if` of the jobs that decide what a run does, evaluated on named scenarios. Prod is released only by hand; a push or a pull request never reaches it."""

    # (event, environment input, action input, images result) -> (publish runs, staging released, prod released)
    SCENARIOS = [
        ("push", "", "", "success", True, True, False),
        ("push", "", "", "failure", True, False, False),
        ("push", "", "", "skipped", True, False, False),
        ("pull_request", "", "", "skipped", False, True, False),
        ("workflow_dispatch", "staging", "Build & Deploy", "success", True, True, False),
        ("workflow_dispatch", "staging", "Deploy Existing Image", "success", False, True, False),
        ("workflow_dispatch", "staging", "Deploy Existing Image", "skipped", False, False, False),
        ("workflow_dispatch", "prod", "Deploy Existing Image", "success", False, False, True),
        ("workflow_dispatch", "prod", "Deploy Existing Image", "failure", False, False, False),
        ("workflow_dispatch", "prod", "Build & Deploy", "success", False, False, True),
    ]

    def setUp(self):
        self.jobs = load("cd.yml")["jobs"]

    def context(self, event, environment, action, images, ref="refs/heads/main"):
        return {"github": {"event_name": event, "ref": ref}, "inputs": {"environment": environment, "action": action},
                "needs": {"images": {"result": images}, "publish": {"result": "success"}}}

    def test_each_scenario_decides_publish_staging_and_prod(self):
        for event, environment, action, images, publishes, staging, prod in self.SCENARIOS:
            with self.subTest(event=event, environment=environment, action=action, images=images):
                context = self.context(event, environment, action, images)
                self.assertEqual(runs(self.jobs["publish"]["if"], context), publishes)
                self.assertEqual(runs(self.jobs["release-staging"]["if"], context), staging)
                self.assertEqual(runs(self.jobs["release-prod"]["if"], context), prod)

    def test_a_cancelled_run_releases_nothing(self):
        context = self.context("push", "", "", "success")
        for name in ("release-staging", "release-prod"):
            self.assertFalse(runs(self.jobs[name]["if"], context, "cancelled"), name)

    def test_nothing_is_published_from_another_branch(self):
        context = self.context("push", "", "", "success", ref="refs/heads/other")
        self.assertFalse(runs(self.jobs["publish"]["if"], context))

    def test_the_images_job_waits_for_a_published_or_skipped_publish_and_never_runs_on_a_pull_request(self):
        for event, publish, expected in [("push", "success", True), ("push", "skipped", True), ("push", "failure", False), ("pull_request", "skipped", False),
                                         ("workflow_dispatch", "success", True)]:
            context = {"github": {"event_name": event}, "needs": {"publish": {"result": publish}}}
            with self.subTest(event=event, publish=publish):
                self.assertEqual(runs(self.jobs["images"]["if"], context), expected)


class TestRunName(unittest.TestCase):
    def title(self, event, **inputs):
        context = {"github": {"event_name": event, "event": {"pull_request": {"number": 12}}}, "inputs": inputs}
        return interpolate(load("cd.yml")["run-name"], context)

    def test_each_event_gets_its_title(self):
        self.assertEqual(self.title("pull_request"), "PR #12 → staging: Terraform Plan")
        self.assertEqual(self.title("push"), "main → staging: Build & Deploy")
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


if __name__ == "__main__":
    unittest.main()
