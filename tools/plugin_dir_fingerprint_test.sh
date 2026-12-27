#!/usr/bin/env bash
# Hermetic self-check for tools/plugin_dir_fingerprint.sh — the M-449 fix.
#
# The bug it pins: the deploy flow decided "already current" from adapter.py's hash alone, so a
# plugin.yaml version bump (adapter untouched) was never shipped. Every case below is a temp dir;
# no ssh, no nodes, no gateway.
#
#   bash tools/plugin_dir_fingerprint_test.sh
#   → PASS/FAIL lines, last line `N/N passed`; exit 0 only when all pass.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FP="$HERE/plugin_dir_fingerprint.sh"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

pass=0; fail=0
ok()   { printf 'PASS  %s — %s\n' "$1" "$2"; pass=$((pass+1)); }
bad()  { printf 'FAIL  %s — %s\n' "$1" "$2"; fail=$((fail+1)); }
check(){ if [ "$2" = "$3" ]; then ok "$1" "$2"; else bad "$1" "got '$2' want '$3'"; fi; }

P="$TMP/plugin"
mkdir -p "$P/tests"
printf 'x=1\n'        > "$P/adapter.py"
printf 'a=1\n'        > "$P/choices.py"
printf 'r=1\n'        > "$P/runtime.py"
printf 'i=1\n'        > "$P/__init__.py"
printf 'v=1\n'        > "$P/tests/helper.py"
printf 'version: 0.7.0\n' > "$P/plugin.yaml"

# 1. deterministic
f1="$(bash "$FP" "$P")"; f2="$(bash "$FP" "$P")"
check "deterministic" "$f1" "$f2"
[ -n "$f1" ] && [ "$f1" != "missing" ] && ok "fingerprint_shape" "$f1" || bad "fingerprint_shape" "$f1"

# 2. THE BUG: bump plugin.yaml only → fingerprint must move while adapter.py's hash does not.
adapter_before="$(sha256sum "$P/adapter.py" | cut -c1-8)"
printf 'version: 0.7.100\n' > "$P/plugin.yaml"
f_after="$(bash "$FP" "$P")"
adapter_after="$(sha256sum "$P/adapter.py" | cut -c1-8)"
[ "$f_after" != "$f1" ] && ok "plugin_yaml_bump_moves_fingerprint" "$f1 -> $f_after" \
                        || bad "plugin_yaml_bump_moves_fingerprint" "stayed $f1"
check "adapter_hash_unchanged_by_bump" "$adapter_after" "$adapter_before"

# 3. adding a file moves it
printf 'k=1\n' > "$P/newmod.py"
f_new="$(bash "$FP" "$P")"
[ "$f_new" != "$f_after" ] && ok "added_file_moves_fingerprint" "$f_after -> $f_new" \
                           || bad "added_file_moves_fingerprint" "stayed $f_after"
rm -f "$P/newmod.py"

# 4. ignored noise does NOT move it
mkdir -p "$P/__pycache__"
printf 'junk\n' > "$P/__pycache__/adapter.cpython-311.pyc"
printf 'junk\n' > "$P/__pycache__/junk.bin"
printf 'junk\n' > "$P/adapter.py.bak-20261126-000000"
f_noise="$(bash "$FP" "$P")"
check "noise_excluded" "$f_noise" "$f_after"

# 5. version string = <plugin.yaml version>+<sha256(adapter.py)[:8]>
check "version_string" "$(bash "$FP" --version "$P")" "0.7.100+$adapter_after"

# 6. --both = "<fp> <ver>"
check "both_line" "$(bash "$FP" --both "$P")" "$f_noise 0.7.100+$adapter_after"

# 7. missing dir is a stable string, never a crash
check "missing_dir" "$(bash "$FP" "$TMP/nope")" "missing"
check "missing_version" "$(bash "$FP" --version "$TMP/nope")" "unknown+nohash"

printf '\n%s/%s passed\n' "$pass" "$((pass+fail))"
[ "$fail" -eq 0 ] || exit 1
