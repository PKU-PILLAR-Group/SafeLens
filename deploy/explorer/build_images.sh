#!/usr/bin/env bash
set -euo pipefail
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$repo_root"
backend_image="${SAFELENS_BACKEND_IMAGE:-safelens-explorer-backend:split-v2}"
frontend_image="${SAFELENS_FRONTEND_IMAGE:-safelens-explorer-frontend:split-v6-embedded-frps}"
export_dir="${SAFELENS_IMAGE_EXPORT_DIR:-dist/explorer-images}"
image_platform="${SAFELENS_IMAGE_PLATFORM:-linux/amd64}"
docker info >/dev/null
docker build --platform "$image_platform" \
    -f deploy/explorer/Dockerfile.frontend -t "$frontend_image" .
docker build --platform "$image_platform" \
    -f deploy/explorer/Dockerfile.backend -t "$backend_image" .
mkdir -p "$export_dir"
docker save -o "$export_dir/safelens-explorer-frontend.tar" "$frontend_image"
docker save -o "$export_dir/safelens-explorer-backend.tar" "$backend_image"
(cd "$export_dir" && sha256sum safelens-explorer-frontend.tar \
    safelens-explorer-backend.tar > SHA256SUMS)
printf 'Exported frontend and backend images to %s\n' "$export_dir"
