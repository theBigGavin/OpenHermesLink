#!/usr/bin/env bash
# macos 端的门禁：把今天踩过的坑逐条变成会红的检查。
#
#   ./tools/gate.sh            # 全部（静态 + 单测 + 线上端点）
#   ./tools/gate.sh --offline  # 跳过需要网关的两项
#
# 每条对应一次真实事故，不是想象出来的检查：
#   G1 raw string 插值   → hello 发了非法 JSON，订阅从未建立（安卓收 4 条、Mac 收 3 条）
#   G2 端点证书/指纹一致 → 换证书把客户端锁死，Ping 正常但一条消息都收不到
#   G3 Markdown 解析     → 渲染器崩/丢内容（纯函数测试）
#   G4 图标只用 SF Symbol→ 字面 "•" 当图标，字号字重不跟随系统
#   G6 设置页同页同序    → mac 多一页/少一页/顺序不同（Android 是唯一真源）
#   G7 设计 token 双向覆盖 → 一端改了 token、另一端漏抄（Android 是唯一真源）
#   G8 视图必须真用 token → token 定义了却没人用（裸色值/裸尺寸混进视图）
#   G9 小程序 WebView 只走直连腿 → browserURL（CF 隧道域名）进 WebView，pin 必拒、页面静默空白
#   G10 小程序加载失败必须可见 → 地址进不了 WebView（pin 不认 / 不可用）时不许纯黑空白、零提示
#   G11 小程序加载失败可自诊    → 失败面要看得出类别（证书/超时/DNS/HTTP）+ 主机 + 地址 + 重试
#   G12 输入框可滚动 + 回车按光标走 → TextField(axis:.vertical) 不可滚、回车追加到末尾（M-432）
#   G13 当前模型链路        → 打开会话不发 runtime.get / 不处理 op=runtime（M-423）
#   G14 输入框绘制期改布局 → 文本视图自撑高度/在 draw/layout 里改 frame（M-436 SIGABRT 崩溃回归）
#   G16 markdown 表格     → 总宽 < 可用宽 / 单元格列内换行（M-437：fittedWidths 填满 + fixedSize 不换行）
#   G17 三栏同宽并排读数   → mac↔Android 栏宽不同口径（M-387/A-419：pane≥680 才 dock，逐项差 >2 即红）
#   G18 面板背景同源       → 面板背景 != 对话页背景（M-386：两条入口都必须委派到主题 surface）
set -uo pipefail
cd "$(dirname "$0")/.."

PASS=0; FAIL=0
ok()   { echo "  ✅ $1"; PASS=$((PASS+1)); }
bad()  { echo "  ❌ $1"; FAIL=$((FAIL+1)); }
OFFLINE=0
[ "${1:-}" = "--offline" ] && OFFLINE=1

echo "== G1 hello 帧：raw string 里必须用 \\#(...) 插值"
# 反例（今天真实存在过）：#""" {"op":"hello","since_seq":\(sinceSeq)} """#
if python3 - <<'PY'
import pathlib, re, sys
bad = []
for f in pathlib.Path("Sources").rglob("*.swift"):
    txt = f.read_text()
    for block in re.findall(r'#"""[\s\S]*?"""#', txt) + re.findall(r'#"[^"\n]*"#', txt):
        # 裸 \( ) 在 raw string 里不会被插值，会原样发出去 → 非法 JSON
        if re.search(r'(?<!\#)\\\(', block):
            bad.append(f"{f.name}: {block.strip()[:60]}")
if bad:
    print("\n".join(bad)); sys.exit(1)
PY
then ok "没有裸插值"; else bad "raw string 里有 \( ) 未转义（会发非法 JSON）"; fi

echo "== G2 端点证书与下发的指纹一致（每台客户端都有一条能连的路）"
if [ "$OFFLINE" = "1" ]; then
  echo "  ⏭  跳过（--offline）"
else
  if python3 - <<'PY'
import json, subprocess, ssl, base64, hashlib, os, re, sys, pathlib, urllib.request

api = os.environ.get("GATE_API", "https://127.0.0.1:50191").rstrip("/")
tok = os.environ.get("GATE_TOKEN", "").strip()
env = pathlib.Path.home()/".hermes/hermeslink-gw.env"
if not tok and env.exists():
    for line in env.read_text().splitlines():
        if line.startswith("HERMESLINK_APP_TOKEN="):
            tok = line.split("=",1)[1].strip()
if not tok:
    print("  找不到 token（设 GATE_TOKEN 或在服务器上跑）"); sys.exit(1)

def get(path):
    req = urllib.request.Request(api+path, headers={"Authorization": "Bearer "+tok})
    ctx = ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = ssl.CERT_NONE
    return json.load(urllib.request.urlopen(req, context=ctx, timeout=10))

pins = set(get("/api/v1/endpoints")["cert_pins"])
problems, notes = [], []

