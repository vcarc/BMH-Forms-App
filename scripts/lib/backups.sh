#!/usr/bin/env bash
# Backup scheduling procedures called by Ansible; sourcing this file performs no work.
# Keep commissioning under one lock so a failed first backup cannot enable timers.

validate_backup_configuration() (
    set -euo pipefail
    export PATH=/usr/local/bin:/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1
    export AWS_PAGER= AWS_CLI_AUTO_PROMPT=off
    umask 077
    [ "$(uname -s)" = Linux ] && [ "$PROJECT_ROOT" = /opt/bmh-forms-app ] || {
        echo 'Backup setup requires the Linux checkout at /opt/bmh-forms-app.' >&2; exit 1;
    }
    [ "$(id -u)" -ne 0 ] || { echo 'Run as the deployment user, without sudo.' >&2; exit 1; }
    local user variable command project=${PROJECT_ROOT##*/} python=/usr/bin/python3
    user=$(id -un)
    [[ "$user" =~ ^[a-z_][a-z0-9_-]*$ ]] || { echo 'Unsupported service user name.' >&2; exit 1; }
    [ "${COMPOSE_PROJECT_NAME:-$project}" = "$project" ] || {
        echo 'Backup scheduling requires the checkout Compose project; remove the COMPOSE_PROJECT_NAME override.' >&2; exit 1;
    }
    # Scheduled units do not inherit these login-shell file overrides.
    for variable in AWS_CONFIG_FILE AWS_SHARED_CREDENTIALS_FILE; do
        [ -z "${!variable:-}" ] || {
            echo 'Configure the selected bootstrap profile in ~/.aws/config and ~/.aws/credentials; shell-only AWS file overrides cannot be used for setup.' >&2; exit 1;
        }
    done
    for command in aws docker python3 sudo systemctl systemd-analyze flock; do
        command -v "$command" >/dev/null || { echo "Missing host prerequisite: $command" >&2; exit 1; }
    done
    "$python" -c 'import sys; assert sys.version_info >= (3, 9)' || {
        echo 'Install Python 3.9+ and ca-certificates on the host.' >&2; exit 1;
    }
    systemctl is-active --quiet docker.service dbus.service
    docker info >/dev/null
    local database
    database=$(docker ps --filter "label=com.docker.compose.project=${PROJECT_ROOT##*/}" --filter label=com.docker.compose.service=db --format '{{.ID}}')
    [[ "$database" =~ ^[a-f0-9]{12,64}$ ]] || { echo 'Expected exactly one running Compose database.' >&2; exit 1; }
    aws --version 2>&1 | grep -q 'aws-cli/2\.' || { echo 'AWS CLI v2 is required.' >&2; exit 1; }
    aws --no-sign-request --region us-east-1 s3api put-object --generate-cli-skeleton input |
        "$python" -c 'import json,sys; v=json.load(sys.stdin); assert "IfNoneMatch" in v and "ChecksumSHA256" in v'
    # Validate exactly the same four SSM settings as the backup command.
    "$python" - <<'PYCODE' 2>/dev/null || { echo 'Cannot validate backup Parameter Store settings; check the selected profile and required parameters.' >&2; exit 1; }
import sys
sys.path.insert(0, 'scripts')
from backup_database import arguments, parameter_store_settings
parameter_store_settings(arguments([]))
PYCODE
)

# Ansible uses this to refresh units on an already commissioned installation.
# Preserve enabled/paused timer state and never restart a running backup.
refresh_installed_backup_units() (
    set -euo pipefail
    local state="$PROJECT_ROOT/.deploy" unit active changed=false
    [ ! -L "$state/backup-setup-complete" ] || exit 1
    [ -f "$state/backup-setup-complete" ] || exit 0
    export PATH=/usr/local/bin:/usr/bin:/bin
    [ "$(uname -s)" = Linux ] && [ "$PROJECT_ROOT" = /opt/bmh-forms-app ] || exit 1
    [ "$(cat "$state/backup-setup-complete")" = "Commissioned for $(id -un)" ] || {
        echo 'Backup commissioning belongs to another user; refresh refused.' >&2; exit 1;
    }
    [ ! -L "$state/backup-setup.lock" ] || exit 1
    umask 077
    exec 9>"$state/backup-setup.lock" || exit 1
    flock --nonblock 9 || { echo 'Backup setup is running; unit refresh deferred.' >&2; exit 1; }
    local units=("$PROJECT_ROOT"/deploy/systemd/bmh-backup*.service "$PROJECT_ROOT"/deploy/systemd/bmh-backup*.timer)
    for unit in "${units[@]}"; do
        [ -f "$unit" ] || exit 1
        if ! cmp -s "$unit" "/etc/systemd/system/${unit##*/}"; then changed=true; fi
    done
    [ ! -L "$state/backup-refresh-pending" ] || exit 1
    [ "$changed" = true ] || [ -f "$state/backup-refresh-pending" ] || exit 0
    for unit in "bmh-backup@$(id -un).service" "bmh-backup-alert@$(id -un).service" "bmh-backup-monitor@$(id -un).service"; do
        active=$(systemctl show "$unit" --property=ActiveState --value) || exit 1
        case "$active" in
            active|activating|deactivating) echo 'Backup service is running; unit refresh deferred.' >&2; exit 1 ;;
        esac
    done
    install_backup_unit_files || exit 1
    echo 'Backup units refreshed; timer enabled/active state preserved.'
    printf 'BMH_BACKUP_CHANGED=1\n'
)

