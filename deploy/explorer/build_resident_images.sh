#!/usr/bin/env bash
set -euo pipefail
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$repo_root"
backend_base="${SAFELENS_BACKEND_BASE:-safelens-explorer-backend:minimal-cu126-v1}"
frontend_base="${SAFELENS_FRONTEND_BASE:-safelens-explorer-frontend:split-v7-embedded-frps}"
backend_image="${SAFELENS_RESIDENT_IMAGE:-safelens-explorer-backend:resident-v1}"
frontend_image="${SAFELENS_CONTROL_IMAGE:-safelens-explorer-frontend:split-v8-idle-control}"
docker image inspect "$backend_base" >/dev/null
docker image inspect "$frontend_base" >/dev/null
docker build --pull=false --network=none --platform linux/amd64 \
    --build-arg "BASE_IMAGE=$backend_base" -f deploy/explorer/Dockerfile.backend.resident \
    -t "$backend_image" .
docker run --rm --network=none --platform linux/amd64 "$backend_image" \
    /opt/venv/bin/python /opt/safelens/deploy/explorer/smoke_resident.py
docker build --pull=false --network=none --platform linux/amd64 \
    --build-arg "BASE_IMAGE=$frontend_base" -f deploy/explorer/Dockerfile.frontend.control \
    -t "$frontend_image" .
printf 'Built backend: %s\nBuilt frontend: %s\n' "$backend_image" "$frontend_image"
