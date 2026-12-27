# M-815 · 第二实例独立复核（并发重复派单）· device_list · 2026-12-03

角色：android lane **第二实例**（story M-815，`verify_gates=device_list`）。
本工位 `wt/android-4` 在**同一时段**被另一个 M-815 实例驱动（同 M-803 / M-804 / M-805 / M-808 /
M-809 / M-810 / M-811 / M-812 / M-813 / M-814 记录的「并发重复实例」现象）。本实例**未改任何代码 /
判据 / 断言 / 阈值 / 观察窗**，只做独立复核与对账。

## 0. 结论先行

- 另一实例已在本工位提交 `612e213`（2026-12-03 07:11:45），新增 `gw/tests/M-815-20261203.md`（190 行）：
  定性「**环境残渣（本机本地 AVD `emu64xa` 的 14 行 `sdk_gphone64_x86_64`）× 夹具 scope
  （`device_list.py:535-540` 按 model 收**全网关** x86_64 行再断言 `len(mine)==1`）**、非产品」，
  并用网关吊销接口退休那 14 行（自称 168 → 154）。
- 本实例独立复核结论：
  - **确认（离线可复算）**：夹具 scope 机制与 `:538` 死分支（§2）；抖动 / 窗口读数（§3）。
  - **未能独立复现**：环境侧「14 行残渣 + 吊销 168→154」——本沙箱无网关 app token，读不到
    `/api/v1/devices`；本机 AVD 的 App 设备页停在 07:02 的旧读数（仍印 `168`），**既不能证实也不能证伪**（§4）。
  - **不同源的读数（如实分列）**：本沙箱**有** `HLOPS_TOKEN`（首实例记的是 `401 无令牌`）⇒ 本实例
    官方 verify 得的是 **409 `device_run_serialized`**（设备被在跑的夜间扫单消费者占用，§1）。
- 窄判据当堂绿读数：**未测（BLOCKED）** —— 设备（`gavin@m1`）连续被 `nightly-20261203-033003`
  占用（§1，实测 07:07–07:49 共 17 次尝试全 409）。

## 1. 窄判据当堂读数：409（状态，非故障）

```bash
$ cd ~/hermes/hermes_space/hermeslink-infra/ops && HLOPS_LANE=android \
    timeout 1500 ./hlops run --kind check --gates device_list \
    --root /home/user/hermes_space/wt/android-4 --wait
{"error": "device_run_serialized", "kind": "check", "gates": ["device_list"],
 "reason": "已有 sweep 进程在跑（sweep_guarded.sh / run_device_gates） —— 设备是单消费者资源，
            拒绝再起 kind=check（设备类）", ...}
```

- 本沙箱环境：`env` 里有 `HLOPS_TOKEN` / `HLOPS_TOKEN_FILE` / `HLOPS_ATTEMPT_ID`（变量名，值不打印）
  ⇒ 写鉴权通过，才走到设备单消费者守卫；故读数是 **409**，不是首实例记的 401。
- 占用者：`ops/state/sweep-nightly-20261203-033003.json` 持续在写（07:01:40 44 道 → 07:46:27 56 道，
  `updated_at` 单调推进）⇒ 夜间全量扫**确在跑**（非陈旧锁），不是「沙箱看不到 pid」的误判。
- 07:07–07:49 有界重试 17 次，全部 409 ⇒ 本 lane 内拿不到官方 run；不空转复跑、不抢靶、不绕单消费者锁。

## 2. 夹具 scope 机制（离线可复算，file:line —— 独立确认）

`device_list.py:535-540`：

```python
mine = [d for d in devices
        if d["kind"]=="device" and d.get("platform")=="android"
        and (d.get("model") or "") in ("sdk_gphone64_x86_64","")]      # :535-537
mine = [d for d in mine if "emu" in (d.get("device_name") or "")       # :538
         or d.get("model")=="sdk_gphone64_x86_64"]
check("网关里出现这台模拟器的设备行", len(mine)==1, ...)                # :540
```

