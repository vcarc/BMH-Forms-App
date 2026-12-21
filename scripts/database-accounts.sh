#!/usr/bin/env bash
# Keeps the MySQL accounts in the state the deploy expects. It makes root local-only, by dropping root@'%' (the image creates it in a database
# initialized before MYSQL_ROOT_HOST=localhost; root@localhost, the container's own socket, is what every script uses). It also creates the account that
# scripts/backup.sh logs in as (bmh_backup), or brings an existing one up to date: its password is the one in
# .deploy/secrets/db-backup-password and its privileges are exactly these, no more:
#   SELECT, SHOW VIEW, TRIGGER, EVENT on bmh_db.*  and  SHOW_ROUTINE on *.*
# That is what a dump with backup.sh's options needs on MySQL 9.7 (--single-transaction needs no lock privilege, --no-tablespaces no PROCESS,
# --skip-masking-policies no access to MySQL's own tables); it cannot change or drop anything.
# MySQL creates its accounts only when its data directory is first initialized, so a database that already exists gets this account here.
# deploy.sh runs it on every deploy; it changes nothing when the account is already right.
# Settings: BMH_DB_CONTAINER (required, the running database container). Logs in as root through the container's own option file (a Compose
# secret), and sends the SQL on standard input, so no password is in a command line.
set -euo pipefail

die() { echo "$*" >&2; exit 1; }

container=${BMH_DB_CONTAINER:?Set BMH_DB_CONTAINER to the running database container.}
secret=${BMH_SECRETS_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/.deploy/secrets}/db-backup-password

[ -r "$secret" ] || die "Cannot read $secret: the server is not configured. Run the Configure step first."
password=$(<"$secret")
# The password goes into SQL text between quotes: only letters and digits are allowed (Configure checks the same).
[[ $password =~ ^[A-Za-z0-9]{20,}$ ]] || die 'The backup password must be at least 20 letters and digits.'

# A database container created before the password files were mounted has none. deploy.sh recreates it from the current definition (after its
# pre-migration backup) and runs this again, so there is nothing to do yet.
# Only test's own "not readable" (1) means that; any other status is Docker failing to run the check.
status=0
docker exec "$container" test -r /run/secrets/mysql_root_cnf || status=$?
case $status in
    0) ;;
    1) echo 'The running database container predates the password files: the backup account is created after it is recreated.'
       exit 0 ;;
    *) die "Could not check the database container for its password files (docker exec exited $status)." ;;
esac

docker exec -i "$container" mysql --defaults-extra-file=/run/secrets/mysql_root_cnf <<SQL
DROP USER IF EXISTS 'root'@'%';
CREATE USER IF NOT EXISTS 'bmh_backup'@'localhost' IDENTIFIED BY '$password';
ALTER USER 'bmh_backup'@'localhost' IDENTIFIED BY '$password';
REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'bmh_backup'@'localhost';
GRANT SELECT, SHOW VIEW, TRIGGER, EVENT ON bmh_db.* TO 'bmh_backup'@'localhost';
GRANT SHOW_ROUTINE ON *.* TO 'bmh_backup'@'localhost';
SQL
echo 'The database accounts are up to date (root is local-only; the backup account is current).'
