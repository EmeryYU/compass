#!/bin/sh
# Installs the official, unpatched Codex CLI 0.159.0 for macOS on Apple silicon into
# vendor/codex-0.159.0/aarch64-apple-darwin (the production-Codex baseline and COMPASS host).
#
# The platform package is fetched directly: `npm install @openai/codex` picks the platform
# from Node's own architecture, and an x64 Node (under Rosetta) would install the x86_64 build.
set -eu
VERSION=0.159.0
here=$(cd "$(dirname "$0")" && pwd)
dest="$here/codex-$VERSION"
# The model list Codex 0.159 ships with (an alternative --model-info for codexrun; the same list
# the ADAPT runner vendors). Expected sha256 a5e25107506f0934cb62144c093c72bf8c7fa5de1436f4aa02fe54769d789618.
mkdir -p "$dest"
if [ ! -f "$dest/models.json" ]; then
  curl -fsSL "https://raw.githubusercontent.com/openai/codex/rust-v$VERSION/codex-rs/models-manager/models.json" \
    -o "$dest/models.json"
fi
shasum -a 256 "$dest/models.json"
[ -x "$dest/aarch64-apple-darwin/bin/codex" ] && { echo "already installed: $dest"; exit 0; }
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
(cd "$work" && npm pack "@openai/codex@$VERSION-darwin-arm64" >/dev/null)
tar -xzf "$work"/openai-codex-"$VERSION"-darwin-arm64.tgz -C "$work"
mkdir -p "$dest"
mv "$work/package/vendor/aarch64-apple-darwin" "$dest/aarch64-apple-darwin"
"$dest/aarch64-apple-darwin/bin/codex" --version
shasum -a 256 "$dest/aarch64-apple-darwin/bin/codex"
