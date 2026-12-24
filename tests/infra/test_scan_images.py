"""The finding tracking of scan-images.yml: the real Trivy (pinned in versions.env) applies the accepted findings, and a stand-in gh plays GitHub's issues.

Run from the repo root with `python -m tests.infra`; needs Docker.
"""
import datetime
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

import yaml

from tests.infra.gh_expressions import job_runs, runs

ROOT = Path(__file__).resolve().parents[2]
IMAGES = ("application", "nginx", "mysql", "redis", "certbot", "phpmyadmin")
JOBS = yaml.safe_load((ROOT / ".github/workflows/scan-images.yml").read_text())["jobs"]
FIND = next(step for step in JOBS["scan"]["steps"] if step.get("id") == "outstanding")
TITLE = "Security findings to review"
OSV = "pkg:apk/alpine/busybox@1.37.0-r20"
STDLIB = "pkg:golang/stdlib@v1.24.6"


def problems(text):
    """What is wrong with one accepted-findings file. Trivy itself takes an entry without a version (every version) or without a date (for ever)."""
    data = yaml.safe_load(text)
    if set(data) != {"vulnerabilities"}:
        return ["only vulnerabilities can be accepted"]
    found, last = [], datetime.date.today() + datetime.timedelta(days=90)
    for entry in data["vulnerabilities"]:
        name = entry.get("id")
        if set(entry) - {"paths"} != {"id", "purls", "expired_at", "statement"}:
            found.append(f"{name}: needs exactly id, purls, expired_at and statement (paths is optional)")
            continue
        if not re.fullmatch(r"(CVE-\d{4}-\d{4,}|GHSA(-[0-9a-z]{4}){3})", name):
            found.append(f"{name}: not a CVE or GHSA identifier")
        if not entry["purls"] or not all(re.fullmatch(r"pkg:[a-z]+/[^@\s]+@[^@\s?]+", purl) for purl in entry["purls"]):
            found.append(f"{name}: every package needs its exact version")
        if type(entry["expired_at"]) is not datetime.date or entry["expired_at"] > last:
            found.append(f"{name}: expired_at must be a date at most 90 days ahead")
        if not str(entry["statement"] or "").strip():
            found.append(f"{name}: needs a reason")
    return found


class TestAcceptedFindings(unittest.TestCase):
    def test_every_accepted_finding_names_exact_versions_a_reason_and_a_near_review_date(self):
        files = sorted((ROOT / ".github/accepted-findings").iterdir())
        self.assertEqual([file.name for file in files], sorted(f"{image}.yaml" for image in IMAGES))
        for file in files:
            with self.subTest(file.name):
                self.assertEqual(problems(file.read_text()), [])

    def test_an_entry_that_would_accept_too_much_is_refused(self):
        good = {"id": "CVE-2030-0001", "purls": [OSV], "expired_at": datetime.date.today(), "statement": "why"}
        self.assertEqual(problems(yaml.safe_dump({"vulnerabilities": [good]})), [])
        far = datetime.date.today() + datetime.timedelta(days=91)
        for change in ({"purls": []}, {"purls": ["pkg:apk/alpine/busybox"]}, {"purls": [OSV, "pkg:apk/alpine/zlib"]}, {"expired_at": far}, {"expired_at": None},
                       {"expired_at": "soon"}, {"statement": " "}, {"id": "CVE-*"}, {"expires": good["expired_at"]}):
            with self.subTest(change):
                self.assertTrue(problems(yaml.safe_dump({"vulnerabilities": [{**good, **change}]})))
        for missing in good:
            with self.subTest(missing=missing):
                self.assertTrue(problems(yaml.safe_dump({"vulnerabilities": [{k: v for k, v in good.items() if k != missing}]})))
        self.assertTrue(problems("misconfigurations: []\n"))

    def test_the_gate_and_the_reports_never_read_them(self):
        action = (ROOT / ".github/actions/scan-image/action.yml").read_text()
        self.assertNotIn("ignorefile", action)
        self.assertNotIn("accepted-findings", action)
        # Trivy reads this file from the working folder by itself.
        self.assertEqual([p for p in subprocess.run(["git", "-c", f"safe.directory={ROOT}", "ls-files"], cwd=ROOT, check=True, capture_output=True, text=True).stdout.split()
                          if ".trivyignore" in p], [])


