"""scripts/backup.sh and scripts/restore.sh against fake docker and aws commands (no Docker, no AWS)."""
import datetime
import fcntl
import gzip
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.support import fake_backup_cli
from tests.support.deploy_harness import OTHER_PIN, PLACEHOLDER_PIN

ROOT = Path(__file__).resolve().parents[3]
KEY = "mysql/daily/bmh-staging-2030-01-01-00-00-3fa9c2d1.sql.gz"
OLD_KEY = "mysql/daily/20300101T000000Z-" + "a" * 32 + ".sql.gz"
DUMP = fake_backup_cli.GOOD_DUMP.encode()


class DatabaseAccountsTests(unittest.TestCase):
    """scripts/database-accounts.sh against a fake docker that answers for the running container, the current configuration and MySQL."""

    RUNNING = {"root": "root-old", "app": "app-old", "backup": "backup-old"}
    DOCKER = r"""#!{python}
import json, os, sys
config = json.load(open(os.environ["FAKE_CONFIG"]))
args = sys.argv[1:]
with open(os.environ["LOG"], "a") as log:
    log.write(json.dumps(args) + "\n")
text = " ".join(args)
if "test -r" in text:
    sys.exit(config["test_status"])
if args[0] == "inspect":
    print(config["mounted"])
elif "my_print_defaults" in text:
    values = config["new" if args[0] == "compose" else "running"]
    account = text.split("/run/secrets/mysql_")[1].split("_cnf")[0]
    print("--user=" + (values.get("user", "bmh") if account == "app" else account))
    print("--password=" + values[account])
elif "-e SELECT 1" in text:
    sys.exit(1 if config["refused"] and config["refused"] in text else 0)
elif "mysql" in args:
    sql = sys.stdin.read()
    with open(os.environ["SQL"], "a") as out:
        out.write(sql)
    if config["sql_error"]:
        sys.stderr.write("ERROR 1396 (HY000): Operation failed near " + sql)
        sys.exit(1)
"""

    def run_accounts(self, mode="prepare", new=None, running=None, mounted="aaaa", planned="bbbb", test_status=0, refused="", sql_error=False):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        work = Path(folder.name)
        (work / "bin").mkdir()
        docker = work / "bin/docker"
        docker.write_text(self.DOCKER.replace("{python}", sys.executable))
        docker.chmod(0o755)
        running = dict(self.RUNNING, **(running or {}))
        (work / "config.json").write_text(json.dumps({"running": running, "new": dict(running, **(new or {})), "mounted": mounted,
                                                       "test_status": test_status, "refused": refused, "sql_error": sql_error}))
        result = subprocess.run(["bash", str(ROOT / "scripts/database-accounts.sh"), mode], capture_output=True, text=True, timeout=30, env=dict(
            os.environ, PATH=f"{work / 'bin'}{os.pathsep}{os.environ['PATH']}", BMH_DB_CONTAINER="db-1", DB_CONFIG_REVISION=planned,
            FAKE_CONFIG=str(work / "config.json"), LOG=str(work / "log"), SQL=str(work / "sql")))
        sql = (work / "sql").read_text() if (work / "sql").exists() else ""
        log = (work / "log").read_text() if (work / "log").exists() else ""
        # No password is ever in a command line or in the output.
        for secret in [*running.values(), *(new or {}).values()]:
            self.assertNotIn(secret, log + result.stdout + result.stderr)
        return result, sql

    def test_an_unchanged_configuration_alters_no_password_but_the_backup_accounts_own(self):
        result, sql = self.run_accounts(planned="aaaa")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("RETAIN CURRENT PASSWORD", sql)
        self.assertNotIn("DISCARD", sql)
        self.assertIn("ALTER USER 'bmh_backup'@'localhost' IDENTIFIED BY 'backup-old';", sql)
        self.assertNotIn("ALTER USER 'root'", sql)

    def test_each_changed_password_keeps_the_running_one_beside_the_new_one(self):
        new = {"root": "root-new", "app": "app-new", "backup": "backup-new"}
        result, sql = self.run_accounts(new=new)
        self.assertEqual(result.returncode, 0, result.stderr)
        for name, account in (("'root'@'localhost'", "root"), ("'bmh'@'%'", "app"), ("'bmh_backup'@'localhost'", "backup")):
            # The running password is made current first, so repeating the step after an interruption cannot lose it.
            self.assertIn(f"ALTER USER {name} IDENTIFIED BY '{account}-old';\nALTER USER {name} IDENTIFIED BY '{account}-new' RETAIN CURRENT PASSWORD;", sql)
        self.assertNotIn("DISCARD", sql)

    def test_quotes_backslashes_and_ampersands_stay_inside_the_sql_string(self):
        result, sql = self.run_accounts(new={"app": "a'b\\c&d"})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("IDENTIFIED BY 'a''b\\\\c&d' RETAIN CURRENT PASSWORD;", sql)

    def test_a_renamed_account_or_a_rotation_before_revisions_changes_nothing(self):
        for label, case, message in (("renamed", {"new": {"user": "other"}}, "db-user changed"),
                                     ("first rollout", {"new": {"app": "app-new"}, "mounted": ""}, "configuration revisions")):
            with self.subTest(label):
                result, sql = self.run_accounts(**case)
                self.assertEqual(result.returncode, 1)
                self.assertIn(message, result.stderr)
                self.assertEqual(sql, "")

    def test_a_refused_statement_reports_only_the_error_code(self):
        result, _ = self.run_accounts(new={"app": "app-new"}, sql_error=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("ERROR 1396 (HY000)", result.stderr)

    def test_old_passwords_are_discarded_only_when_every_account_logs_in(self):
        result, sql = self.run_accounts("finish")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sql.count("DISCARD OLD PASSWORD;"), 3)
        for account in ("mysql_root_cnf", "mysql_app_cnf", "mysql_backup_cnf"):
            with self.subTest(account):
                result, sql = self.run_accounts("finish", refused=account)
                self.assertEqual(result.returncode, 1)
                self.assertIn("no old password was discarded", result.stderr)
                self.assertEqual(sql, "")

    def test_a_container_without_the_password_files_is_left_for_after_its_recreation(self):
        result, sql = self.run_accounts(test_status=1)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("predates the password files", result.stdout)
        self.assertEqual(sql, "")

    def test_docker_failing_to_run_the_check_is_a_failure_not_a_legacy_container(self):
        for status in (125, 126, 127):
            with self.subTest(status=status):
                result, sql = self.run_accounts(test_status=status)
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"docker exec exit status {status}", result.stderr)
                self.assertNotIn("predates", result.stdout)
                self.assertEqual(sql, "")


class BackupScriptTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name)
        (self.work / "bin").mkdir()
        (self.work / "s3").mkdir()
        for name in ("aws", "docker"):
            fake_backup_cli.install(self.work / "bin", name)
        # A copy of the scripts in a fake checkout (the plain layout: the release folder is also the shared one, so .deploy is beside scripts).
        (self.work / "repo/scripts").mkdir(parents=True)
        for script in ("backup.sh", "restore.sh", "lib.sh"):
            shutil.copy(ROOT / "scripts" / script, self.work / "repo/scripts" / script)
        # The host lock is a file the scripts only open; the marker of an entered maintenance window is what restore.sh needs.
        (self.work / "host.lock").touch()
        (self.work / "repo/.deploy").mkdir()
        (self.work / "repo/.deploy/restore-in-progress").touch()
        (self.work / "repo/.env").write_text("DOMAIN='synthetic.example.test'\n")
        self.log = self.work / "log"
        self.env = dict(
            os.environ, PATH=f"{self.work / 'bin'}{os.pathsep}{os.environ['PATH']}",
            FAKE_LOG=str(self.log), FAKE_S3=str(self.work / "s3"), FAKE_IMPORT=str(self.work / "imported.sql"),
            FAKE_TABLES="3", BMH_ENVIRONMENT="staging", BMH_BACKUP_BUCKET="synthetic-bucket",
            BMH_BACKUP_REGION="sa-east-1", BMH_BACKUP_SERVER="synthetic-server", BMH_BACKUP_METRIC_REGION="us-east-1",
            TMPDIR=str(self.work), BMH_LOCK_FILE=str(self.work / "host.lock"),
        )
        self.env.pop("BMH_LOCK_HELD", None)

    def run_script(self, script, *args, **env):
        return subprocess.run(["bash", str(self.work / "repo/scripts" / script), *args], env={**self.env, **env},
                              capture_output=True, text=True, timeout=60)

    def calls(self, tool=None):
        if not self.log.exists():
            return []
        entries = [json.loads(line) for line in self.log.read_text().splitlines()]
        return [e["args"] for e in entries if tool in (None, e["tool"])]

    def uploaded(self):
        return [p.relative_to(self.work / "s3") for p in (self.work / "s3").rglob("*") if p.is_file()]

    def test_daily_uploads_with_the_expected_key_and_publishes_the_metric(self):
        # Kiritimati is UTC+14, so a name made from local time would be a day off.
        result = self.run_script("backup.sh", "daily", TZ="Pacific/Kiritimati")
        self.assertEqual(result.returncode, 0, result.stderr)
        [key] = self.uploaded()
        self.assertRegex(str(key), r"^mysql/daily/bmh-staging-\d{4}(-\d{2}){4}-[a-f0-9]{8}\.sql\.gz$")
        # The time in the name is UTC whatever the server's timezone.
        stamp = datetime.datetime.strptime(str(key)[len("mysql/daily/bmh-staging-"):-len("-3fa9c2d1.sql.gz")], "%Y-%m-%d-%H-%M")
        utc_now = datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        self.assertLess(abs(utc_now - stamp), datetime.timedelta(minutes=5))
        self.assertIn("CREATE TABLE", gzip.decompress((self.work / "s3" / key).read_bytes()).decode())
        upload, metric = self.calls("aws")
        self.assertEqual(upload[:4], ["--profile", "bmh-server-staging", "--region", "sa-east-1"])
        for option in ("--sse", "AES256", "--checksum-algorithm", "SHA256", "s3://synthetic-bucket/" + str(key)):
            self.assertIn(option, upload)
        self.assertEqual(metric[:4], ["--profile", "bmh-server-staging", "--region", "us-east-1"])
        self.assertIn("Environment=staging,Server=synthetic-server", metric)
        self.assertEqual(metric[metric.index("--namespace") + 1], "BMH/Backups")
        self.assertEqual(metric[metric.index("--metric-name") + 1], "BackupHealthy")
        self.assertEqual(metric[metric.index("--value") + 1], "1")
        self.assertEqual(list(self.work.glob("bmh-backup.*")), [])

    def test_the_dump_uses_every_consistency_option(self):
        self.run_script("backup.sh", "manual")
        [dump] = [c for c in self.calls("docker") if "mysqldump" in c]
        for option in ("--defaults-extra-file=/run/secrets/mysql_backup_cnf", "--skip-masking-policies", "--single-transaction", "--quick", "--routines", "--triggers", "--events",
                       "--hex-blob", "--no-tablespaces", "--set-gtid-purged=OFF", "--default-character-set=utf8mb4"):
            self.assertIn(option, dump)
        self.assertEqual(dump[-1], "bmh_db")

    def test_backup_logs_in_with_its_own_option_file_and_restore_with_the_root_one_and_no_password_is_in_a_command(self):
        self.run_script("backup.sh", "manual")
        (self.work / "s3/mysql/manual").mkdir(parents=True, exist_ok=True)
        key = [p for p in self.uploaded()][0]
        self.run_script("restore.sh", str(key), FAKE_TABLES="0", AWS_PROFILE="operator-restore")
        commands = [c for c in self.calls("docker") if c[0] == "exec" and c[2] != "test"]
        self.assertTrue(commands)
        backup_calls = [c for c in commands if "--defaults-extra-file=/run/secrets/mysql_backup_cnf" in c]
        restore_calls = [c for c in commands if "--defaults-extra-file=/run/secrets/mysql_root_cnf" in c]
        self.assertTrue(backup_calls and restore_calls)
        self.assertEqual(len(backup_calls) + len(restore_calls), len(commands))
        for call in commands:
            self.assertFalse([a for a in call if a.startswith(("--password", "-p", "--user")) or "MYSQL_PWD" in a], call)

    def test_a_database_container_that_predates_the_password_files_is_still_backed_up_with_its_own_root_password(self):
        result = self.run_script("backup.sh", "manual", FAKE_NO_SECRETS="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.uploaded()), 1)
        [dump] = [c for c in self.calls("docker") if "mysqldump" in c]
        self.assertIn("--user=root", dump)
        self.assertFalse([a for a in dump if "--password" in a or a.startswith("-p")])

    def test_a_failed_table_count_stops_a_pre_migration_backup_instead_of_skipping_it(self):
        result = self.run_script("backup.sh", "pre-migration", FAKE_QUERY_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("no tables", result.stdout)
        self.assertEqual(self.calls("aws"), [])
        self.assertEqual(self.uploaded(), [])
        self.assertNotEqual(self.run_script("backup.sh", "pre-migration", FAKE_TABLES="many").returncode, 0)

    def test_daily_needs_the_metric_settings_before_dumping(self):
        for name in ("BMH_BACKUP_SERVER", "BMH_BACKUP_METRIC_REGION"):
            with self.subTest(name=name):
                result = self.run_script("backup.sh", "daily", **{name: ""})
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(any("mysqldump" in c for c in self.calls("docker")))
        self.assertEqual(self.run_script("backup.sh", "manual", BMH_BACKUP_SERVER="").returncode, 0)

    def test_the_project_label_is_looked_up_in_lower_case(self):
        self.run_script("backup.sh", "manual", COMPOSE_PROJECT_NAME="Synthetic-Project")
        [ps] = [c for c in self.calls("docker") if c[0] == "ps"]
        self.assertIn("label=com.docker.compose.project=synthetic-project", ps)

    def test_pre_migration_and_manual_upload_without_a_metric(self):
        for kind in ("pre-migration", "manual"):
            with self.subTest(kind=kind):
                self.log.unlink(missing_ok=True)
                result = self.run_script("backup.sh", kind)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(any(f"s3://synthetic-bucket/mysql/{kind}/" in " ".join(c) for c in self.calls("aws")))
                self.assertFalse(any("cloudwatch" in c for c in self.calls("aws")))

    def test_pre_migration_skips_an_empty_database_but_manual_does_not(self):
        result = self.run_script("backup.sh", "pre-migration", FAKE_TABLES="0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.calls("aws"), [])
        self.assertEqual(self.uploaded(), [])
        self.assertEqual(self.run_script("backup.sh", "manual", FAKE_TABLES="0").returncode, 0)
        self.assertEqual(len(self.uploaded()), 1)

    def test_a_bad_dump_is_refused_and_nothing_is_uploaded(self):
        for mode in ("truncated", "no-tables", "fail", "fail-after-output"):
            with self.subTest(mode=mode):
                result = self.run_script("backup.sh", "daily", FAKE_DUMP=mode)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.calls("aws"), [])
                self.assertEqual(self.uploaded(), [])

    def test_a_table_that_is_not_innodb_stops_the_backup_before_it_dumps_or_uploads_anything(self):
        for kind in ("daily", "pre-migration", "manual"):
            with self.subTest(kind=kind):
                result = self.run_script("backup.sh", kind, FAKE_NON_INNODB="2")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("do not use InnoDB", result.stderr)
                self.assertEqual(self.calls("aws"), [])
                self.assertFalse([c for c in self.calls("docker") if "mysqldump" in c])
        # An answer that is not a number is a failed check, not a pass.
        self.assertNotEqual(self.run_script("backup.sh", "manual", FAKE_NON_INNODB="many").returncode, 0)

    def test_a_failed_upload_publishes_no_metric(self):
        result = self.run_script("backup.sh", "daily", FAKE_AWS_FAIL="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(self.calls("aws")), 1)

    def test_an_unknown_kind_and_missing_settings_are_refused(self):
        self.assertEqual(self.run_script("backup.sh", "weekly").returncode, 2)
        self.assertNotEqual(self.run_script("backup.sh", "daily", BMH_BACKUP_BUCKET="").returncode, 0)
        self.assertEqual(self.calls(), [])

    def restore_setup(self):
        (self.work / "s3" / "mysql/daily").mkdir(parents=True)
        (self.work / "s3" / KEY).write_bytes(gzip.compress(DUMP))

    def test_restore_imports_into_an_empty_database_with_the_operator_profile(self):
        self.restore_setup()
        result = self.run_script("restore.sh", KEY, FAKE_TABLES="0", AWS_PROFILE="operator-restore")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.work / "imported.sql").read_bytes(), DUMP)
        [download] = self.calls("aws")
        self.assertNotIn("--profile", download)
        self.assertIn("s3://synthetic-bucket/" + KEY, download)
        self.assertEqual(list(self.work.glob("bmh-restore.*")), [])

    def test_restore_refuses_a_non_empty_database_before_downloading(self):
        self.restore_setup()
        result = self.run_script("restore.sh", KEY, FAKE_TABLES="3", AWS_PROFILE="operator-restore")
        self.assertEqual(result.returncode, 1)
        self.assertIn("not empty", result.stderr)
        self.assertEqual(self.calls("aws"), [])
        self.assertFalse((self.work / "imported.sql").exists())

    def test_restore_stops_when_the_table_count_fails_or_the_import_fails(self):
        self.restore_setup()
        failed = self.run_script("restore.sh", KEY, FAKE_QUERY_FAIL="1", AWS_PROFILE="operator-restore")
        self.assertNotEqual(failed.returncode, 0)
        self.assertEqual(self.calls("aws"), [])
        self.assertFalse((self.work / "imported.sql").exists())
        broken = self.run_script("restore.sh", KEY, FAKE_TABLES="0", FAKE_IMPORT_FAIL="1", AWS_PROFILE="operator-restore")
        self.assertEqual(broken.returncode, 1)
        self.assertIn("partly restored", broken.stderr)

    def test_the_environment_must_be_prod_or_staging(self):
        self.assertNotEqual(self.run_script("backup.sh", "manual", BMH_ENVIRONMENT="dev").returncode, 0)
        self.assertEqual(self.uploaded(), [])

    def test_two_backups_in_one_minute_get_different_keys(self):
        self.run_script("backup.sh", "manual")
        self.run_script("backup.sh", "manual")
        self.assertEqual(len(self.uploaded()), 2)

    def test_the_key_names_the_environment(self):
        self.assertEqual(self.run_script("backup.sh", "manual", BMH_ENVIRONMENT="prod").returncode, 0)
        [key] = self.uploaded()
        self.assertRegex(str(key), r"^mysql/manual/bmh-prod-\d{4}(-\d{2}){4}-[a-f0-9]{8}\.sql\.gz$")

    def test_restore_accepts_the_new_and_the_old_key_shape(self):
        for key in (KEY, OLD_KEY,
                    "mysql/pre-migration/bmh-prod-2030-12-31-23-59-3fa9c2d1.sql.gz",
                    "mysql/manual/bmh-staging-2030-01-01-00-00-3fa9c2d1.sql.gz"):
            with self.subTest(key=key):
                (self.work / "s3" / key).parent.mkdir(parents=True, exist_ok=True)
                (self.work / "s3" / key).write_bytes(gzip.compress(DUMP))
                result = self.run_script("restore.sh", key, FAKE_TABLES="0", AWS_PROFILE="x")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((self.work / "imported.sql").read_bytes(), DUMP)

    def test_restore_refuses_keys_of_the_wrong_shape(self):
        self.restore_setup()
        for key in ("mysql/weekly/20300101T000000Z-" + "a" * 32 + ".sql.gz",
                    "mysql/daily/20300101T000000Z-" + "A" * 32 + ".sql.gz",
                    "mysql/daily/20300101T000000Z-" + "a" * 31 + ".sql.gz",
                    "mysql/weekly/bmh-staging-2030-01-01-00-00-3fa9c2d1.sql.gz",
                    "mysql/daily/bmh-staging-2030-01-01-00-00-00-3fa9c2d1.sql.gz",
                    "mysql/daily/bmh-staging-2030-01-01-00-00-3FA9C2D1.sql.gz",
                    "mysql/daily/bmh-staging-2030-01-01-00-00-3fa9c2d.sql.gz",
                    "mysql/daily/bmh-staging-2030-01-01-00-00-3fa9c2d1a.sql.gz",
                    "mysql/daily/bmh-dev-2030-01-01-00-00-3fa9c2d1.sql.gz",
                    "mysql/daily/bmh-Staging-2030-01-01-00-00-3fa9c2d1.sql.gz",
                    "mysql/daily/BMH-staging-2030-01-01-00-00-3fa9c2d1.sql.gz",
                    "mysql/daily/bmh-staging-2030-1-01-00-00-3fa9c2d1.sql.gz",
                    "mysql/daily/bmh-staging-2030-01-01-00-00-3fa9c2d1.sql",
                    "mysql/daily/../daily/bmh-staging-2030-01-01-00-00-3fa9c2d1.sql.gz",
                    "mysql/daily/bmh-staging-2030-01-01-00-00-3fa9c2d1.sql.gz/../x.sql.gz",
                    "mysql/daily/x/bmh-staging-2030-01-01-00-00-3fa9c2d1.sql.gz",
                    "other/daily/bmh-staging-2030-01-01-00-00-3fa9c2d1.sql.gz",
                    "x/mysql/daily/bmh-staging-2030-01-01-00-00-3fa9c2d1.sql.gz",
                    "mysql/daily/bmh-staging-2030-01-01-00-00-3fa9c2d1.sql.gz\n"):
            with self.subTest(key=key):
                result = self.run_script("restore.sh", key, FAKE_TABLES="0", AWS_PROFILE="x")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Not a backup key", result.stderr)
                self.assertEqual(self.calls("aws"), [])

    def test_restore_needs_a_profile_and_a_backup_key(self):
        self.restore_setup()
        env = {k: v for k, v in self.env.items() if k != "AWS_PROFILE"}
        self.env = env
        self.assertNotEqual(self.run_script("restore.sh", KEY, FAKE_TABLES="0").returncode, 0)
        self.assertNotEqual(self.run_script("restore.sh", "../etc/passwd", FAKE_TABLES="0", AWS_PROFILE="x").returncode, 0)
        self.assertEqual(self.calls("aws"), [])

    def local_dump(self, content=DUMP, name="move.sql.gz"):
        path = self.work / name
        path.write_bytes(gzip.compress(content))
        return str(path)

    def test_restore_refuses_a_bad_download_before_importing(self):
        (self.work / "s3" / "mysql/daily").mkdir(parents=True)
        (self.work / "s3" / KEY).write_bytes(b"not gzip")
        result = self.run_script("restore.sh", KEY, FAKE_TABLES="0", AWS_PROFILE="operator-restore")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.work / "imported.sql").exists())

    def test_restore_imports_a_local_file_with_no_aws_settings(self):
        env = {k: v for k, v in self.env.items() if k not in ("AWS_PROFILE", "BMH_BACKUP_BUCKET", "BMH_BACKUP_REGION")}
        self.env = env
        path = self.local_dump()
        result = self.run_script("restore.sh", path, FAKE_TABLES="0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.work / "imported.sql").read_bytes(), DUMP)
        self.assertEqual(self.calls("aws"), [])
        # Read in place: nothing is copied, and the operator's file stays.
        self.assertTrue(Path(path).exists())
        self.assertEqual(list(self.work.glob("bmh-restore.*")), [])

    def test_restore_refuses_an_incomplete_or_other_schema_dump_before_importing(self):
        complete = fake_backup_cli.GOOD_DUMP
        for name, content in {
            "truncated": complete.replace("-- Dump completed on 2030-01-01\n", ""),
            "no tables": "-- header\n-- Dump completed on 2030-01-01\n",
            "use": "USE `other`;\n" + complete,
            "create database": "CREATE DATABASE `other`;\n" + complete,
        }.items():
            with self.subTest(name=name):
                result = self.run_script("restore.sh", self.local_dump(content.encode()), FAKE_TABLES="0")
                self.assertEqual(result.returncode, 1)
                self.assertIn("Nothing was restored", result.stderr)
                self.assertFalse((self.work / "imported.sql").exists())
        result = self.run_script("restore.sh", self.local_dump(b""), FAKE_TABLES="0")
        self.assertEqual(result.returncode, 1)
        (self.work / "garbage.sql.gz").write_bytes(b"not gzip")
        result = self.run_script("restore.sh", str(self.work / "garbage.sql.gz"), FAKE_TABLES="0")
        self.assertEqual(result.returncode, 1)
        self.assertFalse((self.work / "imported.sql").exists())

    def test_a_relative_path_is_a_key_and_a_missing_local_file_is_refused(self):
        self.local_dump()
        result = self.run_script("restore.sh", "move.sql.gz", FAKE_TABLES="0", AWS_PROFILE="x")
        self.assertIn("Not a backup key", result.stderr)
        result = self.run_script("restore.sh", str(self.work / "missing.sql.gz"), FAKE_TABLES="0")
        self.assertIn("Cannot read the dump file", result.stderr)
        self.assertEqual(self.calls("aws"), [])
        self.assertFalse((self.work / "imported.sql").exists())

    def test_restore_refuses_a_non_empty_database_for_a_local_file_too(self):
        result = self.run_script("restore.sh", self.local_dump(), FAKE_TABLES="3")
        self.assertEqual(result.returncode, 1)
        self.assertIn("not empty", result.stderr)
        self.assertFalse((self.work / "imported.sql").exists())

    def test_restore_refuses_while_anything_that_writes_to_the_database_runs(self):
        for services in ("web", "scheduler", "phpmyadmin", "db,redis,web,nginx"):
            with self.subTest(services):
                result = self.run_script("restore.sh", self.local_dump(), FAKE_TABLES="0", FAKE_RUNNING_SERVICES=services)
                self.assertEqual(result.returncode, 1)
                self.assertIn("The application is still running", result.stderr)
                self.assertFalse((self.work / "imported.sql").exists())

    def test_restore_ignores_the_services_that_do_not_write(self):
        result = self.run_script("restore.sh", self.local_dump(), FAKE_TABLES="0", FAKE_RUNNING_SERVICES="db,redis,nginx")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_a_flock_that_cannot_run_is_not_reported_as_a_running_deploy(self):
        (self.work / "bin/flock").write_text("#!/bin/sh\nexit 127\n")
        (self.work / "bin/flock").chmod(0o755)
        result = self.run_script("restore.sh", self.local_dump(), FAKE_TABLES="0")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Could not take the host lock", result.stderr)
        self.assertNotIn("holds the host lock", result.stderr)

    def test_a_metric_failure_after_the_upload_keeps_the_backup_and_exits_70(self):
        result = self.run_script("backup.sh", "daily", FAKE_METRIC_FAIL="1", BMH_METRIC_RETRY_DELAY="0")
        self.assertEqual(result.returncode, 70)
        self.assertEqual(len(self.uploaded()), 1)
        self.assertIn("could not be published", result.stderr)
        self.assertEqual(sum("cloudwatch" in call for call in self.calls("aws")), 3)

    def test_restore_refuses_while_a_deploy_holds_the_lock(self):
        with open(self.work / "host.lock") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = self.run_script("restore.sh", self.local_dump(), FAKE_TABLES="0")
        self.assertEqual(result.returncode, 1)
        self.assertIn("holds the host lock", result.stderr)
        self.assertEqual(self.calls("docker"), [])
        self.assertFalse((self.work / "imported.sql").exists())

    def test_backup_does_not_wait_for_the_lock_its_parent_holds_but_never_believes_a_claim_alone(self):
        script = str(self.work / "repo/scripts/backup.sh")
        env = {**self.env, "BMH_LOCK_HELD": "1"}
        # Called by deploy.sh: the parent holds the lock (descriptor 9) and the backup inherits it, so it does not wait for itself.
        parent = 'exec 9< "$BMH_LOCK_FILE"; flock -n 9; exec bash "$0" "$@"'
        held = subprocess.run(["bash", "-c", parent, script, "manual"], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(held.returncode, 0, held.stderr)
        # The same claim while someone else holds the lock, or with no descriptor at all, is not believed: the backup waits (the stand-in gives up at once).
        (self.work / "bin/flock").write_text("#!/bin/sh\nexit 1\n")
        (self.work / "bin/flock").chmod(0o755)
        for command in (["bash", script, "manual"], ["bash", "-c", 'exec 9< "$BMH_LOCK_FILE"; exec bash "$0" "$@"', script, "manual"]):
            claimed = subprocess.run(command, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(claimed.returncode, 1)
            self.assertIn("holds the host lock", claimed.stderr)

    def test_a_restore_needs_the_maintenance_window_to_be_entered_first(self):
        (self.work / "repo/.deploy/restore-in-progress").unlink()
        result = self.run_script("restore.sh", self.local_dump(), FAKE_TABLES="0")
        self.assertEqual(result.returncode, 1)
        self.assertIn("restore.sh maintenance-on", result.stderr)
        self.assertFalse((self.work / "imported.sql").exists())

    def test_maintenance_on_writes_the_marker_first_and_stops_every_writer_under_the_lock(self):
        (self.work / "repo/.deploy/restore-in-progress").unlink()
        result = self.run_script("restore.sh", "maintenance-on")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.work / "repo/.deploy/restore-in-progress").exists())
        [stop] = [c for c in self.calls("docker") if "stop" in c]
        self.assertEqual(stop[-3:], ["web", "scheduler", "phpmyadmin"])
        # Nginx's upstream names no container meanwhile, so it also starts (after a reboot) and answers its maintenance page.
        self.assertEqual((self.work / "repo/.deploy/routing/web.conf").read_text(), "server 127.0.0.1:5000;\n")
        # A deploy cannot undo it meanwhile: it refuses while the marker exists (tests/unit/ops/test_deploy_rolling.py).

    def closing_the_site(self, placeholder=False, window_open=False, route="server web:5000;\n", **env):
        """restore.sh maintenance-on with Nginx running and curl answering as configured; returns the result and the calls of docker and curl in order.
        The routing file holds route before it (None: there is none); window_open starts with the restore marker already there."""
        fake_backup_cli.install(self.work / "bin", "curl")
        marker_file = self.work / "repo/.deploy/restore-in-progress"
        marker_file.touch() if window_open else marker_file.unlink(missing_ok=True)
        (self.work / "repo/.deploy/routing").mkdir(parents=True, exist_ok=True)
        routing = self.work / "repo/.deploy/routing/web.conf"
        routing.write_text(route) if route is not None else routing.unlink(missing_ok=True)
        (self.work / "repo/nginx/tls").mkdir(parents=True, exist_ok=True)
        marker = self.work / "repo/nginx/tls/.placeholder"
        marker.write_text(PLACEHOLDER_PIN + "\n") if placeholder else marker.unlink(missing_ok=True)
        self.log.unlink(missing_ok=True)
        result = self.run_script("restore.sh", "maintenance-on", FAKE_NGINX_RUNNING="1", BMH_SMOKE_ATTEMPTS="1", **env)
        return result, self.calls()

    def test_maintenance_on_closes_the_site_and_proves_it_before_stopping_any_writer(self):
        result, calls = self.closing_the_site(FAKE_CURL="maintenance")
        self.assertEqual(result.returncode, 0, result.stderr)
        proof = next(i for i, call in enumerate(calls) if "https://synthetic.example.test/login" in call)
        stop = next(i for i, call in enumerate(calls) if "stop" in call)
        self.assertLess(proof, stop)
        self.assertEqual((self.work / "repo/.deploy/routing/web.conf").read_text(), "server 127.0.0.1:5000;\n")
        # The request names the site and this host's loopback address, and the certificate is verified.
        self.assertIn("synthetic.example.test:443:127.0.0.1", calls[proof])
        self.assertNotIn("--insecure", calls[proof])

    def test_maintenance_on_stops_nothing_and_puts_the_state_back_when_the_maintenance_page_is_not_served(self):
        routing = self.work / "repo/.deploy/routing/web.conf"
        marker = self.work / "repo/.deploy/restore-in-progress"
        for label, env in (("the application answers", {"FAKE_CURL": "app"}), ("nothing answers", {"FAKE_CURL": "down"})):
            for window_open in (False, True):
                with self.subTest(label, window_open=window_open):
                    result, calls = self.closing_the_site(window_open=window_open, **env)
                    self.assertEqual(result.returncode, 1, result.stdout)
                    self.assertIn("Nothing was stopped. Previous routing restored and Nginx reloaded; public HTTP recovery was not verified", result.stderr)
                    self.assertFalse([c for c in calls if "stop" in c])
                    # Routing, marker and Nginx are as they were: the file names the application again and Nginx reloaded it.
                    self.assertEqual(routing.read_text(), "server web:5000;\n")
                    self.assertEqual(marker.exists(), window_open)
                    self.assertGreaterEqual(len([c for c in calls if "reload" in c]), 2)

    def test_maintenance_on_reports_the_state_it_cannot_put_back_and_keeps_the_marker(self):
        # Nginx rejects every configuration: the maintenance route cannot be proven and the previous one cannot be loaded either.
        result, calls = self.closing_the_site(FAKE_CURL="maintenance", FAKE_NGINX_TEST_FAIL="1")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("the previous routing could not be restored and loaded", result.stderr)
        self.assertIn("restore marker stays", result.stderr)
        self.assertFalse([c for c in calls if "stop" in c])
        self.assertTrue((self.work / "repo/.deploy/restore-in-progress").exists())
        self.assertEqual((self.work / "repo/.deploy/routing/web.conf").read_text(), "server web:5000;\n")

    def test_maintenance_on_is_blocked_when_there_is_no_previous_route_to_put_back(self):
        # The routing file is the only record of what Nginx served before; without it nothing can be restored, so the command says so and leaves the marker.
        result, calls = self.closing_the_site(FAKE_CURL="app", route=None)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("could not be restored and loaded", result.stderr)
        self.assertNotIn("Previous routing restored", result.stderr)
        self.assertFalse([c for c in calls if "stop" in c])
        self.assertTrue((self.work / "repo/.deploy/restore-in-progress").exists())

    def test_maintenance_on_verifies_the_certificate_and_skips_it_only_for_the_placeholder_key(self):
        # Verification comes first and an environment variable cannot turn it off. A certificate that fails it is let through only with the marker AND exactly its key
        # (pinned); a trusted certificate beside a stale marker never leaves verification; anything else stops the command before any writer is stopped.
        cases = (("the placeholder", True, PLACEHOLDER_PIN, True),
                 ("a trusted certificate beside a stale marker", True, None, True),
                 ("an untrusted real certificate beside a stale marker", True, OTHER_PIN, False),
                 ("an untrusted certificate and no marker", False, OTHER_PIN, False))
        for label, marker, served, succeeds in cases:
            with self.subTest(label):
                env = {"FAKE_CURL": "maintenance", "BMH_SMOKE_INSECURE": "1"}   # inherited from somewhere: it changes nothing
                if served:
                    env["FAKE_UNTRUSTED_PIN"] = served
                result, calls = self.closing_the_site(placeholder=marker, **env)
                self.assertEqual(result.returncode == 0, succeeds, result.stderr)
                requests = [call for call in calls if "https://synthetic.example.test/login" in call]
                self.assertTrue(requests)
                for request in requests:
                    if "--insecure" in request:
                        self.assertEqual(request[request.index("--pinnedpubkey") + 1], PLACEHOLDER_PIN, request)
                # The pinned retry is made whenever the marker names a key and verification failed; it succeeds only for the certificate with that key.
                self.assertEqual(any("--insecure" in request for request in requests), bool(served and marker))
                if not succeeds:
                    self.assertFalse([c for c in calls if "stop" in c])
                    self.assertIn("curl: (", result.stderr)   # curl's own reason is shown

    def test_a_failed_import_leaves_the_application_stopped_and_the_marker_in_place(self):
        result = self.run_script("restore.sh", self.local_dump(), FAKE_TABLES="0", FAKE_IMPORT_FAIL="1")
        self.assertEqual(result.returncode, 1)
        self.assertIn("maintenance is still on", result.stderr)
        self.assertTrue((self.work / "repo/.deploy/restore-in-progress").exists())
        self.assertFalse([c for c in self.calls("docker") if "up" in c or "start" in c])


class BackupUnitTests(unittest.TestCase):
    """The systemd service: what it runs, how it waits for a deploy, and the limits it keeps."""

    def setUp(self):
        import configparser
        self.unit = configparser.ConfigParser(strict=False, interpolation=None)
        self.unit.optionxform = str
        self.unit.read(ROOT / "deploy/systemd/bmh-backup@.service")

    def test_it_runs_backup_sh_daily_from_the_active_release_which_takes_the_host_lock_itself(self):
        command = self.unit["Service"]["ExecStart"].split()
        self.assertEqual(command, ["/opt/bmh-forms-app/current/scripts/backup.sh", "daily"])

    def test_it_keeps_its_limits_and_sandbox(self):
        service = self.unit["Service"]
        for key, value in {"CPUQuota": "25%", "MemoryMax": "256M", "Nice": "10", "NoNewPrivileges": "true",
                           "PrivateTmp": "true", "ProtectSystem": "strict", "ProtectHome": "read-only",
                           "UMask": "0077"}.items():
            self.assertEqual(service[key], value, key)
        self.assertEqual(service["EnvironmentFile"], "/opt/bmh-forms-app/.deploy/environment")
        self.assertNotIn("ReadWritePaths", service, "the backup writes nothing under the shared folder; the lock is in /run/lock")
        # 30 minutes of waiting for a deploy plus the 45 minutes the dump had before.
        self.assertEqual(service["TimeoutStartSec"], "75min")
        # Docker restarting must fail the dump and let Restart= retry it, not stop the unit; a stored backup is never dumped again.
        self.assertIn("docker.service", self.unit["Unit"]["Wants"].split())
        self.assertNotIn("Requires", self.unit["Unit"])
        self.assertEqual(service["RestartPreventExitStatus"], "70")


if __name__ == "__main__":
    unittest.main()
