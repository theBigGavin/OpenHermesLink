# 桌面终端：本机 ssh，不做 broker

**这份文件支撑什么决策**：桌面端要不要自建 SSH broker。答案是不做，以及什么条件下才翻案。

## 决定

macOS 客户端的终端就是**本机 `/usr/bin/ssh`**：`Terminal.swift`（172 行）用 SwiftTerm 的
`LocalProcessTerminalView` 起进程，PTY 由 SwiftTerm 自己开，ANSI 由它渲染。网关不参与执行、
不代理字节流、不持有任何密钥。

主机列表 `SshHost` 只存连接参数（name / host / port / user），落在
`~/Library/Application Support/HermesLink/ssh-hosts.json`（0600）。**不存密码、不存私钥**。

## 为什么

1. **认证不该有第二套**。系统 ssh 已经在用 agent / keychain / known_hosts，App 再实现一遍
   SSH 就等于把同一份信任关系分裂成两份配置，两边不一致时没人分得清哪份生效。
2. **协议本身没有产品增量**。SSH 的复杂部分（KEX、密钥、agent 转发、端口转发）是 libssh 的
   成熟度问题，不是这个产品的差异点；自己实现只换来一堆要长期养的兼容性。
3. **broker 唯一可能的理由不在"能不能连"，而在"两端连同一个会话"**：手机上接管桌面正在跑的
   那个 shell。这需要 broker 持有会话所有权（tmux 式的 detach/attach），成本远高于"能连"。
4. owner 的一人公司场景里，桌面就是本机——直连不存在的中间环节，broker 只会增加故障面。

## broker 的触发条件（三条同时成立才做）

- 出现真实需求：**手机要接管桌面同一个会话**（不是"手机上也能连"，那是两个独立会话）；
- 已有客户端（Android / macOS）在这一点上一致可用，不留单端实现；
- 会话所有权有明确归属：谁 detach、谁 attach、断线后会话活多久，都要先写清再动手。

任何一条不成立就不做。这条记录的目的就是防止它以后被当成"能力欠账"重新排期。

## 已知限制（不用再试）

- **不支持 SSH 端口转发 UI**：要转发就在终端里敲 `ssh -L`，参数照旧。
- **会话不做持久化**：ssh 进程结束即结束，App 只保留回滚缓冲，重连是新进程。
- **不接管系统 Terminal 的会话**：两边互不可见，这是本机 ssh 的必然结果，不是缺陷。

## 相关代码

| 位置 | 作用 |
|---|---|
| `macos/Sources/HermesLink/Terminal.swift` | `SshHost` / `SshHostStore` / `TerminalPane` / 终端页面 |
| `app/app/src/main/java/cd/hermes/hermeslink/TerminalScreen.kt` | Android 侧终端（独立实现，同一取舍） |