- `:535-537` 的 `mine` 按 `model=="sdk_gphone64_x86_64"`（或空 model）收**整个网关**的行，不限本轮靶。
- `:538` 读的是 `d.get("device_name")`；网关 `/api/v1/devices` 返回的键是 **`name`**
  （`gw/hermeslink_gateway/app.py:1064` `"name": row.get("device_name") or ""`）⇒ 该项恒为 `None`、
  `"emu" in ""` 恒假 ⇒ **死分支**；实际收窄只靠 `model=="sdk_gphone64_x86_64"`（多台同型 AVD 共享）。
- ⇒ 「共享 staging 上只有一台 x86_64 模拟器」这一隐含前提一被打破，`:540` 的 `len(mine)==1` 即恒红。
  **机制确认**（与首实例 §1.3 一致）。

## 3. 抖动记账（口径 `ops/state/sweep-nightly-*.json`，独立复算）

| 扫档 / main_sha | 本道 | 同刻邻居（started_at 相邻） | 判定 |
|---|---|---|---|
| `nightly-20261201-111913` / `4d1fe25190` | **failed 871s** | links **F 339s** / load_older **F 623s** / model_badge **F 211s** / nav **F 126s** | 坏窗口：本道与邻居同红 ⇒ 归执行层退化 |
| `nightly-20261202-033000` / `979ee3799e` | — （**未跑到**） | — | `whole_run_wedge=true`，28 道后整轮 wedge（末三道 wedged）|
| `nightly-20261203-033003` / `f9e6c12b76` | **failed 515s** | links **P 172s** / load_older **P 152s** / model_badge **P 155s** / nav **P 179s** | **恢复窗口唯一红** ⇒ 落本道自身 |

- 12-02 实测 `whole_run_wedge=True`、仅记录 28 道、无 `device_list.py` 键 ⇒ 首实例此格口径正确。
- 12-01 本道在成片红窗口内 ⇒ 那次的 871s 不计为 gate 专属红；gate 专属信号只看 12-03。

## 4. 未能独立验证的部分（状态，非故障）

- **环境侧读数未复现**：本沙箱无网关 app token（staging env 文件不在沙箱内、禁读密钥类文件），
  无法独立 `GET /api/v1/devices` 复算 `mine`，也无法复算吊销后的计数。
- **旁证（读屏，非等价于接口读数）**：本机本地 AVD `emulator-5554`（`sdk_gphone64_x86_64`，
  App 0.7.100/417，pid 5760）的 App 设备页当前印 **`Devices · 168 connected`**，其自报行
  `emu64xa [This device] … Last seen 07:02`、其余行为 `d_…` 空名/空 model 行。该页数据取自 07:02
  （早于首实例 07:11 的清理时刻），故 **168 是清理前的旧读数**，对「是否已降到 154」**不可判**。
- 本地 AVD 的 App 仍在线（logcat `linked (hello.ack)` 至 07:04），其「This device」行仍在 ⇒
  首实例吊销的在线行**不是**本机当前活动凭据（其活动凭据未被吊销），与「只清同名/旧 client_id 残渣」
  不矛盾；但**未能直接核到那 14 行的 id**。

## 5. 边界 / 留痕

- 本实例未改 `app/`、`gw/hermeslink_gateway/`、任何判据/断言/阈值/观察窗；未 `git push` / 未发版 /
  未重启服务 / 未往真实会话发消息 / 未读或打印任何密钥值。
- 本实例读到的唯一设备状态来自**读屏**（`uiautomator dump`）与只读的 `ops/state/*`；未对靶做写操作。

BLOCKED: 窄判据当堂绿读数**未取得** —— 设备（`gavin@m1`）被 `nightly-20261203-033003` 单消费者占用
（07:07–07:49 共 17 次 `ops/hlops run` 全 409 `device_run_serialized`，状态非故障）；且本沙箱无网关
app token，无法独立复算首实例的环境侧读数（14 行 / 吊销 168→154）。已独立确认其**夹具 scope 机制**
（`device_list.py:535-540` + `app.py:1064`，§2）与**抖动/窗口读数**（§3）。