# Callers hold the setup lock. Every sudo call is noninteractive (-n): setup runs without a terminal,
# so a password prompt would wait forever (sudo -v asks for one even when commands need none).
install_backup_unit_files() {
    local state="$PROJECT_ROOT/.deploy"
    local units=("$PROJECT_ROOT"/deploy/systemd/bmh-backup*.service "$PROJECT_ROOT"/deploy/systemd/bmh-backup*.timer)
    [ ! -L "$state/backup-refresh-pending" ] || return 1
    systemd-analyze verify "${units[@]}" || return 1
    printf 'Backup unit reload pending\n' > "$state/backup-refresh-pending" || return 1
    sudo -n install -o root -g root -m 0644 "${units[@]}" /etc/systemd/system/ || return 1
    sudo -n systemctl daemon-reload || return 1
    rm -f "$state/backup-refresh-pending" || return 1
}

# Refresh an existing schedule or commission it after a successful first backup.
configure_backup_scheduling() (
    set -euo pipefail
    export PATH=/usr/local/bin:/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1
    umask 077
    local user state unit python=/usr/bin/python3
    user=$(id -un)
    state="$PROJECT_ROOT/.deploy"
    [ ! -L "$state" ] || { echo 'Deployment state must not be a symlink.' >&2; exit 1; }
    mkdir -p "$state"
    [ -O "$state" ] && [ -w "$state" ] || { echo 'Deployment user must own .deploy/.' >&2; exit 1; }
    [ ! -L "$state/backup-setup.lock" ] && [ ! -L "$state/backup-setup-complete" ] || exit 1
    [ ! -e "$state/lock" ] || { echo 'A backup or deployment owns .deploy/lock; inspect before retrying.' >&2; exit 1; }
    # An existing installation keeps its timer state; refresh only changed units.
    if [ -f "$state/backup-setup-complete" ]; then
        refresh_installed_backup_units || exit 1
        echo 'Backup units checked; existing schedule preserved.'
        exit 0
    fi
    exec 9>"$state/backup-setup.lock"
    flock --nonblock 9 || { echo 'Another backup setup is running.' >&2; exit 1; }
    if [ -f "$state/backup-setup-complete" ] &&
        [ "$(cat "$state/backup-setup-complete")" != "Commissioned for $user" ]; then
        echo 'Backup commissioning belongs to another user; setup refused.' >&2; exit 1
    fi
    [ ! -e "$state/lock" ] || { echo 'A backup or deployment owns .deploy/lock; inspect before retrying.' >&2; exit 1; }
    # Do not replace a currently executing service or disrupt an earlier schedule.
    for unit in "bmh-backup@$user.service" "bmh-backup-alert@$user.service" "bmh-backup-monitor@$user.service"; do
        case "$(systemctl show "$unit" --property=ActiveState --value)" in
            active|activating|deactivating) echo "Wait for $unit to finish before setup." >&2; exit 1 ;;
        esac
    done
    if [ ! -f "$state/backup-setup-complete" ]; then
        for unit in "bmh-backup@$user.timer" "bmh-backup-monitor@$user.timer"; do
            if systemctl is-active --quiet "$unit" || systemctl is-enabled --quiet "$unit"; then
                echo 'Existing backup timers must be paused and disabled before first commissioning.' >&2; exit 1
            fi
        done
    fi
    # configuration.yml owns this file; backup setup must not rewrite it.
    [ -f "$state/environment" ] && [ ! -L "$state/environment" ] || {
        echo 'Run Ansible configuration before commissioning backup scheduling.' >&2; exit 1;
    }
    sudo -n true || { echo 'Passwordless sudo is required for backup setup; nothing was changed.' >&2; exit 1; }
    install_backup_unit_files || exit 1
    echo 'Running the first daily backup; observe MySQL memory and application responsiveness in another session.'
    if systemctl is-failed --quiet "bmh-backup@$user.service"; then
        sudo -n systemctl reset-failed "bmh-backup@$user.service"
    fi
    if ! sudo -n systemctl start "bmh-backup@$user.service"; then
        sudo -n systemctl stop "bmh-backup@$user.service"
        echo 'Backup failed; timers remain disabled. Inspect the service journal before retrying.' >&2
        exit 1
    fi
    "$python" "$PROJECT_ROOT/scripts/backup_health.py"
    if ! sudo -n systemctl enable --now "bmh-backup@$user.timer" "bmh-backup-monitor@$user.timer"; then
        sudo -n systemctl disable --now "bmh-backup@$user.timer" "bmh-backup-monitor@$user.timer"
        echo 'Timer enablement failed; scheduling disabled. Retry setup after inspection.' >&2
        exit 1
    fi
    printf 'Commissioned for %s\n' "$user" > "$state/backup-setup-complete"
    echo 'Backups scheduled for 03:00 São Paulo; hourly health monitoring enabled.'
    echo 'CloudWatch accepted the metrics. Confirm SNS email delivery and both CloudWatch alarm actions in AWS.'
    printf 'BMH_BACKUP_CHANGED=1\nBMH_BACKUP_COMMISSIONED=1\n'
)
