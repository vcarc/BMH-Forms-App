#!/usr/bin/env bash
# Shared host-side setup. Callers resolve PROJECT_ROOT and change into it first.
source "${PROJECT_ROOT}/scripts/lib/compose.sh"
source "${PROJECT_ROOT}/scripts/lib/environment.sh"
configure_host_environment "$PROJECT_ROOT" || return $?

load_production_secrets() {
    if [ "$BMH_ENVIRONMENT" = prod ] && [ -f "${PROJECT_ROOT}/load_secrets.sh" ]; then
        # Preserve existing Lightsail-specific loading and credential behavior.
        echo 'Using untracked ./load_secrets.sh instead of scripts/load_secrets.sh.' >&2
        source "${PROJECT_ROOT}/load_secrets.sh"
    else
        source "${PROJECT_ROOT}/scripts/load_secrets.sh"
    fi
}

# One-off commands (admin creation, standalone migrations) use the deployed image.
select_active_release() {
    local record="${PROJECT_ROOT}/.deploy/current-image" image extra
    [ -f "$record" ] || return 0
    if ! read -r image extra < "$record" || [ -z "$image" ] || [ -n "$extra" ]; then
        echo 'Invalid .deploy/current-image; refusing to select an application image.' >&2
        return 1
    fi
    export BMH_APP_IMAGE=$image
}

# The release embedded in the image is also the namespace of its static assets.
image_release() {
    local version
    version=$(docker image inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$1" | sed -n 's/^STATIC_FILE_VERSION=//p') || return 1
    if ! [[ "$version" =~ ^[a-z0-9][a-z0-9_.-]*$ ]] || [ "$version" = dev ]; then
        echo "Image $1 has no release ID; build with --build-arg BMH_VERSION=<commit>." >&2
        return 1
    fi
    printf '%s\n' "$version"
}

# Snapshot assets before routing traffic. A private staging directory prevents
# nginx from seeing a partially copied release; existing releases stay immutable.
cache_release_assets() (
    set -euo pipefail
    local container=$1 version=$2 assets="$PROJECT_ROOT/.deploy/assets" staging=
    [[ "$version" =~ ^[a-z0-9][a-z0-9_.-]*$ ]] || exit 1
    [ ! -L "$assets" ] && [ ! -L "$assets/$version" ] || exit 1
    mkdir -p "$assets"
    chmod 755 "$assets"
    [ ! -d "$assets/$version" ] || exit 0
    staging=$(mktemp -d "$assets/.extract.XXXXXX")
    trap 'rm -rf -- "$staging"' EXIT
    docker cp "$container:/app/app/static/." "$staging/"
    chmod -R a+rX "$staging"
    mv "$staging" "$assets/$version"
)

prune_release_assets() {
    local current=$1 previous=${2:-} directory version
    for directory in "$PROJECT_ROOT/.deploy/assets"/*; do
        [ -d "$directory" ] && [ ! -L "$directory" ] || continue
        version=${directory##*/}
        [[ "$version" =~ ^[a-z0-9][a-z0-9_.-]*$ ]] || continue
        [ "$version" = "$current" ] || [ "$version" = "$previous" ] || rm -rf -- "$directory"
    done
}

