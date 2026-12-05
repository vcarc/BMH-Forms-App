"""Offline doubles of `aws` and `docker` for the backup and restore script tests.

Install one with install(directory, name): a wrapper named `aws` or `docker` that runs this file.
Every call is appended to $FAKE_LOG as one JSON line. Nothing here touches the network.

aws    `s3 cp` copies between a local file and the folder $FAKE_S3; `cloudwatch put-metric-data` only logs.
docker `ps` prints one container id (with --format, the services in $FAKE_RUNNING_SERVICES, comma separated); `exec` plays MySQL: the number of tables is $FAKE_TABLES, mysqldump
       prints a dump chosen by $FAKE_DUMP (good, truncated, no-tables, fail, fail-after-output), and an import is saved to $FAKE_IMPORT.
       $FAKE_QUERY_FAIL makes a table count fail and $FAKE_IMPORT_FAIL makes the import fail.
       With $FAKE_NGINX_RUNNING Nginx counts as running (no worker processes to wait for) and `nginx -t` fails when $FAKE_NGINX_TEST_FAIL is set.
curl   Plays the public check that restore.sh and deploy.sh make of Nginx on this host (`-D FILE` receives the headers): $FAKE_CURL is `maintenance` (503 with
       Retry-After, as Nginx's own page), `app` (200 with the application's release header) or `down` (no answer).
"""
import json
import os
import shutil
import sys
from pathlib import Path

GOOD_DUMP = "-- header\nCREATE TABLE t (id INT);\nINSERT INTO t VALUES (1);\n-- Dump completed on 2030-01-01\n"


def install(directory, name):
    """Write the wrapper `directory/name` and return its path."""
    path = Path(directory) / name
    path.write_text(f"#!{sys.executable}\nimport sys\nsys.path.insert(0, {str(Path(__file__).parent)!r})\n"
                    f"import fake_backup_cli\nfake_backup_cli.TOOLS[{name!r}](sys.argv[1:])\n")
    path.chmod(0o755)
    return path


def log(entry):
    with open(os.environ["FAKE_LOG"], "a") as output:
        output.write(json.dumps(entry) + "\n")


def fake_aws(args):
    log({"tool": "aws", "args": args})
    if os.environ.get("FAKE_AWS_FAIL") or (os.environ.get("FAKE_METRIC_FAIL") and "cloudwatch" in args):
        sys.exit(1)
    if "s3" in args:
        source, target = args[args.index("cp") + 1:args.index("cp") + 3]
        remote = Path(os.environ["FAKE_S3"])
        if target.startswith("s3://"):
            destination = remote / target.split("/", 3)[3]
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
        else:
            shutil.copyfile(remote / source.split("/", 3)[3], target)


def fake_curl(args):
    log({"tool": "curl", "args": args})
    mode = os.environ.get("FAKE_CURL", "down")
    if mode == "down":
        sys.exit(7)
    # FAKE_UNTRUSTED_PIN: Nginx serves an untrusted certificate with this public key (unset: a trusted one). curl fails verification (60) unless told to skip it,
    # and then still fails (90) when it is pinned to another key.
    served = os.environ.get("FAKE_UNTRUSTED_PIN")
    if served:
        if "--insecure" not in args:
            sys.stderr.write("curl: (60) SSL certificate problem: self-signed certificate\n")
            sys.exit(60)
        if "--pinnedpubkey" in args and args[args.index("--pinnedpubkey") + 1] != served:
            sys.stderr.write("curl: (90) SSL: public key does not match pinned public key\n")
            sys.exit(90)
    headers = "HTTP/2 503\r\nretry-after: 120\r\ncache-control: no-store\r\n\r\n" if mode == "maintenance" else "HTTP/2 200\r\nx-bmh-release: r\r\n\r\n"
    if "-D" in args:
        Path(args[args.index("-D") + 1]).write_text(headers)


def fake_docker(args):
    log({"tool": "docker", "args": args})
    if os.environ.get("FAKE_NGINX_RUNNING") and "nginx" in args:
        if "exec" in args:  # `nginx -t`, `nginx -s reload`, or the list of Nginx's worker processes (none to wait for)
            sys.exit(1 if os.environ.get("FAKE_NGINX_TEST_FAIL") and "-t" in args else 0)
        if "ps" in args:  # `compose ps -q --status running nginx`
            print("fakenginx")
            return
    if args[0] == "ps":
        if "--format" in args:  # the services of the other running containers of the project, one per line
            print(os.environ.get("FAKE_RUNNING_SERVICES", "").replace(",", "\n"), end="")
        else:
            print("fakecontainer")
        return
    # `docker exec [-i] CONTAINER COMMAND --defaults-extra-file=... ARGS...`
    rest = args[1:]
    if rest and rest[0] == "-i":
        rest = rest[1:]
    command = rest[1:]
    if command[:2] == ["sh", "-c"]:  # sh -c SCRIPT sh COMMAND...: the root password of a container that predates the password files
        command = command[4:]
    elif command[:1] == ["test"]:  # test -r /run/secrets/...: FAKE_NO_SECRETS plays a container that predates the password files
        sys.exit(1 if os.environ.get("FAKE_NO_SECRETS") else 0)
    if command[0] == "mysql" and "--execute" in command:
        if os.environ.get("FAKE_QUERY_FAIL"):
            sys.exit(1)
        # The question about storage engines is answered by FAKE_NON_INNODB (default: every table is InnoDB); any other query is a table count.
        print(os.environ.get("FAKE_NON_INNODB", "0") if "engine" in " ".join(command) else os.environ.get("FAKE_TABLES", "0"))
    elif command[0] == "mysql":
        if os.environ.get("FAKE_IMPORT_FAIL"):
            sys.exit(1)
        Path(os.environ["FAKE_IMPORT"]).write_bytes(sys.stdin.buffer.read())
    elif command[0] == "mysqldump":
        mode = os.environ.get("FAKE_DUMP", "good")
        if mode == "fail":
            sys.exit(2)
        if mode == "fail-after-output":
            sys.stdout.write(GOOD_DUMP)
            sys.stdout.flush()
            sys.exit(2)
        sys.stdout.write({"good": GOOD_DUMP,
                          "truncated": GOOD_DUMP.replace("-- Dump completed on 2030-01-01\n", ""),
                          "no-tables": "-- header\n-- Dump completed on 2030-01-01\n"}[mode])


TOOLS = {"aws": fake_aws, "docker": fake_docker, "curl": fake_curl}
