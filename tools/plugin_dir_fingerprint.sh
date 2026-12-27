#!/usr/bin/env bash
# One definition of "which plugin build is this directory" — shared by tools/deploy_plugin_all.sh
# and tools/check_plugin_drift_all.sh, and executed on remote nodes over ssh (script on stdin).
#
# Why a whole-directory fingerprint and not adapter.py alone (M-449, 2026-11-26 实踩): the deploy
# script decided "already current" by comparing `sha256(adapter.py)` only. Bumping plugin.yaml's
# version (M-448: 0.7.0 → 0.7.100) changes the version every node reports but NOT adapter.py, so the
# deploy printed "files already current" and pushed zero bytes — the repo carried 0.7.100 while
# every node stayed on 0.7.0. A version is a property of the whole directory, so the freshness
# check has to hash the whole directory.
#
# Usage:
#   bash plugin_dir_fingerprint.sh <dir>            # 12-hex-char directory fingerprint
#   bash plugin_dir_fingerprint.sh --version <dir>  # <plugin.yaml version>+<sha256(adapter.py)[:8]>
#   bash plugin_dir_fingerprint.sh --both <dir>     # "<fingerprint> <version>" on one line
#
# Fingerprint = sha256 of a sorted `<file-sha256> <relative-path>` manifest over every file under
# <dir>, excluding __pycache__/*.pyc and *.bak/*.bak-* rollbacks. Paths are relative, so the repo
# tree and a node's install compare equal. A missing dir prints `missing` (never a crash); an
# unreadable file hashes as `nohash`, so a broken tree is visible instead of silently equal.
#
# The version string is the same definition the plugin reports at runtime
# (plugin/hermeslink/version.py) and the deploy flow records as `plugin_expected`.
set -uo pipefail

sha256_of() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$1" 2>/dev/null | cut -d' ' -f1
    elif command -v shasum >/dev/null 2>&1; then
        shasum -a 256 "$1" 2>/dev/null | cut -d' ' -f1
    else
        echo "nohash"
    fi
}

fingerprint_of() {
    local dir="$1"
    if [ ! -d "$dir" ]; then echo "missing"; return 0; fi
    ( cd "$dir" 2>/dev/null || { echo "missing"; exit 0; }
      find . -type f \
          ! -path './__pycache__/*' \
          ! -name '*.pyc' \
          ! -name '*.bak' ! -name '*.bak-*' \
          -print 2>/dev/null \
        | LC_ALL=C sort \
        | while IFS= read -r f; do
              printf '%s %s\n' "$(sha256_of "$f")" "$f"
          done
    ) | sha256sum | cut -c1-12
}

version_of() {
    local dir="$1" v h
    v="$(grep -m1 '^version:' "$dir/plugin.yaml" 2>/dev/null | sed 's/^version:[[:space:]]*//')"
    h="$(sha256_of "$dir/adapter.py" | cut -c1-8)"
    printf '%s+%s\n' "${v:-unknown}" "${h:-nohash}"
}

mode="fingerprint"
if [ "${1:-}" = "--version" ]; then mode="version"; shift
elif [ "${1:-}" = "--both" ]; then mode="both"; shift
fi
dir="${1:-}"
if [ -z "$dir" ]; then
    echo "usage: $(basename "$0") [--version|--both] <plugin-dir>" >&2
    exit 2
fi

case "$mode" in
    version) version_of "$dir" ;;
    both)    printf '%s %s\n' "$(fingerprint_of "$dir")" "$(version_of "$dir")" ;;
    *)       fingerprint_of "$dir" ;;
esac