def cert_of(host, port):
    out = subprocess.run(["bash","-c",
        f"echo | openssl s_client -connect {host}:{port} -servername {host} 2>/dev/null | openssl x509 -outform DER"],
        capture_output=True)
    return out.stdout

def sans(host, port):
    """证书里的 DNS SAN 列表。不用 `openssl x509 -checkhost`：macOS 自带的是 LibreSSL，
    有的版本没有这个选项，结果会是"不匹配"而不是"不支持" —— 门禁不能靠运气。"""
    text = subprocess.run(["bash","-c",
        f"echo | openssl s_client -connect {host}:{port} -servername {host} 2>/dev/null | openssl x509 -noout -text"],
        capture_output=True, text=True).stdout
    return re.findall(r"DNS:([^,\s]+)", text)

def hostname_ok(host, port):
    for san in sans(host, port):
        if san == host:
            return True
        if san.startswith("*.") and host.endswith(san[1:]) and host.count(".") == san.count("."):
            return True
    return False

def issuer_is_public(host, port):
    out = subprocess.run(["bash","-c",
        f"echo | openssl s_client -connect {host}:{port} -servername {host} 2>/dev/null | openssl x509 -noout -issuer"],
        capture_output=True, text=True).stdout
    return "HermesLink" not in out and "hermeslink" not in out

for platform in ("android", "macos"):
    for u in get("/api/v1/endpoints?platform="+platform)["direct"]:
        hostport = u.split("//",1)[1].split("/")[0]
        h, _, port = hostport.partition(":")
        port = port or "443"
        der = cert_of(h, port)
        if not der:
            # 局域网/tailnet 地址从这台机器不一定可达：不算失败，但要报出来。
            notes.append(f"{platform}: {hostport} 测不到证书（可能只在该网段可达）")
            continue
        pin = base64.b64encode(hashlib.sha256(der).digest()).decode()
        if pin not in pins:
            problems.append(f"{platform}: {hostport} 叶子指纹不在下发列表里 → 客户端握手必失败")
        elif issuer_is_public(h, port) and not hostname_ok(h, port):
            problems.append(f"{platform}: {hostport} 公信证书但主机名不匹配 → 系统信任链校验失败")
        elif not issuer_is_public(h, port) and not hostname_ok(h, port):
            notes.append(f"{platform}: {hostport} 自签且主机名不匹配（靠指纹放行，符合预期）")

for n in notes: print("  · "+n)
if problems:
    print("\n".join("  "+p for p in problems)); sys.exit(1)
print(f"  {len(pins)} 个指纹与所有可达 direct 端点一致")
PY
  then ok "端点/指纹/主机名自洽"; else bad "端点与指纹不一致（会导致握手失败且无法自恢复）"; fi
fi

echo "== G3 Markdown 解析单测"
# 口径（2026-11-19 修）：旧写法 `swift test … | tail -3 | grep -q "… with 0 failures"` 卡**位置**，
# 而新版 Swift 的 `swift test` 在 XCTest 汇总行之后还会打印 swift-testing 的收尾行 —— `tail -3`
# 取不到那条汇总，于是 0 失败也判红（复跑出现过「FAIL — Executed 300 tests, with 0 failures」的
# 自相矛盾读数）。改为在**全量输出**里取最后一条汇总行，以 M（failures 数）为准：
#   M=0 即过；M>0 判红；**取不到该行**（编译失败 / 根本没跑到用例）同样判红。不靠退出码、不恒绿。
G3_OUT=$(swift test --filter MarkdownTests 2>&1)
G3_SUM=$(printf '%s\n' "$G3_OUT" | grep -oE "Executed [0-9]+ tests?, with [0-9]+ failures?" | tail -1)
G3_M=$(printf '%s\n' "$G3_SUM" | grep -oE "[0-9]+ failures?" | grep -oE "[0-9]+" | tail -1)
if [ -n "$G3_SUM" ] && [ "${G3_M:-1}" -eq 0 ]; then
  ok "解析用例全过（${G3_SUM}）"
else
  printf '%s\n' "$G3_OUT" | tail -12
  bad "Markdown 用例失败"
fi

echo "== G4 图标只用 SF Symbols（不许用字符/emoji 当图标）"
if python3 - <<'PY'
import pathlib, re, sys
# 允许的字符：中文标点、排版符号，以及 '•' —— 它只出现在 Markdown **解析**里
# （把 "• " 识别成列表项），不是渲染用的图标；'】》' 同理，是裸 URL 尾标点集合
# （Markdown.swift 的 urlTrailing），不进任何 Image(systemName:)。
allow = set("·…—–“”‘’「」（）：，。、！？　→•】》")
sym = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u2000-\u2BFF\u3000-\u303F]")
hits = []
for f in pathlib.Path("Sources").rglob("*.swift"):
    for n, line in enumerate(f.read_text().splitlines(), 1):
        code = line.split("//")[0]
        for ch in sym.findall(code):
            if ch in allow or "\u4e00" <= ch <= "\u9fff":
                continue
            hits.append(f"{f.name}:{n}: '{ch}'")
            break
