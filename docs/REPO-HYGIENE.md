# 仓库卫生（什么进仓库、什么不进、以及为什么）

一个自托管项目的仓库里最容易混进两类东西：**构建产物**（几十 MB 的 APK/dmg，每次发版变一次）和
**运行期状态**（媒体文件、日志、门禁读数）。它们让 diff 变噪音、让 clone 变慢，也让"什么才是源码"
变得含糊。这份文件是边界。

## 进仓库的

| 内容 | 说明 |
|---|---|
| `gw/` `plugin/` `shared/` | 网关、Hermes 平台插件、两端共用的协议层 |
| `app/` `macos/` | Android 与 macOS 客户端源码 + 构建脚本 + 测试 |
| `miniapps/` `deploy/` `design/` | 小程序源、部署配置样例、设计稿 |
| `docs/` `AGENTS.md` `README.md` | 契约、操作手册、现状与历史决策（历史在 `docs/history/`） |
| `VERSION` `BUILD` `VERSION-LOG.tsv` | 版本唯一真源与发布历史 |
| `tools/` `*/tools/` | 发布、门禁、发布对账脚本 |

## 不进仓库的（`.gitignore`）

| 路径 | 为什么 |
|---|---|
| `media/` | 网关的媒体存储（附件、安装包）。运行时数据，且含用户发过的图片 |
| `logs/` `backups/` | 日志与数据库转储 |
| `dist-archive/` | 历史 APK 归档（体积大、与源码无关） |
| `macos/.build/` `macos/build/` `app/build/` | 构建产物 |
| `*.dmg` `*.apk` `*.apk.sha256` | 发布产物；它们通过网关的媒体链下发，不进 git |
| `gw/tests/gate_results.jsonl` | 门禁**运行期追加**的读数；追踪它会让每跑一次测试多一个提交 |
| `.env` `.env.*` `*.token` `*.pem` `*.key` | 凭据。真正的秘密放在 `~/.hermes/hermeslink-gw.env`（0600），仓库里只有读取它的代码 |
| `local.properties` `.gradle/` | 本机 SDK 路径与 Gradle 缓存 |

## 已移出仓库的

| 目录 | 时间 | 去哪了 |
|---|---|---|
| `desktop/`（Compose Desktop 客户端，29 个文件） | 2026-10-30 | 仓库外 `archive/hermeslink-legacy-*/`；Mac 端已由 `macos/`（SwiftUI）取代 |
| `docs/DESKTOP-MACOS-BUILD.md` | 同上 | 同上 |

## 脱敏约定

- 文档与脚本里**不写个人 SSH 账号**：统一用 `<user>@<tailscale-ip>` 占位；需要驱动的脚本读
  `ADB_HOST` 环境变量。
- IP 与域名保留：它们是这套自托管拓扑的运行时事实，脱离账号不构成凭据。
- 凭据一律不进仓库，也不进任何对外文本；`app/tools/check_no_token_leak.py` 与
  `tools/audit_surfaces.py` 的 `secret-in-log` 判据会继续盯。

## 每次发版前会跑的五个门（`app/tools/release.sh`）

1. `check_i18n.py` — 中英文案齐全
2. `check_provider_paths.py` — FileProvider 声明与写入目录一致（漏了 = 点安装就崩）
3. `check_spacing_tokens.py` — 间距字面量不许增长（基线可下调）
4. `audit_surfaces.py` — 未鉴权路由、静默吞异常、媒体签名等 S1/S2 判据
5. 版本一致性 — APK 的 versionCode 必须等于 `BUILD`（`publish.sh` 也会再挡一次）
