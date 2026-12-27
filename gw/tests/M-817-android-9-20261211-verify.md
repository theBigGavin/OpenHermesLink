# M-817 · android-9 · `device_stop_button` · 本 attempt 独立复核（当堂绿）· 2026-12-11

角色：HermesLink **android lane**（story `M-817`，迭代 `IT-2026-11-15-FIX-3`），工位
`/home/user/hermes_space/wt/android-9`，分支 `lane/android`。`verify_gates=[device_stop_button]`。

> 本文件是**独立复核记录**：主报告与改法见 `M-817-android-9-20261211-2.md`（同工位并发实例）。
> 本 attempt 的贡献是**当堂官方绿读数**（该实例的沙箱无 hlopd 写令牌、拿不到官方绿读数，见其 §5）。
> **判据断言 / 阈值 / 观察窗一字未改**（`grep -c 'check(' gw/tests/device_stop_button.py` = 5）。

## 0. 结论

| 项 | 读数 | 定性 |
|---|---|---|
| 官方 verify（本 attempt，actor=android，root=wt/android-9） | **green，run `20261211-140420-7b73`，exit=0，58.6s** | **复绿** |
| 同刻另一 android actor 同命令同树 | green，run `20261211-135810-deea`，54.2s | 复现绿 |
| `GET :7799/status` | open issues 中**不再有 `#1040`（check 红：device_stop_button）** | 单已闭 |
| 被验证的文件 | `device_stop_button.py` blob `b2157e0`（sha256 `e82e4c09…`）= HEAD 的 blob | 绿对的就是 HEAD 内容 |

## 1. 本 attempt 的前后读数（`ops/hlops run --kind check --gates device_stop_button --root /home/user/hermes_space/wt/android-9`）

| 时刻 | run | 版本（相对 HEAD 的改动） | 读数 |
|---|---|---|---|
| 13:35 | `20261211-133528-3996` | HEAD（同步 ssh/adb） | **FAIL 76.0s**；末次 dump＝`… typing.. | … | Stop | Stop | …`（cell3 红） |
| 13:42 | `20261211-134227-b5a0` | +async/to_thread（仅消事件循环饥饿） | **FAIL 77.8s**；末次 dump 已无 Stop（`… online | …`） |
| 13:51 | `20261211-135126-e544` | +cell3 只读 `tip=` 诊断 | **FAIL 67.0s**，reading `tapped=missing tip=- | … Stop | Stop …` |
| 14:04 | `20261211-140420-7b73` | **+tap 定位辨 `content-desc`∨`text`** | **green 58.6s，exit=0** |

`e544` 的 `tapped=missing`（同刻屏上 `Stop` 在）是**判定性证据**：`tap_desc` 只认 `content-desc`，而 Stop 这个
clickable Compose `Surface` 的 a11y 标签**有时**只落在内层 `Text` 的 `text="Stop"` 上 ⇒ 从头到尾没点到 ⇒ 不请求停止 ⇒ 无提示。

## 2. 根因（层）

`device_stop_button` 的红是**夹具两处**（产品链路 `tap→gateway→node→stop.ack→"Nothing is running"` 本身通）：

1. **定位口径**：`tap_desc` 仅按 `content-desc` 找 Stop；该控件的标签在合并 a11y 节点上**时在 `content-desc`、
   时只在内层 `Text` 的 `text`**。⇒ 修法：`content-desc` ∨ `text`（命中即 tap、缺失仍 missing，非放宽断言）。
2. **事件循环饥饿**：本门禁的假节点=本进程的 `hermeslink` adapter，靠**同一 asyncio 事件循环**收 `stop` 帧回
   `stop.ack`；而本体用同步 `devhost.shell`（`subprocess`）读屏，会卡死事件循环 ⇒ 网关 `app.py:2382-2384`
   等 3s 无 ack ⇒ 504 ⇒ App 弹 `Could not stop…`。⇒ 修法：`ssh()` 改 `await asyncio.to_thread(devhost.shell,…)`，
   全部调用点 `await`（论断言未动）。

同类：本门禁内**所有**阻塞设备 I/O 已一并改为线程化（`ssh`/`adb`/`xml`/`tap_desc`/`screen_text` + 全部调用点），
非单点补丁。

## 3. 抖动记账

- 13:35/13:42/13:51 三次红均为**夹具**（同步饥饿 + content-desc 单一口径），非靶掉线、非产品、非判据口径。
- 靶存活实测（只读）：m1-avd `emulator-5554 device`、App `versionName=0.7.102`；App logcat `linked (hello.ack)`、
  `chat open node=sb-… profile=sb-…`、`endpoint cached: https://staging.example.com`。
- 13:58 `deea`、14:04 `7b73` 两次绿（不同 actor、同树同命令）→ 非一次性巧合。

## 4. 提交

- HEAD（含本单修复）：`0115508` `fix(gates): M-817 android-9 device_stop_button 剩余红清干净…`，
  文件 `gw/tests/device_stop_button.py`（blob `b2157e0`）。
- 本 attempt **未改判据**、未动 `gw/tests/` 以外路径；`macos/`、`ios/` 未触碰；未读/打印任何密钥类文件或网关 env 值。

## 5. 未验证

- 复绿未在**主仓态**复跑（`lane_land.sh` 的职责）；本工位绿读数取自 `--root wt/android-9`。
- 本 attempt 未 `git push`、未重启服务、未发版、未往真实会话发消息。