if hits:
    print("\n".join(hits)); sys.exit(1)
PY
then ok "全部为 SF Symbols"; else bad "发现用字符当图标"; fi

echo "== G6 设置页与 Android 同页同序"
# Android 是唯一真源：mac 多一页/少一页/顺序不同都在这里红。
if python3 "$(cd "$(dirname "$0")/../.." && pwd)/tools/check_settings_parity.py"; then
  ok "设置页与 Android 同页同序"
else
  bad "设置页集合或顺序与 Android 不一致"
fi

echo "== G7 设计 token 双向全覆盖（Android 是唯一真源）"
# 旧判据只比同名 19 项，缺 41 个颜色/行高也报绿；现在 missing/extra/mismatch 任一非 0 即红。
if python3 "$(cd "$(dirname "$0")/../.." && pwd)/tools/check_design_tokens.py"; then
  ok "设计 token 与 Android 双向一致"
else
  bad "设计 token 缺失/多余/值不等（见上方 MISSING/EXTRA/MISMATCH）"
fi

echo "== G8 全部视图必须真的用上 token（不许只补不用）"
# 扫描面是所有含 `body:` 的视图文件（不只是一开始的四个聊天面），
# 裸色值、裸 padding/spacing/cornerRadius/frame(width) 都算红。
if python3 "$(cd "$(dirname "$0")/../.." && pwd)/tools/check_token_usage.py"; then
  ok "全部视图走 token"
else
  bad "视图仍有裸色值/裸尺寸（见上方 file:line）"
fi

echo "== G9 小程序 WebView 只走直连腿（browserURL 不得进 WebView）"
# M-431：browserURL 是 CF 隧道域名，证书不在客户端 pin 集合里 —— 塞进 WKWebView 必被 TLS
# 挑战拒掉，页面静默空白（另一条腿 app.url/*.d.example.com 才有画面）。系统浏览器才用 browserURL。
# 判据：扫 Sources 里所有 WebView 宿主文件（含 WKWebView / makeWebView( 的），出现 browserURL 即红；
# 另查任何文件里 browserURL 与加载动词同现；再查定义 `webViewURL` 的地方**不许**回退到 browserURL
# （清单 url 为空时回退＝又把隧道域名塞进 WebView）。单测 MiniAppWebURLTests 在 m1 守运行时，
# 这一条在任何机器上守源码（不需要 swift）。HL_G9_SRC 可覆盖扫描根（自检喂合成夹具用）。
if HL_G9_SRC="${HL_G9_SRC:-Sources}" python3 - <<'PY'
import os, pathlib, re, sys
src = pathlib.Path(os.environ.get("HL_G9_SRC", "Sources"))
hosts, bad = 0, []
for f in sorted(src.rglob("*.swift")):
    # 去行注释后再判宿主：注释里提到 WKWebView（如 Models.swift 的说明）不该被当成宿主。
    lines = [line.split("//")[0] for line in f.read_text().splitlines()]
    text = "\n".join(lines)
    is_host = ("WKWebView" in text) or ("makeWebView(" in text)
    if is_host:
        hosts += 1
    for n, code in enumerate(lines, 1):
        if "browserURL" not in code:
            continue
        if is_host:
            bad.append(f"{f}:{n}: WebView 宿主里出现 browserURL：{code.strip()[:90]}")
        elif re.search(r"\.load\s*\(|loadHTMLString|URLRequest", code):
            bad.append(f"{f}:{n}: browserURL 进入加载路径：{code.strip()[:90]}")
    # webViewURL 定义体（`{ ... }` 之间）不许出现 browserURL：空 url 会回退到隧道域名（M-431）。
    for m in re.finditer(r"var\s+webViewURL[^\n]*\{([^}]*)\}", f.read_text()):
        if "browserURL" in m.group(1):
            bad.append(f"{f}: webViewURL 定义里出现 browserURL（空 url 会回退到隧道域名，M-431）")
if bad:
    print("\n".join(bad)); sys.exit(1)
print(f"  {hosts} 个 WebView 宿主，browserURL 均未进入 WebView；webViewURL 未回退到隧道域名")
PY
then ok "browserURL 未进入 WebView（只走直连腿）"; else bad "browserURL 进了 WebView（pin 必拒 → 静默空白，M-431）"; fi

