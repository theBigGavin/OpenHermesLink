# 维护者入门 / Maintainer Onboarding

一句话：这是个「Android + macOS 客户端 ⇄ Python 网关 ⇄ Hermes 平台插件」的聊天/交接系统，
协议只有一份。先读本页，再读 `docs/PROTOCOL.md` 和 `CONTRIBUTING.md`。
One-liner: Android + macOS clients ⇄ a Python gateway ⇄ a Hermes platform plugin, with one
protocol spec. Read this page first, then `docs/PROTOCOL.md` and `CONTRIBUTING.md`.

## 代码地图 / Code map

| 路径 | 是什么 / what |
|---|---|
| `app/` | Android 客户端，Kotlin + Compose / Android client, Kotlin + Compose |
| `macos/` | macOS 客户端，SwiftUI / macOS client, SwiftUI |
| `gw/` | Python `aiohttp` 网关（核心逻辑在 `gw/hermeslink_gateway/`）/ Python aiohttp gateway |
| `plugin/hermeslink/` | Hermes 平台适配器 / Hermes platform adapter |
| `protocol/` | `protocol.json` 单一真源，生成各端类型 / single source of truth, generates per-side types |
| `miniapps/` | 小程序运行时与内置小程序 / mini-app runtime and bundled mini-apps |

## 最小验证 / Minimal checks

改完跑这两条（都在仓库里真实存在，绿了再提 PR）：
Run these two (both real, green before you open a PR):

```bash
python3 tools/check_protocol_parity.py
python3 gw/tests/handoff_signal_test.py
```

## Good-first-issue 候选 / candidates

1. **中英词表补缺口** — `i18n/glossary.tsv` 是唯一真源，`tools/check_i18n_glossary.py:3`
   比对两端文案；门禁目前会列「两端都有但未入词表」的缺口（如「切换模型」「加载更多」），
   把它们规范成词表行即可。Glossary gap-filling: add missing rows to `i18n/glossary.tsv`.
2. **小程序 manifest 变更推送** — 适配器 `plugin/hermeslink/adapter.py:2922`
   的 `refresh_miniapps()` 与测试 `plugin/hermeslink/tests/miniapp_propagation_test.py:187`
   的红线故事对齐：补上「内容变了才推送」的断言路径。Mini-app manifest change-push.
3. **交接信号判据扩展** — `gw/hermeslink_gateway/handoff_signal.py:36` 的 `_SOFT_MARKERS`
   只认两条文案；`classify()`（同文件 `:47`）是纯函数，加一条真实线上文案 +
   在 `gw/tests/handoff_signal_test.py` 里钉住即可。Handoff-signal classifier: add a real
   observed message + a test case.

## PR 合并 / Who reviews

PR 由 maintainer 认领：网关与协议（`gw/` + `protocol/`）看网关维护者，
Android（`app/`）看 Android 维护者，macOS（`macos/`）看 mac 维护者，
插件与小程序（`plugin/` + `miniapps/`）看平台维护者。
Gateway/protocol → gateway maintainer; `app/` → Android maintainer; `macos/` → mac maintainer;
`plugin/` + `miniapps/` → platform maintainer.
