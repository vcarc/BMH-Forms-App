#!/usr/bin/env bash
# Prefer the Compose plugin; retain compatibility with existing legacy hosts.
# Sourcing this file performs no Docker operation.
compose() {
    if docker compose version >/dev/null 2>&1; then
        docker compose "$@"
    elif command -v docker-compose >/dev/null 2>&1; then
        docker-compose "$@"
    else
        echo "Docker Compose is required (docker compose or docker-compose)." >&2
        return 127
    fi
}