echo "== G10 小程序加载失败必须可见 + pin 冲突有可操作提示"
# M-428：地址进不了 WebView（pin 不认那张叶子 / 地址根本不可用）时，过去只有一行 web.load，
# 页面纯黑、零提示。判据（缺一即红）：
#   ① 有可见失败面 MiniAppLoadFailure（原因 + 重试动作）；
#   ② 每个用了 MiniAppWebHost 的宿主都挂上它（不许有宿主静默空白）；
#   ③ 桥在 didFail / didFailProvisionalNavigation 两条路上都回报失败；
#   ④ 失败状态真的可达（有人把 loadStates 置成 .failed），不是只定义不使用。
# HL_G10_SRC 可覆盖扫描根（自检喂合成夹具用）。
if HL_G10_SRC="${HL_G10_SRC:-Sources}" python3 - <<'PY'
import os, pathlib, re, sys
root = pathlib.Path(os.environ.get("HL_G10_SRC", "Sources"))
files = sorted(root.rglob("*.swift"))
read = lambda p: p.read_text()
bad = []

# ① 可见失败面 + 重试动作 + pin 冲突判别（isDirectLeg → 可操作提示）
faces = [f for f in files if re.search(r"struct\s+MiniAppLoadFailure\b", read(f))]
if not faces:
    bad.append("没有定义 MiniAppLoadFailure —— 加载失败没有可见面")
else:
    body = read(faces[0])
    if not re.search(r"onRetry|action", body):
        bad.append(f"{faces[0]}: MiniAppLoadFailure 没有重试动作（onRetry/action）")
    if "isDirectLeg" not in body:
        bad.append(f"{faces[0]}: 失败面没有 pin 冲突判别（isDirectLeg）—— 隧道域名只给通用「失败」，无操作提示")

# ② 每个 WebView 宿主都挂上失败面
for f in files:
    if "MiniAppWebHost(" in read(f) and "MiniAppLoadFailure" not in read(f):
        bad.append(f"{f}: 用了 MiniAppWebHost 却没挂 MiniAppLoadFailure（失败会静默空白）")

# ③ 桥的两条失败回调都要把失败交回宿主（只认 App 的桥：定义 MiniAppLoadEvent 且做导航代理；
#    命令行探针的 NavSpy 只记账、没有宿主界面，不算）
bridges = [f for f in files
           if "WKNavigationDelegate" in read(f) and "MiniAppLoadEvent" in read(f)]
if not bridges:
    bad.append("找不到 App 的导航桥（WKNavigationDelegate + MiniAppLoadEvent）")
for f in bridges:
    text = read(f)
    if not re.search(r"didFailProvisionalNavigation[\s\S]{0,600}?\.failed", text):
        bad.append(f"{f}: didFailProvisionalNavigation 没把失败交回宿主")
    if "didFail navigation" not in text or not re.search(r"didFail navigation[\s\S]{0,600}?\.failed", text):
        bad.append(f"{f}: didFail 没把失败交回宿主")

# ④ 失败状态可达
if not any(re.search(r"loadStates\[[^\]]*\]\s*=\s*\.failed", read(f)) for f in files):
    bad.append("没有代码把 loadStates 置成 .failed —— 失败状态不可达（判据形同虚设）")

if bad:
    print("\n".join(bad)); sys.exit(1)
print(f"  失败面已挂上（{len(faces)} 个定义，宿主全覆盖，失败状态可达）")
PY
then ok "加载失败可见（失败面 + 重试 + 两条失败回调 + 状态可达）"; else bad "小程序加载失败会静默空白 / pin 冲突无提示（M-428）"; fi

echo "== G11 小程序加载失败可自诊（类别 + 主机 + 地址 + 重试）"
# M-428 的第二格：光有「失败 + 重试」不够 —— 用户/排障要能看出**哪种失败**（证书不被信任 /
# 超时 / DNS / HTTP）、**哪台主机**、**哪条地址**。过去只回传 error.localizedDescription，
# 一句话里既没有类别也没有主机/地址（修前形状 → 本判据红）。缺一即红。
# HL_G11_SRC 可覆盖扫描根（自检喂合成夹具用）。
if HL_G11_SRC="${HL_G11_SRC:-Sources}" python3 - <<'PY'
import os, pathlib, re, sys
root = pathlib.Path(os.environ.get("HL_G11_SRC", "Sources"))
files = sorted(root.rglob("*.swift"))
read = lambda p: p.read_text()
bad = []

def struct_body(text, name):
    m = re.search(r"(?m)^(?:struct|final class|class)\s+" + re.escape(name) + r"\b.*$", text)
    if not m:
        return None
    rest = text[m.start():]
    end = re.search(r"(?m)^\}", rest)
    return rest[:end.start()] if end else rest

faces = [f for f in files if re.search(r"struct\s+MiniAppLoadFailure\b", read(f))]
if not faces:
    bad.append("没有定义 MiniAppLoadFailure —— 加载失败没有可见面")
