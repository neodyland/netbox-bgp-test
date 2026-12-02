#!/usr/bin/env bash
# Convert a VyOS ISO into a local container image named vyos:1.5.
#
#   ./build-image.sh /path/to/vyos-1.5-stream-2025-Q1-generic-amd64.iso
#   ./build-image.sh https://download.vyos.io/.../vyos-1.5-rolling-....iso
#
# Requires Docker only; squashfs-tools-ng and libarchive-tools are installed
# inside a throwaway Debian container, so the host stays clean.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
source="${1:-}"
image="${VYOS_IMAGE:-vyos:1.5}"

if [[ -z "${source}" ]]; then
    echo "usage: $0 <vyos.iso | https://.../vyos.iso>" >&2
    exit 1
fi

work="$(mktemp -d)"
trap 'rm -rf "${work}"' EXIT

if [[ "${source}" =~ ^https?:// ]]; then
    echo "Downloading ISO ..."
    curl -fL --retry 3 -o "${work}/vyos.iso" "${source}"
    iso="${work}/vyos.iso"
else
    iso="$(realpath "${source}")"
fi

if [[ ! -f "${iso}" ]]; then
    echo "ISO not found: ${iso}" >&2
    exit 1
fi

echo "Extracting squashfs from ${iso} ..."
mkdir -p "${work}/rootfs"
docker run --rm \
    -v "${iso}:/vyos.iso:ro" \
    -v "${work}:/work" \
    debian:bookworm-slim bash -c '
        set -euo pipefail
        apt-get update -qq
        DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
            squashfs-tools-ng libarchive-tools >/dev/null
        bsdtar -xf /vyos.iso live/filesystem.squashfs -C /work
        sqfs2tar /work/live/filesystem.squashfs > /work/rootfs.tar
        rm -rf /work/live
    '

cp "${here}/Dockerfile" "${work}/Dockerfile"
echo "Building container image ${image} ..."
docker build -t "${image}" "${work}"

echo
echo "Done. ${image} is ready:"
docker image inspect "${image}" --format '  {{.Id}}  {{.Size}} bytes'
echo "Deploy the lab with: make deploy"
