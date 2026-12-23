#!/usr/bin/env bash
# Keeps the MySQL accounts in the state the deploy expects, and rotates their passwords without breaking the containers that run.
#
# MySQL creates its accounts only when its data directory is first initialized, so a changed password reaches an existing database only here. The running
# database container still mounts the option files it was created with (the "running" passwords); the files of the release's current revision hold the new ones.
#   prepare  before anything is recreated. For each account whose password changed, the new one is added and the running one is kept beside it (MySQL's dual
#            passwords), so the running application, the health check, the backups and a rollback keep working. It also makes root local-only, by dropping
#            root@'%' (the image creates it in a database initialized before MYSQL_ROOT_HOST=localhost), and creates or updates the backup account
#            (bmh_backup: SELECT, SHOW VIEW, TRIGGER, EVENT on bmh_db.* and SHOW_ROUTINE on *.*, what backup.sh's dump needs; it cannot change anything).
#   finish   after the release serves. Once every account logs in with the password the database container now mounts, the old passwords are discarded.
# Both can be run again at any point, also after being interrupted: every change first sets the running password as the current one, so it is never lost.
# No password is in a command line or in any output: they are read from the option files and sent on standard input.
# Settings: BMH_DB_CONTAINER (required, the running database container). Run by deploy.sh, which holds the host lock.
# Usage: bash scripts/database-accounts.sh prepare|finish
set -euo pipefail
# shellcheck source=scripts/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

mode=${1:-}
case "$mode" in prepare | finish) ;; *) die 'Usage: scripts/database-accounts.sh prepare|finish' ;; esac
container=${BMH_DB_CONTAINER:?Set BMH_DB_CONTAINER to the running database container.}
bmh_locate
bmh_compose_files

# A database container created before the password files were mounted has none. deploy.sh recreates it from the current definition (after its
# pre-migration backup) and runs this again, so there is nothing to do yet.
status=0
docker exec "$container" test -r /run/secrets/mysql_root_cnf || status=$?
case $status in
    0) ;;
    1) echo 'The running database container predates the password files: the backup account is created after it is recreated.'
       exit 0 ;;
    *) die "Could not look into the database container (docker exec exit status $status)." ;;
esac

# Runs the SQL on standard input as root. MySQL quotes the failing statement in its errors, and these statements hold passwords: only the error code is shown.
as_root() {
    local errors
    if ! errors=$(docker exec -i "$container" mysql --defaults-extra-file=/run/secrets/mysql_root_cnf 2>&1 > /dev/null); then
        die "MySQL refused an account statement: $(grep -o '^ERROR [0-9]* ([A-Z0-9]*)' <<< "$errors" || echo 'no error code (is the database running?)')."
    fi
}

if [ "$mode" = finish ]; then
    for account in root app backup; do
        docker exec "$container" mysql "--defaults-extra-file=/run/secrets/mysql_${account}_cnf" --protocol=socket -e 'SELECT 1' > /dev/null 2>&1 ||
            die "The $account account does not log in with its current password, so no old password was discarded. Run the deploy again."
    done
    user=$(docker exec "$container" my_print_defaults --defaults-file=/run/secrets/mysql_app_cnf --show client | sed -n 's/^--user=//p')
    [[ $user =~ ^[A-Za-z0-9_.-]+$ ]] || die 'Could not read the application account name; no old password was discarded.'
    as_root <<SQL
ALTER USER 'root'@'localhost' DISCARD OLD PASSWORD;
ALTER USER '$user'@'%' DISCARD OLD PASSWORD;
ALTER USER 'bmh_backup'@'localhost' DISCARD OLD PASSWORD;
SQL
    echo 'No old database password is accepted any more.'
    exit 0
fi

# The value of user or password in the option file of an account: "running" as the database container mounts it, "new" as the current revision mounts it.
option() {
    local from=$1 account=$2 name=$3 output
    local read=(--defaults-file="/run/secrets/mysql_${account}_cnf" --show client)
    if [ "$from" = running ]; then
        output=$(docker exec "$container" my_print_defaults "${read[@]}") || return 1
    else
        output=$(dc run --rm --no-deps -T --entrypoint my_print_defaults db "${read[@]}") || return 1
    fi
    output=$(sed -n "s/^--$name=//p" <<< "$output")
    [ -n "$output" ] || return 1
    printf '%s' "$output"
}

# The text as an SQL string literal. The replacements are quoted: unquoted, bash gives & in a replacement another meaning.
literal() {
    local text=$1 quote="'" backslash=$'\\'
    text=${text//"$backslash"/"$backslash$backslash"}
    text=${text//"$quote"/"$quote$quote"}
    printf "'%s'" "$text"
}

planned=${DB_CONFIG_REVISION-}
[ -n "${DB_CONFIG_REVISION+set}" ] || [ ! -f "$ROOT/.env" ] || planned=$(sed -n 's/^DB_CONFIG_REVISION=//p' "$ROOT/.env")
mounted=$(docker inspect -f '{{index .Config.Labels "io.bmh.config-revision"}}' "$container") || die 'Could not read the configuration revision of the database container.'
user=$(option running app user) || die 'Could not read the application account from the database container.'
[[ $user =~ ^[A-Za-z0-9_.-]+$ ]] || die 'The application account name has characters other than letters, digits, dot, dash and underscore.'
if [ "$planned" != "$mounted" ]; then
    new_user=$(option new app user) || die 'Could not read the application account of the current configuration.'
    [ "$new_user" = "$user" ] || die 'db-user changed in Parameter Store. Renaming the account is not a password rotation: put the previous value back and run Configure.'
fi

statements="DROP USER IF EXISTS 'root'@'%';"$'\n'
for account in root app backup; do
    case $account in
        root) name="'root'@'localhost'" ;;
        app) name="'$user'@'%'" ;;
        backup) name="'bmh_backup'@'localhost'" ;;
    esac
    running=$(option running "$account" password) || die "Could not read the running $account password from the database container."
    new=$running
    if [ "$planned" != "$mounted" ]; then
        new=$(option new "$account" password) || die "Could not read the new $account password of the current configuration."
    fi
    # A server whose containers carry no revision can still be rolled back to a release that reads the old files: no password may change in that deploy.
    [ "$new" = "$running" ] || [ -n "$mounted" ] ||
        die "The $account password changed before this server ran a release with configuration revisions. Put the previous value back in Parameter Store, run Configure, deploy, and rotate after that."
    [ "$account" != backup ] || statements+="CREATE USER IF NOT EXISTS $name IDENTIFIED BY $(literal "$running");"$'\n'
    if [ "$new" != "$running" ]; then
        statements+="ALTER USER $name IDENTIFIED BY $(literal "$running");"$'\n'
        statements+="ALTER USER $name IDENTIFIED BY $(literal "$new") RETAIN CURRENT PASSWORD;"$'\n'
        echo "The $account password changes: the running one stays valid until the release serves."
    elif [ "$account" = backup ]; then
        statements+="ALTER USER $name IDENTIFIED BY $(literal "$running");"$'\n'
    fi
done
statements+="REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'bmh_backup'@'localhost';
GRANT SELECT, SHOW VIEW, TRIGGER, EVENT ON bmh_db.* TO 'bmh_backup'@'localhost';
GRANT SHOW_ROUTINE ON *.* TO 'bmh_backup'@'localhost';"
as_root <<< "$statements"
echo 'The database accounts are up to date (root is local-only; the backup account is current).'