def finding(cve="CVE-2030-0001", purl=OSV, severity="HIGH", fixed="9", path=None):
    name, version = purl.rsplit("/", 1)[1].split("@")
    return {"VulnerabilityID": cve, "PkgName": name, "PkgIdentifier": {"PURL": purl}, "InstalledVersion": version, "Severity": severity,
            **({"FixedVersion": fixed} if fixed else {}), **({"PkgPath": path} if path else {})}


def report(*system, binary=()):
    return {"SchemaVersion": 2, "ArtifactName": "x", "ArtifactType": "container_image", "Results": [
        {"Target": "x (alpine)", "Class": "os-pkgs", "Type": "alpine", "Vulnerabilities": list(system)},
        {"Target": "usr/local/bin/gosu", "Class": "lang-pkgs", "Type": "gobinary", "Vulnerabilities": list(binary)}]}


class TestOutstandingFindings(unittest.TestCase):
    """The step as written, with the real Trivy: exactly what is accepted leaves the list, and only six complete reports make it complete."""

    def find(self, reports=None, accepted=None):
        """Every image has an empty report and accepts nothing unless given; a report of None is missing, and text is written as it is."""
        with tempfile.TemporaryDirectory(prefix="scan-images-") as folder:
            temp = Path(folder)
            (temp / "reports").mkdir()
            (temp / ".github/accepted-findings").mkdir(parents=True)
            for image in IMAGES:
                content = (reports or {}).get(image, report())
                if content is not None:
                    (temp / f"reports/trivy-{image}.json").write_text(content if isinstance(content, str) else json.dumps(content))
                entries = (accepted or {}).get(image, [])
                (temp / f".github/accepted-findings/{image}.yaml").write_text(entries if isinstance(entries, str) else yaml.safe_dump({"vulnerabilities": entries}))
            version = re.search(r"^TRIVY_VERSION=(.+)$", (ROOT / "versions.env").read_text(), re.M).group(1)
            result = subprocess.run(["bash", "-e", "-c", FIND["run"]], cwd=temp, capture_output=True, text=True, timeout=300, env=dict(
                os.environ, RUNNER_TEMP=folder, GITHUB_OUTPUT=str(temp / "output"), TRIVY_VERSION=version))
            output = (temp / "output").read_text() if (temp / "output").exists() else ""
        rows = re.search(r"findings<<END_OF_FINDINGS\n(.*)END_OF_FINDINGS\n", output, re.S)
        return result, rows.group(1).splitlines() if rows else None, "complete=true" in output.splitlines()

    @staticmethod
    def accept(cve="CVE-2030-0001", purl=OSV, days=1, **extra):
        return {"id": cve, "purls": [purl], "expired_at": datetime.date.today() + datetime.timedelta(days=days), "statement": "why", **extra}

    def test_only_the_exact_accepted_finding_leaves_the_list(self):
        other = OSV.replace("busybox", "zlib")
        reports = {
            "application": report(finding()),
            "nginx": report(finding()),   # accepted, but for another image
            "mysql": report(binary=[finding("CVE-2030-0002", STDLIB), finding("CVE-2030-0003", STDLIB)]),
            "redis": report(finding(), finding("CVE-2030-0001", other)),
            "certbot": report(finding("CVE-2030-0004"), finding("CVE-2030-0005")),
            "phpmyadmin": report(finding("CVE-2030-0006", fixed=None), finding("CVE-2030-0007", severity="CRITICAL", fixed=None))}
        accepted = {
            "application": [self.accept()],
            "mysql": [self.accept("CVE-2030-0002", STDLIB, paths=["usr/local/bin/gosu"]), self.accept("CVE-2030-0003", STDLIB, paths=["usr/local/bin/other"])],
            "redis": [self.accept()],
            "certbot": [self.accept("CVE-2030-0004", OSV + "1"), self.accept("CVE-2030-0005", days=-1)]}
        result, rows, complete = self.find(reports, accepted)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(complete)
        self.assertEqual(rows, [
            "| nginx | HIGH | CVE-2030-0001 | busybox 1.37.0-r20 | 9 |",
            "| mysql | HIGH | CVE-2030-0003 | stdlib v1.24.6 | 9 |",
            "| redis | HIGH | CVE-2030-0001 | zlib 1.37.0-r20 | 9 |",
            "| certbot | HIGH | CVE-2030-0004 | busybox 1.37.0-r20 | 9 |",          # another version
            "| certbot | HIGH | CVE-2030-0005 | busybox 1.37.0-r20 | 9 |",          # past its review date
            "| phpmyadmin | CRITICAL | CVE-2030-0007 | busybox 1.37.0-r20 | no fix yet |"])

    def test_nothing_left_is_an_empty_but_complete_list(self):
        result, rows, complete = self.find()
        self.assertEqual((result.returncode, rows, complete), (0, [], True), result.stderr)

    def test_a_missing_or_unusable_report_or_list_is_never_complete(self):
        whole = json.dumps(report())
        cases = {"no report": dict(reports={"phpmyadmin": None}), "cut short": dict(reports={"nginx": whole[:-20]}), "empty file": dict(reports={"redis": ""}),
                 "no results": dict(reports={"mysql": {"SchemaVersion": 2}}),
                 "no system packages": dict(reports={"certbot": {**report(), "Results": report()["Results"][1:]}}),
                 "accepted list Trivy cannot read": dict(accepted={"phpmyadmin": "vulnerabilities: ["})}
        for name, case in cases.items():
            with self.subTest(name):
                result, rows, complete = self.find(**case)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual((rows, complete), (None, False))


