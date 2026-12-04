#!/usr/bin/env bash
set -euo pipefail
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$repo_root"
image="${SAFELENS_BACKEND_IMAGE:-safelens-explorer-backend:minimal-cu126-v1}"
base_archive="offline-images/ubuntu2404-base.tar"
if [[ ! -f "$base_archive" || ! -f deploy/explorer/offline-backend/SHA256SUMS ]]; then
    echo 'Extract the complete backend offline bundle before building.' >&2
    exit 1
fi
docker info >/dev/null
(cd offline-images && sha256sum -c SHA256SUMS)
(cd deploy/explorer/offline-backend && sha256sum -c SHA256SUMS)
docker load -i "$base_archive"
docker build --network=none --pull=false --platform linux/amd64 \
    -f deploy/explorer/Dockerfile.backend.offline -t "$image" .
mkdir -p dist/explorer-images
docker save -o dist/explorer-images/safelens-explorer-backend-minimal.tar "$image"
(cd dist/explorer-images && sha256sum safelens-explorer-backend-minimal.tar \
    > safelens-explorer-backend-minimal.sha256)
printf 'Built %s and exported dist/explorer-images/safelens-explorer-backend-minimal.tar\n' "$image"
