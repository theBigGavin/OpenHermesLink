# 身份、键与发布约定（跨会话必须遵守）

**这份文件支撑什么决策**：任何一个新会话动 HermesLink 的聊天、已读、交接、发布工具之前，先确认身份键和发布口径。
这些是项目约定，不写进 agent 的长期记忆——接手先读本文。

## 1. 聊天身份 = (node, profile)

`profile` 名在 fleet 里**不唯一**：每台节点都有 `default`。所以凡是"某个聊天"的状态，键必须是
`(node, profile)` 或字符串 `"node/profile"`，服务端表（`read_state` / `handoff_state` / `messages`）也一样。

已经踩过的四种写法（都是同一个错的不同外衣）：

| 错法 | 症状 |
|---|---|
| 写 `map[profile]`、读 `map["$node/$profile"]` | 功能不出现（正在输入、交接进度、撤回） |
| 取 `histories[profile]`（表已是 pair 键） | 取到 null 后静默 `return`，界面不更新 |
| 广播 `profile` 但不带 `node` | 网关拒绝投递（crosstalk 兜底已改成丢弃 + WARN） |
| 集合/游标按 profile 聚合 | 两台同名节点互相清角标、互相串消息 |

工具：`python3 app/tools/audit_state_keys.py . --strict` 列出所有以 chat 为键的内存表并标出混用；
它不认识的新表要补进脚本的判据里，而不是靠 review 记忆。

## 2. 发布口径

- `tools/release.sh <version>`：versionCode 取**现存最大 + 1**，绝不铸造不高于现存产物的号；
  构建前跑自动消息门禁、i18n、插值转义门禁。
- `tools/publish.sh <apk>`：按**版本号**取最高（不是 mtime），上传后回验并写 `~/.hermes/hermeslink-latest-app.json`。
- **APK 链接走直连** `https://203.0.113.10:50191`（墙内 CF 太慢），可用 `HERMESLINK_APK_BASE_URL` 覆盖。
- 发版属对外动作：构建可以自助，**发布前要 owner 一句话**。

## 3. 清理与批量工具

`purge` 类工具的保留名单必须是**显式 (node, profile) 对**。写成"只保留某个 node"，会把刚接入的其他节点连同消息一起删掉。

## 4. 设备列表里不要出现"共享令牌"行

`kind='legacy'` 是共享 app token 的足迹：任何用该 token 的请求（旧客户端、看板轮询、一条 curl）都会铸它，
且按设计不能吊销（吊销＝掐断所有 0.2.x 客户端）。所以它**不进设备列表**，只留在表里供运维查询；
只读采集器带 `X-HermesLink-Collector` 头，网关据此不铸行。

HANDOFF_READY docs/NODE-ONBOARDING.md（身份约定一节）


## 版本号规则（两端统一）

唯一来源：仓库根 `VERSION`（产品版本）与 `BUILD`（构建号），由 `tools/version.sh` 读写。

- **构建号 BUILD**：每出一包 +1，两端共用。回答"这是第几次打包"。
- **产品版本 VERSION**：`major.minor.patch`，回答"这是第几批"。
  - 同批次内再出包（修 bug、补一屏）→ 只 `bump`，VERSION 不变；
  - 开新批次 · 修补/加固/**补齐已有功能** → `bump patch`（0.6.1 → 0.6.2）；
  - 开新批次 · **线上协议变化或产品形态变化**（新的端点/帧语义、跨端架构换掉）→ `bump minor`；
  - 协议不兼容 → `bump major`；
  - `1.0.0` 留给里程碑：**两端功能对齐 + 协议稳定 + 设备身份全面替换共享 token**。

  为什么 0.x 阶段功能也走 patch：0.6 → 0.7 这种"每补一批功能就跳一位"会让版本号跑在真实进展前面
  （owner 2026-10-30 指出"跳得太快"）。0.x 的第三位就是批次号；真正需要一眼分辨的是
  「协议/形态有没有变」，那才用第二位。
- 门禁 `tools/check_version_parity.py`：两端清单必须与 VERSION/BUILD 一致；`VERSION-LOG.tsv`
  里构建号必须严格递增、版本不得回退。

## 每次发布打 tag（2026-11-01 起）

`release.sh` 在产出 APK 后会打一个 annotated tag：`v<version>+<build>`（例如 `v0.7.26+329`），
已存在则跳过。理由：`VERSION`/`BUILD` 会被下一次 bump 覆盖，出问题时回答不了
"这台 client / 这个包是哪次提交产生的"；tag 是唯一钉住"某次发布对应哪次提交"的东西。

- 首个别基线 tag：`v0.7.26+329`（标记 0.7.26 的发布状态）。
- tag 只在本地有效，`git push --tags` 前需要先 push main（仓库长期 120+ commit 未推）。
