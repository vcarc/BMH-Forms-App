#!/usr/bin/env bash
# Shared host-side setup. Callers resolve PROJECT_ROOT and change into it first.
source "${PROJECT_ROOT}/scripts/lib/compose.sh"

load_production_secrets() {
    if [ -f "${PROJECT_ROOT}/load_secrets.sh" ]; then
        # Preserve existing Lightsail-specific loading and credential behavior.
        source "${PROJECT_ROOT}/load_secrets.sh"
    else
        source "${PROJECT_ROOT}/scripts/load_secrets.sh"
    fi
}

set_static_file_version() {
    STATIC_FILE_VERSION=$(git -C "$PROJECT_ROOT" rev-parse --short HEAD 2>/dev/null || true)
    if [ -z "$STATIC_FILE_VERSION" ]; then
        STATIC_FILE_VERSION=$(date +%Y%m%d-%H%M%S)
    fi
    export STATIC_FILE_VERSION
}

select_active_release() {
    if [ -f "${PROJECT_ROOT}/.deploy/active" ]; then
        local release_id release_image release_container extra
        if ! read -r release_id release_image release_container extra < "${PROJECT_ROOT}/.deploy/active" ||
            [ -z "$release_id" ] || [ -z "$release_image" ] ||
            [ -z "$release_container" ] || [ -n "$extra" ]; then
            echo 'Invalid active release metadata; refusing to select an application image.' >&2
            return 1
        fi
        export BMH_APP_IMAGE=$release_image STATIC_FILE_VERSION=$release_id
    fi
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
