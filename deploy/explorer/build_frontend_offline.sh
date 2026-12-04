#!/usr/bin/env bash
set -euo pipefail
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$repo_root"
image="${SAFELENS_FRONTEND_IMAGE:-safelens-explorer-frontend:split-v7-embedded-frps}"
base_archive="${SAFELENS_OFFLINE_BASE_ARCHIVE:-offline-images/ubuntu2404-base.tar}"
if [[ ! -f "$base_archive" || ! -f deploy/explorer/offline-ubuntu/SHA256SUMS ]]; then
    echo 'Offline assets are missing. Extract the complete frontend-offline bundle first.' >&2
    exit 1
fi
docker info >/dev/null
(cd deploy/explorer/offline-ubuntu && sha256sum -c SHA256SUMS)
if [[ -f offline-images/SHA256SUMS ]]; then
    (cd offline-images && sha256sum -c SHA256SUMS)
fi
docker load -i "$base_archive"
docker build --pull=false --network=none --platform linux/amd64 \
    -f deploy/explorer/Dockerfile.frontend.offline -t "$image" .
docker run --rm --network=none --platform linux/amd64 "$image" \
    /opt/venv/bin/python /opt/safelens/deploy/explorer/smoke_frontend.py
mkdir -p dist/explorer-images
docker save -o dist/explorer-images/safelens-explorer-frontend-offline.tar "$image"
(cd dist/explorer-images && sha256sum safelens-explorer-frontend-offline.tar \
    > safelens-explorer-frontend-offline.sha256)
printf 'Built %s and exported dist/explorer-images/safelens-explorer-frontend-offline.tar\n' "$image"