else:
    seg = struct_body(read(faces[0]), "MiniAppLoadFailure") or ""
    for needle, why in [
        ("kind", "失败面没显示失败**类别**（证书不被信任 / 超时 / DNS / HTTP）"),
        ("host", "失败面没显示**主机**（排障要知道是哪台）"),
        ("url", "失败面没显示**具体地址**（排障要定位到哪条地址）"),
        ("onRetry", "失败面没有**重试**入口"),
    ]:
        if needle not in seg:
            bad.append(f"{faces[0]}: {why}")

kind_files = [f for f in files if re.search(r"enum\s+MiniAppLoadErrorKind\b", read(f))]
if not kind_files:
    bad.append("没有 MiniAppLoadErrorKind —— 失败没有分类，用户分不清证书 / 超时 / DNS / HTTP")
elif "certificate" not in read(kind_files[0]):
    bad.append(f"{kind_files[0]}: 分类里没有 certificate —— 「证书不被信任」认不出来（M-428 根因）")

if bad:
    print("\n".join(bad)); sys.exit(1)
print("  失败面带类别 + 主机 + 地址 + 重试；分类含 certificate")
PY
then ok "加载失败可自诊（类别 + 主机 + 地址 + 重试）"; else bad "加载失败不可自诊（缺类别/主机/地址/重试，M-428）"; fi

echo "== G12 输入框可滚动 + 回车按光标走（不再追加到末尾）"
# M-432：旧实现是 `TextField(axis:.vertical).lineLimit(1...4)` —— 只显示封顶 4 行、自身没有
# 滚动容器（粘 40 行看不到/改不了），且回车由 SwiftUI 追加到末尾（光标在中间也落末尾）。
# 判据（缺一即红）：
#   ① 有 `NSTextView` 套 `NSScrollView` 的宿主（AppKit 原生文本系统，能滚）；
#   ② 宿主的回车族（insertNewline）走 `ComposerInput.apply`（光标处插入的唯一真源）；
#   ③ `ComposerInput.apply` 必须带 `selection:` 参数（无光标入口从 API 上就不存在）；
#   ④ `composerField` 不再是 `TextField(axis:.vertical)`。
# HL_G12_SRC 可覆盖扫描根（自检喂合成夹具用）。
if HL_G12_SRC="${HL_G12_SRC:-Sources}" python3 - <<'PY'
import os, pathlib, re, sys
root = pathlib.Path(os.environ.get("HL_G12_SRC", "Sources"))
files = sorted(root.rglob("*.swift"))
read = lambda p: p.read_text()
bad = []

hosts = [f for f in files if "NSScrollView" in read(f) and re.search(r"\bNSTextView\b", read(f))]
if not hosts:
    bad.append("没有 NSTextView+NSScrollView 宿主 —— 输入框不可滚（M-432 症状②）")
elif not any("insertNewline" in read(f) and "ComposerInput.apply" in read(f) for f in hosts):
    bad.append("宿主没把 insertNewline 交给 ComposerInput.apply —— 回车不按光标走（M-432 症状①）")

for f in files:
    if "composerField" in read(f) and re.search(r"TextField\s*\([^)]*axis\s*:\s*\.vertical", read(f), re.S):
        bad.append(f"{f}: composerField 仍是 TextField(axis:.vertical)（不可滚）")

ci = [f for f in files if f.name == "ComposerInput.swift"]
if not ci:
    bad.append("找不到 ComposerInput.swift")
elif not re.search(r"func\s+apply\([^)]*selection\s*:", read(ci[0])):
    bad.append(f"{ci[0]}: ComposerInput.apply 没有 selection 参数 —— 无光标输入（M-432 症状①）")

if bad:
    print("\n".join(bad)); sys.exit(1)
print(f"  输入框宿主 {len(hosts)} 个：NSTextView+NSScrollView + 回车走 ComposerInput.apply + selection 参数")
PY
then ok "输入框可滚动且回车按光标走"; else bad "输入框不可滚 / 回车不按光标走（M-432）"; fi

echo "== G13 当前模型链路：打开会话发 runtime.get + 处理 op=runtime + 解析口径（M-423）"
# M-423：mac 端原来 runtime.get / op=runtime **零实现** —— 从不问节点 → 只能显示卡片里的旧值或
# 「—」。判据（缺一即红）：
#   ① 有出站 `runtime.get` 帧构造（不问节点 = 缺陷形状本身）；
#   ② 帧分发表里有 `case "runtime":`（收到 op=runtime 不处理 = 徽标永不更新）；
#   ③ 有 `requestRuntime(` 调用（打开会话/详情时真的要发）；
#   ④ 当前模型的解析口径存在，且读 runtime 又保留 `/model` 卡片兜底（runtime 主源 + 卡片退路）。
# HL_G13_SRC 可覆盖扫描根（自检喂合成夹具用）。
if HL_G13_SRC="${HL_G13_SRC:-Sources}" python3 - <<'PY'
import os, pathlib, re, sys
root = pathlib.Path(os.environ.get("HL_G13_SRC", "Sources"))
files = sorted(root.rglob("*.swift"))
read = lambda p: p.read_text()
bad = []

