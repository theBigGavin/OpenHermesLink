#!/usr/bin/env bash
# Publish a release APK: upload it to the gateway's media store and write the version
# manifest the app's self-update badge reads (GET /api/v1/app-version).
#
# Run AFTER tools/release.sh — it picks up the APK that script just produced.
#
#   app/tools/publish.sh              # publish the newest ~/hermeslink-release-*.apk
#
# Two details that are checked here rather than remembered:
#   - the upload goes over the DIRECT port (50191), not the tunnel: a ~35MB POST through
#     Cloudflare hits the 100s proxy timeout and dies with a 524 (measured);
#   - the manifest is written only after the uploaded bytes were downloaded back and their
#     md5 matched — a badge pointing at a corrupt APK is worse than no badge.
set -euo pipefail

cd "$(dirname "$0")/.."
set -a; . ~/.hermes/hermeslink-gw.env; set +a

# Release artefacts only, by NAME: the glob used to be hermeslink-release-*.apk, which also matches
# hermeslink-release-debugui-*.apk — a UI-debug build made after a release would have been published
# to every user (newest wins). Debug builds are named differently and must never reach this path.
# One publisher at a time. A stale background run finishing after a newer one silently rewrote the
# manifest with older versions once already (the notification arrived minutes late, carrying 0.1.134
# over 0.1.136); the lock makes the write order the same as the run order.
LOCK="$HOME/.hermes/hermeslink-publish.lock"
exec 9>"$LOCK"
if ! flock -w 600 9; then
    echo "!! another publish is running (lock: $LOCK)" >&2
    exit 1
fi

# ---- 只刷新清单的签名直链（--refresh-manifest-only）---------------------------------------
# 清单存的是 24h 签名直链（#136）；发布满 24h 后它必然过期，旧做法是人事后手敲
# /api/v1/media/url 重签（2026-11-15 由 owner 在宿主机做了一次）——不是脚本能力。
# 这个开关只做一件事：向网关重签 + 写回清单的 url / url_expires_at / url_resign 三项；
# **不构建、不上传 APK、不改 VERSION/BUILD、不写 VERSION-LOG**（媒体早在存储里，只是签名过期）。
# HERMESLINK_DIRECT_URL 是给自测用的接缝（默认与发布走同一个直连端点）。
if [ "${1:-}" = "--refresh-manifest-only" ]; then
    DIRECT="${HERMESLINK_DIRECT_URL:-https://203.0.113.10:50191}"
    APK_BASE="${HERMESLINK_APK_BASE_URL:-https://203.0.113.10:50191}"
    MANIFEST="${HERMESLINK_APP_LATEST_FILE:-$HOME/.hermes/hermeslink-latest-app.json}"
    [ -f "$MANIFEST" ] || { echo "!! 没有清单可刷新：$MANIFEST" >&2; exit 1; }
    ID=$(python3 - "$MANIFEST" <<'PY'
import json, sys
from pathlib import Path
d = json.loads(Path(sys.argv[1]).read_text())
print((d.get("url") or "").split("/m/")[-1].split("?")[0])
PY
)
    [ -n "$ID" ] || { echo "!! 清单 url 里没有 media_id，无从重签：$MANIFEST" >&2; exit 1; }
    echo "== 重签清单签名直链（media_id=$ID；不构建/不上传/不改版本）=="
    SIGNED=$(curl -sk --max-time 30 "$DIRECT/api/v1/media/url?media_id=$ID" \
      -H "Authorization: Bearer ${HERMESLINK_APP_TOKEN:?app token missing from ~/.hermes/hermeslink-gw.env}")
    URL=$(python3 -c "import sys,json,urllib.parse as u; d=json.load(sys.stdin); print(sys.argv[1] + u.urlsplit(d['url']).query)" \
      "$APK_BASE/m/$ID?" <<<"$SIGNED")
    URL_EXP=$(python3 -c "import sys,json; print(json.load(sys.stdin).get('expires_at',''))" <<<"$SIGNED")
    RESIGN="$DIRECT/api/v1/media/url?media_id=$ID"
    if ! printf '%s' "$URL_EXP" | grep -Eq '^[0-9]+$'; then
        echo "!! 网关没有返回 expires_at（重签不完整，拒绝写坏清单）" >&2; exit 1
    fi
    python3 - "$MANIFEST" "$URL" "$URL_EXP" "$RESIGN" <<'PY'
import json, sys
from pathlib import Path
path = Path(sys.argv[1]); url, exp, resign = sys.argv[2], sys.argv[3], sys.argv[4]
d = json.loads(path.read_text())
before = {"url": (d.get("url") or "").split("?")[0],
          "url_expires_at": d.get("url_expires_at"),
          "url_resign": d.get("url_resign", "<missing>")}
