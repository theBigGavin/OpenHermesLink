# M-855 · ios lane · 同名并发复核（第二实例）· 2026-12-04

角色：ios lane（story M-855，gate `ios_builds_and_links`）。
**本实例未落任何源码改动**（唯一新增是本复核文件；源码由并行的同 story 实例落库 `4e23253`）。

## 0. 结论先行

- 本工位本时段有**两条** M-855 会话在跑（同 story、同工位 `/home/user/hermes_space/wt/ios`、
  同账本），其一会话进行中持续写入 `ios/` 与 `gw/tests/`（见 §1）。
- 并行实例已于 **16:34:41 落库 `4e23253`**（+ `Lane: ios`），把「构建产物 + 建链 + 收发一条消息」
  全做完；**判据 `ios_builds_and_links` 独立复跑 = 绿**（§2）。
- 本实例按 M-857/M-849/M-526 第二实例口径**不再叠加源码**（同 story 的源码已落库），
  只做独立复核 + 记录机制缺口；本文件为唯一新增。

## 1. 机制缺口：同一 M-855 并发进同一工位（M-510 / M-526 / M-543 / M-849 / M-857 同族）

当场读数（本会话 16:19 起跑，同工位文件在会话进行中**冒出/被改**）：

```
$ git status --short        # 16:29（会话进行中）
 M ios/HermesLink/LinkSelftest.swift
 M ios/README.md
 M ios/tools/build_sim_app.sh
 M ios/tools/run_link_selftest.sh
?? gw/tests/ios_builds_and_links.py
?? ios/tests/ios_builds_and_links.py

$ ls -la --time-style=+%H:%M  # 并行写者的 mtime 与会话重叠
ios/HermesLink/LinkSelftest.swift        16:29
gw/tests/ios_builds_and_links.py         16:30
```

- 另有会话**先**写入 `gw/tests/ios_builds_and_links.py`（11836 B，含 `recv_seq/ios_echo`），
  覆盖本实例早先写的 60 行转发薄壳；同一时刻 `ios/HermesLink/LinkSelftest.swift` 也被改成
  另一套实现（`readback_seq`→`recv_seq`）。**两个写者互相覆盖同一批文件。**
- 并行实例随后一次性落库（`git log`）：
  ```
  4e23253  2026-12-04 16:34:41  M-855: iOS 端到端最小闭环… + 判据 ios_builds_and_links   Lane: ios
  ```
- 账本里本 story 的租约（本会话读）：
  ```
  $ ./ops/hlops check --paths ios
  {"covered": true, "lane": "ios", "lease": "10ee0022fd7e", "paths": ["ios"],
   "expires_at": "2026-12-04T18:19:31+08:00"}
  ```
  ⇒ 同 story 一条租约、两个写者；「同 story 互斥」在派单层失效。危害与 M-526/M-849/M-857 相同：
  后到者可能覆盖先到者，而账上只有一条 `ios/M-855` 租约。**归属=派单层，非本 lane 可改。**

## 2. 独立复核（只读复跑并行实例已落库的版本）

本实例**没有**改任何源码；工位已 `git checkout` 回 `4e23253`（`git status` 干净）。

判据本体自证（hermetic，不碰机台，能红能绿）：

```
$ python3 gw/tests/ios_builds_and_links.py --selftest
  SELFTEST PASS  对齐夹具（应绿）（绿：全过）
  SELFTEST PASS  构建产物缺读数（红：['artifact_present']）
  SELFTEST PASS  版本号不一致（红：['version_parity']）
  SELFTEST PASS  模拟器未启动（红：['simulator']）
  SELFTEST PASS  未建链（红：['link']）
  SELFTEST PASS  发送失败（红：['echo_roundtrip']）
  SELFTEST PASS  没收到回显（红：['echo_roundtrip']）
selfcheck: 7/7 passed
fails=0
```

唯一验收口径（真账本 + 真机台 m1，工位 root）：

