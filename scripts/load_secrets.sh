#!/usr/bin/env bash
# Source from the repository root before manual Compose commands.
# Fetch with the caller's AWS credential chain; switch only after validation.
# Keep assignments separate from export so failed AWS requests stop startup.
if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    echo "Source this script to load variables into your shell: source scripts/load_secrets.sh" >&2
    exit 1
fi

source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib/environment.sh"

load_host_parameters() {
    configure_host_environment "$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)" || return $?

    if ! command -v aws >/dev/null 2>&1; then
        echo "AWS CLI is required to load Parameter Store values." >&2
        return 127
    fi
    # Function-local exports affect AWS CLI only; caller settings are restored.
    local -x AWS_PAGER="" AWS_MAX_ATTEMPTS=3 AWS_RETRY_MODE=standard
    local region="${AWS_REGION:-${AWS_DEFAULT_REGION:-}}"
    if [ -z "$region" ]; then
        region=$(aws configure get region 2>/dev/null || true)
    fi
    if [ -z "$region" ] || [ "$region" = "None" ]; then
        echo "Set the Parameter Store region using aws configure or AWS_REGION before deployment." >&2
        return 1
    fi
    local access_key secret_key db_user db_password root_password redis_password domain
    local -a request=(aws ssm get-parameter --query Parameter.Value --output text
        --region "$region" --cli-connect-timeout 10 --cli-read-timeout 30)
    access_key=$("${request[@]}" --name "$SSM_PARAMETER_PREFIX/aws-access-key" --with-decryption) || return $?
    secret_key=$("${request[@]}" --name "$SSM_PARAMETER_PREFIX/aws-secret-key" --with-decryption) || return $?
    db_user=$("${request[@]}" --name "$SSM_PARAMETER_PREFIX/db-user") || return $?
    db_password=$("${request[@]}" --name "$SSM_PARAMETER_PREFIX/db-password" --with-decryption) || return $?
    root_password=$("${request[@]}" --name "$SSM_PARAMETER_PREFIX/db-root-password" --with-decryption) || return $?
    redis_password=$("${request[@]}" --name "$SSM_PARAMETER_PREFIX/redis-password" --with-decryption) || return $?
    domain=$("${request[@]}" --name "$SSM_PARAMETER_PREFIX/domain") || return $?
    local value
    for value in "$access_key" "$secret_key" "$db_user" "$db_password" "$root_password" "$redis_password" "$domain"; do
        if [ -z "$value" ] || [ "$value" = "None" ]; then
            echo "Parameter Store returned a missing host parameter; environment was not updated." >&2
            return 1
        fi
    done
    # Stored credentials are the existing long-lived IAM pair, not the caller's
    # temporary session. Never combine that pair with a stale session token.
    unset AWS_SESSION_TOKEN AWS_SECURITY_TOKEN
    export AWS_REGION="$region" AWS_ACCESS_KEY_ID="$access_key" AWS_SECRET_ACCESS_KEY="$secret_key"
    export DB_USER="$db_user" DB_PASSWORD="$db_password" DB_ROOT_PASSWORD="$root_password"
    export REDIS_PASSWORD="$redis_password" DOMAIN="$domain"
}

load_host_parameters