d["url"] = url
d["url_expires_at"] = int(exp)
d["url_resign"] = resign
path.write_text(json.dumps(d, indent=2))
after = {"url": (d.get("url") or "").split("?")[0],
         "url_expires_at": d.get("url_expires_at"),
         "url_resign": d.get("url_resign")}
print("刷新前：", before)
print("刷新后：", after)
PY
    echo "== 完成：仅 url / url_expires_at / url_resign 三项被改写，其余字段未动 =="
    exit 0
fi

# Pick the HIGHEST version NAME, not the newest mtime. A rebuild of an older version is newer on
# disk but lower in the package, and publishing it silently downgrades the update badge
# (measured 2026-10-27: 0.3.1 was rebuilt after 0.4.1 and published over it, so every phone below
# 213 lost its NEW badge and the owner saw "no new version" while a newer build existed).
APK_ARG="${1:-}"
if [ -n "$APK_ARG" ]; then
    APK="$APK_ARG"
else
    newest=$(ls "$HOME"/hermeslink-release-[0-9]*.apk 2>/dev/null \
             | sed 's/.*hermeslink-release-//; s/\.apk$//' | sort -V | tail -1)
    APK="${newest:+$HOME/hermeslink-release-$newest.apk}"
fi
if [[ -z "$APK" ]]; then
    echo "!! no release APK in $HOME (expected hermeslink-release-<ver>.apk)" >&2
    exit 1
fi
case "$(basename "$APK")" in
    *debugui*) echo "!! refusing to publish a UI-debug build: $(basename "$APK")" >&2; exit 1 ;;
esac
[ -n "$APK" ] || { echo "!! no release APK found — run tools/release.sh first"; exit 1; }
NAME=$(basename "$APK" .apk | sed 's/hermeslink-release-//')
# Read the version from the APK, not from local.properties: the file is bumped by every build, so
# after a debug build it names the WRONG code (measured: release 0.1.134 is 138 in the package but
# local.properties already said 139 from the debug build).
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
if [[ -n "${AAPT:-}" ]]; then
    CODE=$("$AAPT" dump badging "$APK" 2>/dev/null | sed -n "s/.*versionCode='\([0-9]*\)'.*/\1/p" | head -1)
fi
CODE=${CODE:-$(grep -E '^hermeslink.versionCode=' local.properties | cut -d= -f2)}
SHA=$(cut -d' ' -f1 "$APK.sha256")

# 版本一致性：要发的包必须就是仓库当前 VERSION/BUILD 打出来的那个。
# 实测踩过两次：release.sh 被门禁拦下 → 磁盘上还是上一版 APK → publish.sh 照样把它发了出去，
# 清单里于是出现"新版本号 + 旧包"，而下载链接看起来完全正常。
ROOT_DIR="$(cd "$(dirname "$0")/../.." && pwd)"
WANT_CODE=$(cat "$ROOT_DIR/BUILD" 2>/dev/null || echo "")
WANT_NAME=$(cat "$ROOT_DIR/VERSION" 2>/dev/null || echo "")
if [ -n "$WANT_CODE" ] && [ "$CODE" != "$WANT_CODE" ]; then
    echo "!! 拒绝发布：APK 的 versionCode=$CODE，但仓库 BUILD=$WANT_CODE" >&2
    echo "   先跑 app/tools/release.sh（它按 VERSION/BUILD 重新打包并过门禁）" >&2
    exit 4
fi

DIRECT="https://203.0.113.10:50191"
PUBLIC="${HERMESLINK_PUBLIC_URL:-https://gateway.example.com}"
# Where the APK download link points. Deliberately the DIRECT public endpoint, not the tunnel:
# inside China the Cloudflare domain is slow or unreachable, and a self-update that takes minutes
# (or times out) is worse than no badge. The App pins this certificate, and its SAN already covers
# 203.0.113.10, so HTTPS to the bare IP is the fast path. Override with HERMESLINK_APK_BASE_URL.
APK_BASE="${HERMESLINK_APK_BASE_URL:-https://203.0.113.10:50191}"
MANIFEST="${HERMESLINK_APP_LATEST_FILE:-$HOME/.hermes/hermeslink-latest-app.json}"