# ① 出站请求：有 runtime.get 帧（App → 网关 → 节点）。
if not any('"runtime.get"' in read(f) for f in files):
    bad.append("没有任何地方构造 runtime.get 帧 —— mac 从不问节点当前模型（M-423 缺陷形状）")

# ② 入站：帧分发把 op=runtime 接住（不是落进 default: break）。
if not any(re.search(r'case\s+"runtime"\s*:', read(f)) for f in files):
    bad.append('帧分发表里没有 case "runtime" —— op=runtime 被丢弃，徽标永不更新（M-423）')

# ③ 调用点：会话打开/详情路径发出请求。
if not any(re.search(r'\brequestRuntime\s*\(', read(f)) for f in files):
    bad.append("没有调用 requestRuntime(...) —— 打开会话不会请求当前模型（M-423）")

# ④ 解析口径：runtime 主源 + /model 卡片(current_model) 兜底，二者都在同一模块里。
resolver = [f for f in files if "CurrentModelResolver" in read(f) or "enum ModelBadge" in read(f)]
if not resolver:
    bad.append("没有 CurrentModelResolver / ModelBadge —— 当前模型没有唯一解析口径")
else:
    body = "\n".join(read(f) for f in files)
    if not re.search(r'RuntimeModel\b', body):
        bad.append("当前模型解析里没有 RuntimeModel —— 不读 op=runtime 的来源")
    if "current_model" not in body:
        bad.append("没有 /model 卡片的 current_model 兜底 —— 冷启动/旧插件无 runtime 帧时无退路")

if bad:
    print("\n".join(bad)); sys.exit(1)
print("  runtime.get 出站 + op=runtime 入站 + 打开即请求 + 解析口径（runtime→卡片→未知）齐全")
PY
then ok "当前模型链路齐全（runtime.get 出站 + op=runtime 入站 + 打开即请求 + 解析口径）"; else bad "当前模型链路缺失（M-423）"; fi

echo "== G14 输入框：固定容器 + 绘制/布局路径不改 frame（M-436 崩溃回归）"
# M-436：M-432 把文档 frame 的更新放进 draw/layout 路径（`layout()` 里 setFrame / draw 里改约束）。
# 在 SwiftUI 宿主里这等于「绘制期改布局」：NSTextView.drawRect → _resizeTextViewForTextContainer:
# → setFrameSize: → NSHostingView.beginTransaction() → NSWindow _postWindowNeedsUpdateConstraints
# → NSException → abort（SIGABRT）。判据（缺一即红）：
#   ① 不覆写 layout()，且 draw(_:) 体里不改 frame（任何 draw/layout 路径都不碰 frame）；
#   ② 光标跟随：有 scrollRangeToVisible（滚动到插入点可见，而不是滚回第一行）；
#   ③ 容器高度只由行数上限决定：外层高度走 `fieldHeight(measuredTextHeight:)` 封顶；
#   ④ 行数上限仍来自 ComposerLayout.maxLines（与 Android 同源，= 4）。
# 行为面（粘贴 100 行不崩、滚到末尾）由 ComposerPasteCrashTests / ComposerTextViewTests 在 m1 守。
# HL_G14_SRC 可覆盖扫描根（自检喂合成夹具用）。
if HL_G14_SRC="${HL_G14_SRC:-Sources}" python3 - <<'PY'
import os, pathlib, re, sys
root = pathlib.Path(os.environ.get("HL_G14_SRC", "Sources"))
files = sorted(root.rglob("*.swift"))
read = lambda p: p.read_text()
bad = []

def func_body(text, header_regex):
    m = re.search(header_regex, text)
    if not m:
        return None
    i = text.find("{", m.end())
    if i < 0:
        return None
    depth = 0
    for j in range(i, len(text)):
        c = text[j]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return text[i:j+1]
    return text[i:]

comp = [p for p in files if p.name == "ComposerTextView.swift"]
if not comp:
    bad.append("找不到 ComposerTextView.swift")
else:
    body = read(comp[0])
    if re.search(r"override\s+func\s+layout\s*\(", body):
        bad.append(f"{comp[0]}: 覆写了 layout() —— 布局路径里改 frame 会触发 SwiftUI 宿主约束更新（M-436）")
    draw = func_body(body, r"override\s+func\s+draw\s*\(")
    if draw and re.search(r"setFrame|self\.frame\s*=|\.frame\s*=", draw):
        bad.append(f"{comp[0]}: draw(_:) 里改了 frame —— 绘制期改布局（M-436 崩溃栈）")
    if "scrollRangeToVisible" not in body:
        bad.append(f"{comp[0]}: 没有 scrollRangeToVisible —— 输入/粘贴后不滚动到插入点（会停在第一行）")
    if "fieldHeight(measuredTextHeight" not in body:
        bad.append(f"{comp[0]}: 容器高度没走 fieldHeight(measuredTextHeight:) —— 高度不再由行数上限定")