```
$ ops/hlops run --kind check --gates ios_builds_and_links \
      --root /home/user/hermes_space/wt/ios --wait
run 20261204-163545-831c 已提交（判定由 hlopd 写）
verdict=green exit=0 log=/home/user/hermes_space/hlopstate/runs/20261204-163545-831c.log
  ios_builds_and_links   ok   sent_seq=126950 recv_seq=126950 ios_echo=PASS（发送 seq=126950 → 收到回显 seq=126950）  36.3s
```

同口径的第二条独立读数（并行实例落库后重跑，非复用第一条）：

```
run 20261204-163127-e6c4  verdict=green  sent_seq=126937 recv_seq=126937 ios_echo=PASS  24.0s
run 20261204-163545-831c  verdict=green  sent_seq=126950 recv_seq=126950 ios_echo=PASS  36.3s
```

复核口径：`gw/tests/ios_builds_and_links.py` 的读数是
`app_bin_bytes` + `app_plist_version/build`（== VERSION/BUILD）+ `sim_device` + `ios_link` +
`sent_seq>0`/`recv_seq==sent_seq`/`ios_echo=PASS`（收藏夹坐标 `(_favorites, ios-selftest)` 收发+自清），
与 story 要求「构建产物存在 + 建链 + 收发一条消息（读数可核）」一致，且可红可绿。

## 3. 与本单相关的两类机制缺口（交回协调者，非本 lane 可改）

1. **判据本体路径 vs story 边界**：治理壳 `ops/checks/ios_builds_and_links.sh:7` 把本体定在
   `$WT/gw/tests/ios_builds_and_links.py`，而 M-855 story 的 `paths` 只有 `ios/`
   （`ops/docs/plans/IT-2026-11-15-FIX-3.json` 的 M-855 条目）。并行实例只能把本体放进
   `gw/tests/`（`R6` 对 `gw/` 前缀 fail-closed，且不在租约前缀内）—— 与 M-782
   「补本体到治理仓 `gw/tests/`」同款。建议把 `gw/tests/` 补进 M-855 的 `paths`，
   或把 `ios_*` 壳的本体改指 `ios/tests/`（M-620 亦同此病）。
2. **文档过时**：`ops/docs/env-facts.md` §7（2026-12-01）写「mini 机队缺完整 Xcode」，
   与 2026-12-04 实测不符：`mini1`/`mini3` 已是 `xcode-select=/Applications/Xcode.app/Contents/Developer`、
   `xcodebuild=Xcode 27.2`、`simctl 12`；`mini2`/`mini4` 仍只有 `/Library/Developer/CommandLineTools`。
   （`env-facts.md` 在治理仓、只读，本 lane 无法改；并列读数备协调者更正。）并行实例已在
   `ios/README.md` 记了这个差异。

## 4. 未测 / 边界

- 未跑全量设备扫、未发版、未改组网（红线）。
- 未在 `mini1` 上真跑：它有完整 Xcode 但**无 mac 配对凭据**（`credentials.json` 不存在），
  落点是 `BLOCKED credentials_missing`（状态，非故障）。真跑落在 `m1`（唯一同时有
  Xcode + 凭据的机台）。
- 未验证并行实例对「发版链纳入 iOS」的处置（story ④ 需 owner 拍板）。

## 5. BLOCKED

```
BLOCKED: 本实例未产出源码改动 —— 同一 story M-855 的并行实例已在 2026-12-04 16:34:41
落库 4e23253（ios/ 源码 + gw/tests 判据本体），且判据独立复跑两读均绿
（run 20261204-163127-e6c4 / 20261204-163545-831c，verdict=green，sent_seq==recv_seq、ios_echo=PASS）。
本实例按 M-857/M-849/M-526 第二实例口径回退工位到 4e23253、不重复提交以免叠加，
只新增本复核文件。同 story 在本工位有两路并发写者、共用一条租约 10ee0022fd7e（ios/M-855）
⇒ 派单层「同 story 互斥」失效（同 M-510/M-526/M-543/M-849/M-857），归属派单层，非本 lane 可改。
```
