# Ansible controller and filesystem checks; no Docker socket or AWS credentials.
FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends git systemd openssl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
ENV ANSIBLE_LOCAL_TEMP=/tmp/ansible-local ANSIBLE_REMOTE_TEMP=/tmp/ansible-remote
WORKDIR /workspace
