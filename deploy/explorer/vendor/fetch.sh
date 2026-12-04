#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"
download() {
    local file="$1" url="$2"
    if grep -F "  $file" SHA256SUMS | sha256sum --check --status 2>/dev/null; then
        return
    fi
    curl --fail --location --retry 2 --output "$file.part" "$url"
    mv "$file.part" "$file"
}
download frp_0.65.0_linux_amd64.tar.gz \
    https://github.com/fatedier/frp/releases/download/v0.65.0/frp_0.65.0_linux_amd64.tar.gz
download jrun-ab3530b1c4ea7e342f308399263d394b292f4c0e.tar.gz \
    https://codeload.github.com/AISafetyHub/jrun/tar.gz/ab3530b1c4ea7e342f308399263d394b292f4c0e
sha256sum --check SHA256SUMS
