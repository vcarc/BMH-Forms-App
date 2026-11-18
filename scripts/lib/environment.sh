#!/usr/bin/env bash
# Non-secret host settings for deploy.sh (it starts backup.sh with them).
# .deploy/environment contains simple KEY=value entries, never shell commands.
configure_host_environment() {
    local root=$1 file="$1/.deploy/environment" line name value environment seen="|"
    if [ -e "$file" ] || [ -L "$file" ]; then
        if [ -L "$root/.deploy" ] || [ -L "$file" ] || [ ! -f "$file" ] || [ ! -O "$file" ]; then
            echo 'Host environment must be a regular file owned by the deployment user.' >&2
            return 1
        fi
        [ "$(wc -c < "$file")" -le 16384 ] || { echo 'Host environment is too large.' >&2; return 1; }
        while IFS= read -r line || [ -n "$line" ]; do
            case "$line" in ''|'#'*) continue ;; esac
            name=${line%%=*}; value=${line#*=}
            case "$name" in
                BMH_ENVIRONMENT|BMH_BACKUP_SERVER|BMH_BACKUP_METRIC_REGION|BMH_BACKUP_BUCKET|BMH_BACKUP_REGION) ;;
                *) echo 'Unsupported key in .deploy/environment.' >&2; return 1 ;;
            esac
            if [ "$line" = "$name" ] || ! [[ "$value" =~ ^[A-Za-z0-9_./:@+-]+$ ]]; then
                echo 'Invalid non-secret host environment entry.' >&2; return 1
            fi
            case "$seen" in *"|$name|"*) echo 'Duplicate host environment entry.' >&2; return 1 ;; esac
            seen="$seen$name|"
            [ -n "${!name+x}" ] || export "$name=$value"
        done < "$file"
    fi
    environment=${BMH_ENVIRONMENT:-prod}
    case "$environment" in prod|staging) ;; *) echo 'BMH_ENVIRONMENT must be prod or staging.' >&2; return 1 ;; esac
    export BMH_ENVIRONMENT="$environment"
}