layout_files = [p for p in files if p.name == "ComposerInput.swift"]
if not layout_files:
    bad.append("找不到 ComposerInput.swift")
elif not re.search(r"maxLines\s*=\s*4\b", read(layout_files[0])):
    bad.append(f"{layout_files[0]}: 行数上限不是 4（ComposerLayout.maxLines 与 Android 同源）")

if bad:
    print("\n".join(bad)); sys.exit(1)
print("  输入框：绘制/布局路径不改 frame + 光标跟随 + 高度上限 4 行")
PY
then ok "输入框绘制/布局不改 frame、光标跟随、上限 4 行（M-436）"; else bad "输入框在绘制或布局路径改 frame / 不跟随光标（M-436 崩溃）"; fi

echo
# 跨端词表：与 Android 共用 i18n/glossary.tsv，任一端偏离即失败。
if ! python3 "$(cd "$(dirname "$0")/../.." && pwd)/tools/check_i18n_glossary.py"; then
  echo "!! 跨端文案与 i18n/glossary.tsv 不一致"
  FAIL=$((FAIL + 1))
fi

echo "== G16 markdown 表格占满气泡宽度 + 单元格不换行（M-437）"
# owner 2026-11-25 报（0.7.99/416，附截图）：M-426 修好列对齐后，整表没占满气泡宽度，
# 单元格在列内换行（本该一行显示的列被压窄折行）。
# 判据（缺一即红）：
#   ① `MdTableLayout.fittedWidths(header:rows:availableWidth:)`：基准总宽 < 可用宽时把余量按列比例
#      填满 → 总宽 = 可用宽度；
#   ② `MdTableLayout.displayWidths(...)`：以**实量显示宽 + 列内间隔**为下限（`units×6.2` 低估拉丁，
#      如 `info@example.com` 估 99.2 / 实量 106.9）；
#   ③ 表格宿主 `.frame(maxWidth: .infinity)` + 按 `availableWidth` 算列宽 → 占满气泡；
#   ④ 单元格 `.fixedSize(horizontal: true)` → 列内不换行（放不下交给外层横向滚动，与 Android 同口径）；
#   ⑤ 旧形状不许回来：TableBlock 直接 `let widths = MdTableLayout.columnWidths(...)`（总宽停在自然宽）。
# HL_G16_SRC 可覆盖扫描根（自检喂合成夹具用）。
if HL_G16_SRC="${HL_G16_SRC:-Sources}" python3 - <<'PY'
import os, pathlib, re, sys
root = pathlib.Path(os.environ.get("HL_G16_SRC", "Sources"))
alltext = "\n".join(p.read_text() for p in sorted(root.rglob("*.swift")))
bad = []
if not re.search(r"func\s+fittedWidths\s*\(", alltext):
    bad.append("没有 MdTableLayout.fittedWidths(...)：总宽不分配余量 → 不占满气泡（M-437①）")
if not re.search(r"func\s+displayWidths\s*\(", alltext):
    bad.append("没有 MdTableLayout.displayWidths(...)：缺实量下限 → 拉丁单元格换行（M-437②）")
if not re.search(r"TextMeasure\.width\s*\(", alltext):
    bad.append("displayWidths 未用实量显示宽作下限（units×6.2 低估拉丁，M-437②）")
if not re.search(r"availableWidth\s*:", alltext):
    bad.append("列宽未按 availableWidth 计算：表格总宽 ≠ 可用宽度（M-437③）")
if not re.search(r"\.frame\(\s*maxWidth:\s*\.infinity", alltext):
    bad.append("表格没有 .frame(maxWidth: .infinity)：不占满气泡（M-437③）")
if not re.search(r"\.fixedSize\(\s*horizontal:\s*true", alltext):
    bad.append("单元格没有 .fixedSize(horizontal: true)：列宽略窄时折行（M-437④）")
if re.search(r"let\s+widths\s*=\s*MdTableLayout\.columnWidths\s*\(", alltext):
    bad.append("TableBlock 仍 `let widths = MdTableLayout.columnWidths(...)`：总宽停在自然宽、不占满（M-437 旧形状）")
if bad:
    print("\n".join(bad)); sys.exit(1)
print("  fittedWidths 填满可用宽 + displayWidths 实量下限 + 单元格 fixedSize 不换行")
PY
then ok "表格占满气泡宽度且单元格不换行（M-437）"; else bad "表格不占满气泡 / 单元格列内换行（M-437）"; fi

