#!/usr/bin/env bash
# Publish the UI-debug build as the SECOND channel, next to the release one.
#
#   app/tools/publish_debug.sh                 # upload the newest ~/hermeslink-release-debugui-*.apk
#
# The gateway serves ~/.hermes/hermeslink-latest-app.json verbatim, so the debug channel is just a
# nested `debug` object in the same manifest. Release publishes stay untouched: publish.sh rewrites
# the top-level fields only, this script merges the `debug` key in.
#
# The app shows this channel in Settings, behind the hidden engineering mode (7 taps on the version
# line), so the owner can switch between release and debug without asking for a link.
set -euo pipefail
cd "$(dirname "$0")/.."

APP_TOKEN="${HERMESLINK_APP_TOKEN:-$(grep '^HERMESLINK_APP_TOKEN=' "$HOME/.hermes/hermeslink-gw.env" | cut -d= -f2-)}"
BASE="${HERMESLINK_GW_BASE:-http://127.0.0.1:8890}"
MANIFEST="$HOME/.hermes/hermeslink-latest-app.json"

# One publisher at a time. A stale background run finishing after a newer one silently rewrote the
# manifest with older versions once already (the notification arrived minutes late, carrying 0.1.134
# over 0.1.136); the lock makes the write order the same as the run order.
LOCK="$HOME/.hermes/hermeslink-publish.lock"
exec 9>"$LOCK"
if ! flock -w 600 9; then
    echo "!! another publish is running (lock: $LOCK)" >&2
    exit 1
fi

APK=$(ls -t "$HOME"/hermeslink-release-debugui-*.apk 2>/dev/null | head -1)
if [[ -z "$APK" ]]; then
    echo "!! no UI-debug APK in $HOME — build one with: app/tools/release.sh <ver> --debug-ui" >&2
    exit 1
fi

NAME=$(basename "$APK" .apk | sed 's/hermeslink-release-debugui-//')
SHA=$(sha256sum "$APK" | cut -d' ' -f1)
SIZE=$(stat -c%s "$APK")
echo "== uploading debug $NAME ($SIZE bytes) =="

RESP=$(curl -sS -X POST "$BASE/api/v1/media" \
    -H "Authorization: Bearer $APP_TOKEN" \
    -H "Content-Type: application/vnd.android.package-archive" \
    -H "X-SHA256: $SHA" \
    -H "X-Filename: hermeslink-debugui-$NAME.apk" \
    --data-binary "@$APK")
echo "$RESP" | grep -q '"ok": *true' || { echo "!! upload failed: $RESP" >&2; exit 1; }
URL=$(echo "$RESP" | python3 -c 'import json,sys; print(json.load(sys.stdin)["url"])')

# versionCode: read it from the APK so the app can compare without trusting the file name.
# aapt2 is the authority: the binary AndroidManifest is not greppable (the string table happily
# matched the OTHER build's code when both APKs sat in the same directory).
# aapt2 is the authority for versionCode; ANDROID_HOME is not always exported in the shell that
# runs this script, so look where the SDK actually lives before giving up.
find_aapt2() {
    if command -v aapt2 >/dev/null 2>&1; then command -v aapt2; return; fi
    local d
    for d in "${ANDROID_HOME:-}" "${ANDROID_SDK_ROOT:-}" "$HOME/android-sdk"; do
        [[ -n "$d" ]] || continue
        ls -d "$d"/build-tools/*/aapt2 2>/dev/null | sort -V | tail -1 && return
    done
}
AAPT=$(find_aapt2 || true)
CODE=""
if [[ -n "${AAPT:-}" ]]; then
    CODE=$("$AAPT" dump badging "$APK" 2>/dev/null | sed -n "s/.*versionCode='\([0-9]*\)'.*/\1/p" | head -1)
fi
[[ -n "${CODE:-}" ]] || echo "!! could not read versionCode from $APK (publishing 0 = unknown)" >&2

python3 - "$MANIFEST" "$NAME" "${CODE:-0}" "$URL" "$SHA" "$SIZE" <<'PY'
import json, sys, time
from pathlib import Path

manifest, name, code, url, sha, size = sys.argv[1:7]
path = Path(manifest)
data = {}
if path.exists():
    try:
        data = json.loads(path.read_text())
    except Exception:
        data = {}
# Merge, never replace: the release channel is publish.sh's business.
current = (data.get("debug") or {}) if isinstance(data, dict) else {}
if int(current.get("version_code") or 0) > int(code or 0):
    # A stale run finishing late must not move the channel backwards (this happened: an old
    # background publish's receipt arrived minutes after a newer one).
    print(f"!! NOT publishing: debug channel is already "
          f"{current.get('version_name')} ({current.get('version_code')})", file=sys.stderr)
    raise SystemExit(3)
data["debug"] = {
    "version_name": name,
    "version_code": int(code or 0),
    "url": url,
    "sha256": sha,
    "bytes": int(size),
    "published_at": int(time.time()),
}
path.write_text(json.dumps(data, indent=2))
print("debug channel ->", url)
PY

echo "== published debug channel: $URL =="
