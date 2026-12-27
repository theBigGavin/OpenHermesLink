# 文档索引

**先看这张表再打开任何文件。** 每条给出：它回答什么问题、状态（现行 / 计划 / 历史）、体量。
不知道看哪份，就问自己"我要的是什么"——

| 我要… | 看这份 | 状态 |
|---|---|---|
| 现在有什么、还差什么 | [`STATUS.md`](STATUS.md) | 现行 |
| 两端还差什么、下一版做什么（含性能口径） | [`GAP-macos-vs-android.md`](GAP-macos-vs-android.md) | 现行 |
| 接手这一摊（状态/命令/话术） | [`HANDOFF-20261030.md`](HANDOFF-20261030.md) | 现行 |
| 一个迭代怎么切、什么算完成 | [`ITERATION-PLAN.md`](ITERATION-PLAN.md) | 现行 |
| 版本号规则、发布流程 | [`IDENTITY-AND-RELEASE.md`](IDENTITY-AND-RELEASE.md) | 现行 |
| 什么进仓库、脱敏约定 | [`REPO-HYGIENE.md`](REPO-HYGIENE.md) | 现行 |
| 同一句界面文案两端怎么写（跨端词表） | [`../i18n/glossary.tsv`](../i18n/glossary.tsv) | 现行 |
| 加一个帧/字段要改哪里、三端怎么对齐、覆盖了哪些帧 | [`PROTOCOL.md`](PROTOCOL.md) | 现行 |
| 桌面终端为什么用本机 ssh、什么条件下才做 broker | [`DESKTOP-TERMINAL.md`](DESKTOP-TERMINAL.md) | 现行 |
| 79 道设备门禁怎么跑、跑前看哪三处 | [`DEVICE-GATES.md`](DEVICE-GATES.md) | 现行 |
| 我要写/发布一个小程序（作者向：示例/注册/SDK/排障） | [`MINIAPP-DEV-GUIDE.md`](MINIAPP-DEV-GUIDE.md) | 现行 |
| 小程序运行时原理、Bridge 契约、安全模型 | [`MINIAPP-RUNTIME.md`](MINIAPP-RUNTIME.md) | 现行 |
| 接一台新节点进网 | [`NODE-ONBOARDING.md`](NODE-ONBOARDING.md) | 现行 |
| 消息在哪一处统一格式化、两端渲染覆盖哪些类型（#362 清单） | [`MESSAGE-FORMATTING.md`](MESSAGE-FORMATTING.md) | 现行 |
| 部署（nginx、应用域名、路径代理） | [`../deploy/`](../deploy/) | 现行 |
| macOS 客户端怎么构建、怎么验 | [`../macos/README.md`](../macos/README.md) | 现行 |
| 当初为什么选这套架构 | [`history/PLAN-v0.5-design.md`](history/PLAN-v0.5-design.md) | 历史 |
| v0.2 期的排期与当时的对话状态 | [`history/AGENTS-2026-10.md`](history/AGENTS-2026-10.md) | 历史 |
| Timeline 分页那次的具体方案 | [`plans/2026-10-24-timeline-paging3.md`](plans/2026-10-24-timeline-paging3.md) | 历史 |
| 0.6.2 这一批做哪 5 件、判据是什么 | [`plans/2026-10-30-batch-062.md`](plans/2026-10-30-batch-062.md) | 现行 |
| 当前迭代的机器可读计划（dashboard 读它） | [`iteration.json`](iteration.json) | 现行 |
| 可度量的体验欠账（probe + 当前值 + 目标） | [`ux-backlog.json`](ux-backlog.json) | 现行 |
| v0.4 期的视觉/交互计划 | [`history/plan-v0.4.md`](history/plan-v0.4.md) | 历史 |

## 三层结构

```
docs/
├── INDEX.md            ← 你在读的这张表
├── STATUS.md           ← 现状：已实现 / 未实现 / 已放弃
├── ITERATION-PLAN.md   ← 接下来怎么做
├── PROTOCOL.md         ← 线上契约（protocol.json → 三端代码）
├── MINIAPP-RUNTIME.md  ← 小程序契约（五端共用）
├── MINIAPP-DEV-GUIDE.md ← 小程序作者向指南（示例/注册/SDK/自测/坑）
├── IDENTITY-AND-RELEASE.md
├── NODE-ONBOARDING.md
├── REPO-HYGIENE.md
├── plans/              ← 单次迭代的具体方案（完成后归档）
└── history/            ← 已落地或已推翻的历史记录，只在溯源时看
```

规则：

1. **`STATUS.md` 是唯一回答"有没有"的地方**。功能落地改它，不另开新文档。
2. **`history/` 里的东西不更新**。写错了也不用改，标注日期即可 —— 它的价值是"当时怎么想的"。
3. **一份文档只回答一类问题**。要写新内容先想清楚它属于哪一类，别在 `STATUS.md` 里写操作步骤。
4. 文档超过约 40KB 就该拆（`AGENTS.md` 曾经 81KB，历史段落已移到 `history/`）。