echo "== G17 决策面板三栏 mac↔Android 同宽并排读数（逐项差 ≤2，M-387 / A-419）"
# 唯一真源是两端各自的几何（Android `shared/Layout.kt` + `app/.../DecisionPanelMath.kt`，
# mac `LayoutPlan.swift`）。M-387 的验收口径是「与 Android 同契约、同宽并排读数（逐项差 ≤2）」——
# 人眼比每次都漏（A-419 就漏过一次：Android 默认收起、旧判据只覆盖最宽档）。判据
# `tools/check_layout_parity.py` 读两端**真源码**常量，在同一组窗口宽度下算 (list, chat, panel)
# 逐项比，逐档打印 android/mac/delta 读数；任一项差 >2 即红。`--selftest` 合成夹具（把 mac 面板
# 改 360）自证能红能绿。mac_gate 的 M3 `swift test` 里 `testThreePaneWidthsMatchAndroidAtTheSameWidth`
# 打印同一份并排读数；这一条把它钉进退化即红的静态门禁。
if python3 "$(cd "$(dirname "$0")/../.." && pwd)/tools/check_layout_parity.py"; then
  ok "三栏 mac↔Android 同宽并排读数一致（逐项差 ≤2）"
else
  bad "三栏 mac↔Android 同宽读数不一致（见上方 PARITY DIFF）"
fi

echo "== G18 决策面板背景 == 对话页背景（同一套主题 surface，M-386）"
# M-386 的不变量：面板背景 == 对话页背景 == 主题 surface（不是"看起来像"）。两条命名入口
# `ContentBackground.chat` / `.decisionPanel`（及其 raw 版）都必须委派到 `Ux.surface`。
# 单测 `PanelBackgroundTests` 在 m1 比色值；这里在源码层钉住「两条入口同源」并打印原始色值
# （light / dark 逐项差必须为 0）。把任一入口改成 `surfaceContainer` 之类 → 这条红。
# HL_G18_SRC 可覆盖扫描根（自检喂合成夹具用）。
if HL_G18_SRC="${HL_G18_SRC:-Sources}" python3 - <<'PY'
import os, pathlib, re, sys
root = pathlib.Path(os.environ.get("HL_G18_SRC", "Sources"))
text = "\n".join(p.read_text() for p in sorted(root.rglob("*.swift")))
bad = []

def delegates(fn, target):
    # fn 的函数体（第一层 {} 之间）里必须出现 target 委派。
    m = re.search(r"func\s+" + re.escape(fn) + r"\b[^\n]*\{([^}]*)\}", text, re.S)
    return bool(m and target in m.group(1))

for fn, target in [("chat", "Ux.surface("), ("decisionPanel", "Ux.surface("),
                   ("chatRaw", "Ux.surfaceRaw("), ("decisionPanelRaw", "Ux.surfaceRaw(")]:
    if not delegates(fn, target):
        bad.append(f"ContentBackground.{fn} 没有委派到 {target}...) —— 面板背景与对话页不再同源（M-386）")

def rawval(name):
    m = re.search(name + r"\s*:\s*UInt32\s*=\s*0x([0-9A-Fa-f]+)", text)
    return m.group(1).upper() if m else None

light, dark = rawval("surfaceLight"), rawval("surfaceDark")
if not light or not dark:
    bad.append("找不到 surfaceLight / surfaceDark 原始色值 —— 无法给并排读数")
if bad:
    print("\n".join(bad)); sys.exit(1)
print(f"  chat == panel == surface：light=0x{light} dark=0x{dark}（两条入口逐项差 0）")
PY
then ok "决策面板背景 == 对话页背景 == 主题 surface（色值差 0）"; else bad "决策面板背景与对话页不同源（M-386）"; fi

echo "== G19 日志门面（唯一出口 / 散落 print=0 / release 编译开关 / 诊断可导出，M-782）"
# 四判据本体在 tools/check_logging_facade.py（能红能绿：--selftest 合成夹具）。这里 `--no-build`
# 跳过 release 真编（mac_gate 已经编过 debug；release 真编由 `macos_logging_facade` 独立门禁在
# m1 上做），只做静态结构核，避免同一次 mac_gate 里再编一遍。
if python3 tools/check_logging_facade.py --no-build; then
  ok "日志门面四判据全过（唯一出口 / 散落 print=0 / release 编译开关 / 诊断可导出）"
else
  bad "日志门面判据未过（见上方 FAIL 明细，M-782）"
fi

echo "== G20 trace 级日志（entry/exit 带参 / 拼装结果最终形态 / release 剥 trace / 掩码可验，M-792）"
# 四判据本体在 tools/check_trace_logging.py（能红能绿：--selftest 合成夹具）。`--no-build` 跳过 release
# 真编（同 G19；release 真编由 `trace_logging_macos` 独立门禁在 m1 上做）。
if python3 tools/check_trace_logging.py --no-build; then
  ok "trace 级四判据全过（entry/exit 带参 / 拼装最终形态 / release 剥 trace / 掩码可验）"
else
  bad "trace 级判据未过（见上方 FAIL 明细，M-792）"
fi

echo "结果：$PASS 通过，$FAIL 失败"
[ "$FAIL" -eq 0 ]