echo "== uploading $NAME (versionCode $CODE) =="
# Content-Type must be explicit: curl sends none for --data-binary, the gateway defaults to
# application/octet-stream, keys its suffix map on that and stores the APK as .bin — the phone
# then holds a file it will not hand to the installer.
RESP=$(curl -sk --max-time 280 -X POST "$DIRECT/api/v1/media" \
  -H "Authorization: Bearer ${HERMESLINK_APP_TOKEN:?app token missing from ~/.hermes/hermeslink-gw.env}" \
  -H "X-Filename: $(basename "$APK")" \
  -H "Content-Type: application/vnd.android.package-archive" \
  --data-binary "@$APK")
ID=$(python3 -c "import sys,json; print(json.load(sys.stdin)['media_id'])" <<<"$RESP")
echo "media_id=$ID"

echo "== verifying the upload round-trip =="
# 下载地址必须是**当场可下的签名直链**（#136）：裸 /m/<id> 现在是 403（link expired or unsigned），
# 人照着清单/日志里的地址下载必失败。向网关要一次签发，把 exp/sig 拼到**直连** base 上：
# 直连在国内更快（不走 Cloudflare），而且清单里存的这条 URL 本身就能直接 200，不再依赖
# /api/v1/app-version 按请求重签来兜底。24h 后过期 —— 每次发布刷新（见清单的 url_expires_at）。
SIGNED=$(curl -sk --max-time 30 "$DIRECT/api/v1/media/url?media_id=$ID" \
  -H "Authorization: Bearer ${HERMESLINK_APP_TOKEN:?app token missing from ~/.hermes/hermeslink-gw.env}")
URL=$(python3 -c "import sys,json,urllib.parse as u; d=json.load(sys.stdin); print(sys.argv[1] + u.urlsplit(d['url']).query)" \
  "$APK_BASE/m/$ID?" <<<"$SIGNED")
URL_EXP=$(python3 -c "import sys,json; print(json.load(sys.stdin).get('expires_at',''))" <<<"$SIGNED")
curl -s -k --max-time 300 -o /tmp/hl-pub-check.apk "$URL"
cmp /tmp/hl-pub-check.apk "$APK" || { echo "!! uploaded bytes differ — NOT publishing"; exit 1; }
rm -f /tmp/hl-pub-check.apk

# ---- 增量补丁 ---------------------------------------------------------------------------
# 22.5MB 的包在两台机器只有 50–85 KB/s 的公网链路上要 5–8 分钟；相邻两版实测 2.2MB 补丁，
# 下载时间降到十几秒。补丁按"上一版 → 这一版"生成，清单里同时记 base 的 sha256，
# 客户端只有在本机安装的包与之逐字节一致时才用补丁，否则退回整包。
PATCH_JSON=""
PREV=$(python3 - "$MANIFEST" <<'PY2'
import json, sys
from pathlib import Path
p = Path(sys.argv[1])
try:
    d = json.loads(p.read_text())
except Exception:
    d = {}
code = int(d.get("version_code") or 0)
m = (d.get("url") or "").split("/m/")[-1].split("?")[0]
print(f"{code} {m} {d.get('sha256','')}")
PY2
)
PREV_CODE=$(awk '{print $1}' <<<"$PREV")
PREV_ID=$(awk '{print $2}' <<<"$PREV")
PREV_SHA=$(awk '{print $3}' <<<"$PREV")
PREV_FILE=$(ls "$HOME/hermeslink/media/${PREV_ID}".* 2>/dev/null | grep -v '\.name$' | head -1)
if [ -n "${PATCH_SKIP:-}" ]; then
    echo "== 增量补丁：已跳过（PATCH_SKIP=1）"
elif [ -z "$PREV_ID" ] || [ "${PREV_CODE:-0}" -ge "$CODE" ] || [ -z "$PREV_FILE" ]; then
    echo "== 增量补丁：没有可比对的上一版（prev=${PREV_CODE:-none} code=$CODE file=${PREV_FILE:-none}）"
elif ! command -v bsdiff >/dev/null; then
    echo "!! 没有 bsdiff，跳过增量补丁（apt-get install bsdiff）"
