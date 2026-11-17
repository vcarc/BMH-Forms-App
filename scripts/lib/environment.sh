#!/usr/bin/env bash
# Non-secret host selection shared by manual commands and scheduled jobs.
# .deploy/environment contains simple KEY=value entries, never shell commands.
configure_host_environment() {
    local root=$1 file="$1/.deploy/environment" line name value environment prefix seen="|"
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
                BMH_ENVIRONMENT|SSM_PARAMETER_PREFIX|AWS_REGION|AWS_PROFILE|BMH_BACKUP_PARAMETER_PREFIX|BMH_BACKUP_PARAMETER_PROFILE|BMH_BACKUP_PARAMETER_REGION|BMH_BACKUP_SERVER|BMH_BACKUP_METRIC_REGION|BMH_BACKUP_EXPECTED_BUCKET_OWNER|BMH_BACKUP_BUCKET|BMH_BACKUP_REGION) ;;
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
    prefix=${SSM_PARAMETER_PREFIX:-}
    environment=${BMH_ENVIRONMENT:-${prefix##*/}}
    environment=${environment:-prod}
    case "$environment" in prod|staging) ;; *) echo 'BMH_ENVIRONMENT must be prod or staging.' >&2; return 1 ;; esac
    prefix=${prefix:-/bmh/$environment}
    if [ "$prefix" != "/bmh/$environment" ] ||
       [ "${BMH_BACKUP_PARAMETER_PREFIX:-/bmh/backup/$environment}" != "/bmh/backup/$environment" ]; then
        echo 'Application and backup parameter paths must match BMH_ENVIRONMENT.' >&2; return 1
    fi
    export BMH_ENVIRONMENT="$environment" SSM_PARAMETER_PREFIX="$prefix"
    export BMH_BACKUP_PARAMETER_PREFIX="${BMH_BACKUP_PARAMETER_PREFIX:-/bmh/backup/$environment}"
    export BMH_BACKUP_PARAMETER_PROFILE="${BMH_BACKUP_PARAMETER_PROFILE:-bmh-app-$environment}"
    export BMH_BACKUP_SERVER="${BMH_BACKUP_SERVER:-$([ "$environment" = prod ] && printf bmh-forms-app || printf bmh-staging)}"
    export BMH_BACKUP_METRIC_REGION="${BMH_BACKUP_METRIC_REGION:-us-east-1}"
    if [ "$environment" = staging ]; then
        if [ "${AWS_PROFILE:-}" = bmh-app-prod ] || [ "$BMH_BACKUP_PARAMETER_PROFILE" = bmh-app-prod ]; then
            echo 'Staging must not use the production AWS profile.' >&2; return 1
        fi
        export AWS_PROFILE="${AWS_PROFILE:-bmh-app-staging}"
    fi
}