FAKE_GH = r"""#!/usr/bin/env python3
import json, os, re, subprocess, sys
args = sys.argv[1:]
body = open(args[args.index('--body-file') + 1]).read() if '--body-file' in args else ''
with open(os.environ['GH_LOG'], 'a') as log:
    log.write(json.dumps({'args': args, 'body': body}) + '\n')
if args[0] == 'api' or args[:2] == ['issue', 'list']:
    answer = os.environ['GH_RUNS' if args[0] == 'api' else 'GH_ISSUES']
    out = subprocess.run(['jq', '-r', args[args.index('--jq') + 1]], input=answer, capture_output=True, text=True, check=True)
    print(out.stdout, end='')
elif args[:2] == ['issue', 'view']:
    print(json.loads(os.environ['GH_ISSUES'])[-1]['body'])
"""


class TestFindingsIssue(unittest.TestCase):
    """The step of the report job as written, against a stand-in gh that answers `issue list` with real jq."""
    ROW = "| mysql | HIGH | CVE-2030-0001 | busybox 1 | 2 |"

    def report(self, findings="", complete="true", body=None, issues=()):
        """With a body, the workflow's own issue #7 is open; issues are others that exist before it."""
        issues = list(issues) + ([{"number": 7, "title": TITLE, "author": {"login": "app/github-actions"}, "body": body}] if body is not None else [])
        with tempfile.TemporaryDirectory(prefix="findings-issue-") as folder:
            temp = Path(folder)
            (temp / "bin").mkdir()
            (temp / "bin/gh").write_text(FAKE_GH)
            (temp / "bin/gh").chmod(0o755)
            [step] = JOBS["report"]["steps"]
            result = subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step["run"]], capture_output=True, text=True, timeout=60, env=dict(
                os.environ, PATH=f"{temp / 'bin'}:{os.environ['PATH']}", GH_LOG=str(temp / "log"), GH_ISSUES=json.dumps(issues), RUNNER_TEMP=folder,
                TITLE=step["env"]["TITLE"], COMPLETE=complete, FINDINGS=findings, ASSIGNEE="owner", RUN_URL="https://example.test/run/9"))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            calls = [json.loads(line) for line in (temp / "log").read_text().splitlines()]
        return [call for call in calls if call["args"][1] in ("create", "edit", "comment", "close", "reopen", "delete")]

    def test_the_first_findings_open_one_issue_assigned_to_the_owner(self):
        [create] = self.report(self.ROW)
        self.assertEqual(create["args"][:4], ["issue", "create", "--title", TITLE])
        self.assertEqual(create["args"][-2:], ["--assignee", "owner"])
        self.assertIn(self.ROW, create["body"])

    def test_the_same_list_updates_the_issue_silently_and_a_changed_one_comments(self):
        [create] = self.report(self.ROW)
        self.assertEqual([call["args"][:3] for call in self.report(self.ROW, body=create["body"])], [["issue", "edit", "7"]])
        edit, comment = self.report(self.ROW + "\n" + self.ROW.replace("0001", "0002"), body=create["body"])
        self.assertEqual((edit["args"][:3], comment["args"][:3]), (["issue", "edit", "7"], ["issue", "comment", "7"]))
        self.assertIn("CVE-2030-0002", edit["body"])

    def test_only_a_complete_scan_with_nothing_left_closes_it(self):
        self.assertEqual([call["args"][:3] for call in self.report(body="x")], [["issue", "close", "7"]])
        self.assertEqual(self.report(), [])

    def test_an_incomplete_scan_neither_edits_nor_closes_and_says_so(self):
        for findings in ("", self.ROW):
            with self.subTest(findings=findings):
                [comment] = self.report(findings, complete="", body="x")
                self.assertEqual(comment["args"][:3], ["issue", "comment", "7"])
                self.assertIn("did not finish", comment["args"][-1])
        [create] = self.report(complete="")
        self.assertEqual(create["args"][:4], ["issue", "create", "--title", TITLE])

    def test_an_issue_somebody_else_opened_with_the_same_title_is_left_alone(self):
        stranger = {"number": 3, "title": TITLE, "author": {"login": "stranger"}, "body": "x"}
        self.assertEqual(self.report(issues=[stranger]), [])
        self.assertEqual([call["args"][:2] for call in self.report(self.ROW, issues=[stranger])], [["issue", "create"]])
        self.assertEqual([call["args"][:3] for call in self.report(body="x", issues=[stranger])], [["issue", "close", "7"]])


