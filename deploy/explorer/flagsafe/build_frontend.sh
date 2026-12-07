#!/usr/bin/env bash
set -euo pipefail

image=${1:?Usage: bash deploy/explorer/flagsafe/build_frontend.sh IMAGE_TAG}
repo=$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)
revision=$(git -C "$repo" rev-parse HEAD)
context=$(mktemp -d)
trap 'python3 -c "import shutil,sys; shutil.rmtree(sys.argv[1])" "$context"' EXIT
git -C "$repo" archive "$revision" -- \
    .dockerignore LICENSE README.md pyproject.toml src apps/local_explorer \
    deploy/explorer/Dockerfile.frontend \
    deploy/explorer/vendor/{fetch.sh,SHA256SUMS} \
    deploy/explorer/{run_frontend.py,nginx.conf.template,gateway.py,http_submit_test.py,jrun_http_lifecycle.py,frpc-frontend.toml,frpc-visitor.toml,frps.toml} \
    deploy/explorer/flagsafe/jrun.yaml | tar -xf - -C "$context"

# Install the committed template at the path the frontend already reads.
cp "$context/deploy/explorer/flagsafe/jrun.yaml" "$context/deploy/explorer/jrun.yaml"
for file in "$repo"/deploy/explorer/vendor/*.tar.gz; do
    if [[ -f "$file" ]]; then
        cp "$file" "$context/deploy/explorer/vendor/"
    fi
done
bash "$context/deploy/explorer/vendor/fetch.sh"

docker build --platform linux/amd64 \
    --label "org.opencontainers.image.revision=$revision" \
    -f "$context/deploy/explorer/Dockerfile.frontend" -t "$image" "$context"