else
    echo "== 生成增量补丁 $PREV_CODE → $CODE"
    bsdiff "$PREV_FILE" "$APK" /tmp/hl-patch.bin
    PATCH_SHA=$(sha256sum /tmp/hl-patch.bin | cut -d' ' -f1)
    PATCH_BYTES=$(wc -c < /tmp/hl-patch.bin)
    PATCH_ID=$(curl -sk --max-time 280 -X POST "$DIRECT/api/v1/media" \
      -H "Authorization: Bearer ${HERMESLINK_APP_TOKEN:?app token missing from ~/.hermes/hermeslink-gw.env}" \
      -H "X-Filename: hermeslink-patch-${PREV_CODE}-to-${CODE}.bin" \
      -H "Content-Type: application/octet-stream" \
      --data-binary "@/tmp/hl-patch.bin" \
      | python3 -c "import sys,json; print(json.load(sys.stdin)['media_id'])")
    PATCH_JSON=$(python3 - "$PREV_CODE" "$PREV_SHA" "$APK_BASE/m/$PATCH_ID" "$PATCH_SHA" "$PATCH_BYTES" <<'PY3'
import json, sys
code, base_sha, url, sha, size = sys.argv[1:6]
print(json.dumps({"base_version_code": int(code), "base_sha256": base_sha,
                  "url": url, "sha256": sha, "bytes": int(size)}))
PY3
)
    echo "patch media_id=$PATCH_ID ${PATCH_BYTES}B（整包 $(wc -c < "$APK")B）"
    rm -f /tmp/hl-patch.bin
fi

HL_URL_EXP="$URL_EXP" HL_URL_RESIGN="$DIRECT/api/v1/media/url?media_id=$ID" \
python3 - "$MANIFEST" "$NAME" "$CODE" "$URL" "$SHA" "${PATCH_JSON:-}" "$APK" <<'PY'
import json, os, sys, time


def _write_channel(target, channel, payload):
    """Write a channel, but never move it BACKWARDS.

    A stale background publish finishing late rewrote the manifest after a newer one — twice the
    receipt arrived minutes later carrying an older version. The lock serialises writers; this stops
    an older writer from winning. Returns (written, reason).
    """
    import json
    from pathlib import Path

    path = Path(target)
    data = {}
    if path.exists():
        try:
            data = json.loads(path.read_text())
        except Exception:
            data = {}
    current = data if channel is None else (data.get(channel) or {})
    current_code = int(current.get("version_code") or 0)
    new_code = int(payload.get("version_code") or 0)
    if current_code and new_code and new_code < current_code:
        return False, f"{channel or 'release'} is already {current.get('version_name')} ({current_code}); refusing to downgrade to ({new_code})"
    if channel is None:
        data.update(payload)
    else:
        data[channel] = payload
    path.write_text(json.dumps(data, indent=2))
    return True, str(path)

path, name, code, url, sha = sys.argv[1:6]
patch_raw = sys.argv[6] if len(sys.argv) > 6 else ""
apk_path = sys.argv[7] if len(sys.argv) > 7 else ""
try:
    apk_bytes = os.path.getsize(apk_path) if apk_path else None
except OSError:
    apk_bytes = None
payload = {
    "version_name": name,
    "version_code": int(code),
    # url 里带当场签发的 exp/sig，**本身就能直接 200**（#136）；不再是裸 /m/<id>（那会 403）。
    "url": url,
    "sha256": sha,
    # 体积一起写：升级气泡要显示大小与进度，缺了只能显示 0
    # （macOS 清单一直写 size，Android 缺 —— 就是两套字段名的老问题）。
    **({"bytes": apk_bytes, "size": apk_bytes} if apk_bytes else {}),
    # 直链到期时间（epoch 秒）：24h 后过期，下次发布刷新。给人看"这条地址还能下多久"。
    **({"url_expires_at": int(exp)} if (exp := os.environ.get("HL_URL_EXP") or "").isdigit() else {}),
    # 重签入口：直链过期后按 media_id 重签（--refresh-manifest-only 也写这一项）。缺了它，
    # 门禁 (c) 会在直链过期的第 25 小时把清单判红（R-2）。
    **({"url_resign": os.environ["HL_URL_RESIGN"]} if os.environ.get("HL_URL_RESIGN") else {}),
    "published_at": int(time.time()),
}
if patch_raw:
    payload["patch"] = json.loads(patch_raw)
ok, reason = _write_channel(path, None, payload)
if not ok:
    print(f"!! NOT publishing: {reason}", file=sys.stderr)
    raise SystemExit(3)
print(f"manifest -> {reason}")
PY
STATUS=$?
if [[ $STATUS -ne 0 ]]; then
    echo "!! manifest not updated (see above) — the live channel is newer than this artefact" >&2
    exit $STATUS
fi

# 打印的地址必须**能直接下载**（#136）：$URL 是网关刚签发、落在直连端点上的签名直链
# （带 exp/sig，24h 内 curl 一下就能下）。裸 /m/<id> 会 403（link expired or unsigned）。
# 过期后按 media_id 重签：$DIRECT/api/v1/media/url?media_id=$ID
echo "== published: $URL =="
echo "   （直链带签名 exp/sig，24h 内可直接下载；过期重签入口：$DIRECT/api/v1/media/url?media_id=$ID）"
echo "users on an older build now see the red NEW badge in Settings"