class TestIssuePermission(unittest.TestCase):
    def test_only_the_report_job_can_write_and_it_runs_no_code_of_the_repository(self):
        self.assertEqual(JOBS["report"]["permissions"], {"issues": "write"})
        self.assertFalse([step for step in JOBS["report"]["steps"] if "uses" in step])
        self.assertNotIn("write", JOBS["scan"]["permissions"].values())
        # Nothing from the scan is pasted into the script: it arrives as environment variables.
        self.assertNotIn("${{", JOBS["report"]["steps"][0]["run"])

    def test_it_runs_after_a_red_or_green_scan_of_main_and_never_for_a_pull_request(self):
        for event, ref, result, expected in (
                ("schedule", "refs/heads/main", "failure", True), ("schedule", "refs/heads/main", "success", True), ("workflow_dispatch", "refs/heads/main", "failure", True),
                ("workflow_dispatch", "refs/heads/change", "success", False), ("pull_request", "refs/pull/1/merge", "failure", False),
                ("pull_request", "refs/heads/main", "success", False), ("schedule", "refs/heads/main", "cancelled", False), ("schedule", "refs/heads/main", "skipped", False)):
            with self.subTest(event=event, ref=ref, result=result):
                context = {"github": {"event_name": event, "ref": ref}, "needs": {"scan": {"result": result}}}
                self.assertEqual(job_runs(JOBS["report"]["if"], context), expected)
        for event, expected in (("schedule", True), ("pull_request", False)):
            self.assertEqual(runs(FIND["if"], {"github": {"event_name": event}}, "failure"), expected)