# Build the checked-out commit with the memory-capped builder; prints the image.
build_release_image() {
    local version project builder image
    if ! git -C "$PROJECT_ROOT" diff --quiet HEAD --; then
        echo 'Tracked files have uncommitted changes; commit them before building a release.' >&2
        return 1
    fi
    version=$(git -C "$PROJECT_ROOT" rev-parse --short=12 HEAD) || return 1
    project=${COMPOSE_PROJECT_NAME:-$(basename "$PROJECT_ROOT" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9_-')}
    builder=bmh-$project image=bmh-app:$version
    assert_release_memory >&2 || return 1
    assert_release_disk "$PROJECT_ROOT" >&2 || return 1
    prepare_release_builder "$builder" "$PROJECT_ROOT/.deploy" >&2 || return 1
    if ! docker buildx build --builder "$builder" --load --build-arg "BMH_VERSION=$version" \
        -t "$image" -f "$PROJECT_ROOT/Dockerfile.prod" "$PROJECT_ROOT" >&2; then
        finish_release_build "$builder" >&2 || true
        return 1
    fi
    finish_release_build "$builder" >&2 || return 1
    echo "$image"
}

assert_release_memory() {
    local memory_file=${1:-/proc/meminfo} available minimum=${BMH_MIN_AVAILABLE_MB:-768}
    [[ "$minimum" =~ ^[1-9][0-9]*$ ]] || { echo 'Invalid BMH_MIN_AVAILABLE_MB.' >&2; return 2; }
    if [ ! -r "$memory_file" ]; then
        if [ "$#" -gt 0 ] || [ "$(uname -s)" = Linux ]; then
            echo 'Cannot read host memory information; deployment stopped.' >&2
            return 1
        fi
        echo 'Host memory preflight unavailable on this OS; builder limits still apply.' >&2
        return 0
    fi
    available=$(awk '/^MemAvailable:/ {print $2; found=1} END {if (!found) exit 1}' "$memory_file") || {
        echo 'Cannot determine available host memory; deployment stopped.' >&2; return 1;
    }
    if [[ ! "$available" =~ ^(0|[1-9][0-9]*)$ ]]; then
        echo 'Invalid available-memory value; deployment stopped.' >&2
        return 1
    fi
    if [ "$available" -lt "$((minimum * 1024))" ]; then
        echo "Insufficient available memory: $((available / 1024)) MiB; need ${minimum} MiB. Current release stays selected." >&2
        return 1
    fi
}

prepare_release_builder() {
    local name=$1 state=$2 cache_limit=${BMH_BUILD_CACHE_LIMIT:-4gb}
    [[ "$cache_limit" =~ ^[1-9][0-9]*([kKmMgGtT][bB])$ ]] || { echo 'Invalid BMH_BUILD_CACHE_LIMIT (example: 4gb).' >&2; return 2; }
    local warnings
    warnings=$(docker info --format '{{range .Warnings}}{{println .}}{{end}}') || return 1
    if printf '%s\n' "$warnings" | grep -iqE 'no memory limit support|no swap limit support|no cpu cfs quota support'; then
        echo 'Docker cannot enforce the required builder limits; deployment stopped.' >&2
        return 1
    fi
    mkdir -p "$state" || return $?
    printf '[worker.oci]\n  gc = true\n  max-parallelism = 1\n  reservedSpace = "256MB"\n  maxUsedSpace = "%s"\n  minFreeSpace = "2GB"\n' "$cache_limit" > "$state/buildkitd.toml" || return $?
    # Refresh limits on older private builders, preserving their cached layers.
    if docker buildx inspect "$name" >/dev/null 2>&1; then
        docker buildx stop "$name" || return $?
        docker buildx rm --keep-state "$name" || return $?
    fi
    docker buildx create --name "$name" --driver docker-container \
        --driver-opt memory=512m,memory-swap=768m,cpu-period=100000,cpu-quota=50000 \
        --buildkitd-config "$state/buildkitd.toml" >/dev/null
}

finish_release_build() {
    local name=$1
    docker buildx prune --builder "$name" --max-used-space "${BMH_BUILD_CACHE_LIMIT:-4gb}" --force || echo 'WARNING: builder cache cleanup needs attention.' >&2
    docker buildx stop "$name"
}

assert_release_disk() {
    local directory=$1 minimum=${BMH_MIN_FREE_MB:-6144} available listing
    [[ "$minimum" =~ ^[1-9][0-9]*$ ]] || { echo 'Invalid BMH_MIN_FREE_MB.' >&2; return 2; }
    listing=$(df -Pm "$directory") || {
        echo 'Cannot determine free disk space; deployment stopped.' >&2; return 1;
    }
    available=$(printf '%s\n' "$listing" | awk 'NR==2 {print $4}')
    [[ "$available" =~ ^(0|[1-9][0-9]*)$ ]] || {
        echo 'Invalid free-disk value; deployment stopped.' >&2; return 1;
    }
    [ "$available" -ge "$minimum" ] || { echo 'Insufficient free disk space for a candidate build.' >&2; return 1; }
}

# Never discard an uncertainty marker left by the database backup command.
release_deployment_lock() {
    local state=$1
    if [ -e "$state/lock/retain" ]; then
        echo 'WARNING: deployment lock retained; inspect container dump cleanup before retrying.' >&2
        return 0
    fi
    rm -f "$state/lock/pid"
    rmdir "$state/lock"
}

# Explicit host commissioning, separate from application builds and migrations.
setup_production_backups() (
    set -euo pipefail
    export PATH=/usr/local/bin:/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1
    export AWS_PAGER= AWS_CLI_AUTO_PROMPT=off
    umask 077
    [ "$(uname -s)" = Linux ] && [ "$PROJECT_ROOT" = /opt/bmh-forms-app ] || {
        echo 'Backup setup requires the Linux checkout at /opt/bmh-forms-app.' >&2; exit 1;
    }
    [ "$(id -u)" -ne 0 ] || { echo 'Run as the deployment user, without sudo.' >&2; exit 1; }
    local user state unit variable value project=${PROJECT_ROOT##*/} python=/usr/bin/python3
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
    state="$PROJECT_ROOT/.deploy"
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
    "$python" - <<'PYCODE'
import sys
sys.path.insert(0, 'scripts')
from backup_database import arguments, parameter_store_settings
parameter_store_settings(arguments([]))
PYCODE
    [ ! -L "$state" ] || { echo 'Deployment state must not be a symlink.' >&2; exit 1; }
    mkdir -p "$state"
    [ -O "$state" ] && [ -w "$state" ] || { echo 'Deployment user must own .deploy/.' >&2; exit 1; }
    [ ! -L "$state/backup-setup.lock" ] && [ ! -L "$state/backup-setup-complete" ] || exit 1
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
    local settings temporary
    settings="$state/environment"
    [ ! -L "$settings" ] || { echo 'Host environment must not be a symlink.' >&2; exit 1; }
    temporary=$(mktemp "$state/.environment.XXXXXX")
    for variable in BMH_ENVIRONMENT SSM_PARAMETER_PREFIX AWS_REGION AWS_PROFILE BMH_BACKUP_PARAMETER_PREFIX BMH_BACKUP_PARAMETER_PROFILE BMH_BACKUP_PARAMETER_REGION BMH_BACKUP_SERVER BMH_BACKUP_METRIC_REGION BMH_BACKUP_EXPECTED_BUCKET_OWNER; do
        value=${!variable:-}
        [ -n "$value" ] || continue
        if ! [[ "$value" =~ ^[A-Za-z0-9_./:@+-]+$ ]]; then
            rm -f "$temporary"
            echo 'Invalid non-secret host setting; no units were installed.' >&2; exit 1
        fi
        printf '%s=%s\n' "$variable" "$value" >> "$temporary"
    done
    chmod 600 "$temporary"
    mv "$temporary" "$settings"
    sudo -v
    install_backup_unit_files || exit 1
    if [ -f "$state/backup-setup-complete" ]; then
        "$python" "$PROJECT_ROOT/scripts/backup_health.py"
        echo 'Backup units refreshed; timer state preserved and current health published.'
        exit 0
    fi
    echo 'Running the first daily backup; observe MySQL memory and application responsiveness in another session.'
    if systemctl is-failed --quiet "bmh-backup@$user.service"; then
        sudo systemctl reset-failed "bmh-backup@$user.service"
    fi
    if ! sudo systemctl start "bmh-backup@$user.service"; then
        sudo systemctl stop "bmh-backup@$user.service"
        echo 'Backup failed; timers remain disabled. Inspect the service journal before retrying.' >&2
        exit 1
    fi
    "$python" "$PROJECT_ROOT/scripts/backup_health.py"
    if ! sudo systemctl enable --now "bmh-backup@$user.timer" "bmh-backup-monitor@$user.timer"; then
        sudo systemctl disable --now "bmh-backup@$user.timer" "bmh-backup-monitor@$user.timer"
        echo 'Timer enablement failed; scheduling disabled. Retry setup after inspection.' >&2
        exit 1
    fi
    printf 'Commissioned for %s\n' "$user" > "$state/backup-setup-complete"
    echo 'Backups scheduled for 03:00 São Paulo; hourly health monitoring enabled.'
    echo 'CloudWatch accepted the metrics. Confirm SNS email delivery and both CloudWatch alarm actions in AWS.'
)

# Refresh commissioned host units after a successful release. Never commission,
# restart jobs or change enabled/active timer state as part of application updates.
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
)

# Callers hold the setup lock. Noninteractive sudo also works for future runners;
# explicit setup obtains authorization with sudo -v before calling this helper.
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
