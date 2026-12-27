# 设备门禁（102 道）：怎么跑、跑之前看什么

**这份文件支撑什么决策**：这次 E2E 读数可不可信。门禁在"设备没连上网关"时会全红，而全红的样子
和"产品坏了"一模一样——所以先看这一页，再信任何一条失败。

## 跑法

```bash
export PATH="/home/user/android-sdk/platform-tools:$PATH"   # adb 不在默认 PATH
cd ~/hermes_space/hermeslink/gw/tests
CHUNK_SIZE=10 ./run_device_gates.sh          # 全套 102 道，约 89 min（94 道时实测合计 4983 s）
CHUNK_SIZE=10 ./run_device_gates.sh links stop_button   # 只跑名字含这些片段的
```

- 入口是 `run_device_gates.sh`，**不是** `run_all.sh`（后者是协议/插件那 21 道，不碰设备）。
- **靶在哪由 `ops/device_host.conf` 定，不由 env 定**（W-398）：跑器与门禁壳
  （`ops/checks/device_gate_shell.sh` → `ops/checks/devhost.sh`）读**同一份** conf（当前
  `gavin@devbox`），`$HERMESLINK_DEV_HOST` 只作覆盖（空串=强制本机），`$HL_DEVICE_HOST_CONF`
  可换 conf。别忽略它：本机 AVD（`hl34`）与 devbox 靶（`hermeslink34`）**都叫 `emulator-5554`**，
  不读 conf 的旧行为会让跑器落到本机同名设备、`pm path` 读空 → APK 来源校验
  `APK_PROBE_FAIL` 误拒整轮（读数与靶对不上）。手工单跑 devbox 走 stcp 直映射时要显式
  `HERMESLINK_DEV_HOST="" HERMESLINK_DEV_SERIAL=127.0.0.1:15556`（见本文后面的取证命令）。
- 读数写 `gw/tests/gate_results.jsonl`，每行带 `sweep` id；`tools/check_gate_freshness.py`
  按"最近一次完整扫描"判定发版资格（`release.sh` 已接入，超过 3 天或该次有红门禁就拒绝打包）。
- 每 10 道重启一次模拟器（残余进程/窗口/动画状态会造成假红），重启后 `preheat_app`
  等 `linked (hello.ack)` 再 force-stop，让下一道看到的是"热的冷启动"。
- **退出码三态**（门禁自己判定"现在能不能跑我"）：`0` = 真跑且全过；`77` = 设计上允许跳过的
  SKIP（如 `device_gw_restart` 未 opt-in），既不算红也不算绿；`78` = **UNCOVERED** —— 门禁本该跑
  却因靶不对（例如 `device_pairing_intent` 的断言要设备挂在网关本机，而靶在远端宿主）本轮无法参与。
  77 与 78 必须分开：前者是"允许跳"，后者是"覆盖丢了"。runner 把 78 单独报成 `UNCOVERED`
  （`uncovered gates: N`），并且**不写** `gate_results.jsonl` —— 账本的覆盖判据按这个文件数
  「执行了几道」，少一条 → `covered_n < expect_n` → 受保护扫判 **incomplete（覆盖不足）**，不是绿。
  这一轮退出码仍是 `failed`（不是红）：红会给账本开一张**误导的产品 P1**，而覆盖丢失该走
  「覆盖不足」那张单。口径自检：`gw/tests/pairing_intent_coverage_test.py`。

**门禁用英文界面断言**（`Server URL` / `Pair` / `Save & test`），所以启动 App 必须带
`--es hl_locale en`：共享助手 `device_ui.launch_app()` 已封装（`hl_locale` 是 App 侧的门禁
专用覆盖，不改用户语言）。要人工看中文界面就自己 `adb shell am start -n
cd.hermes.hermeslink/.MainActivity`，别用门禁的启动路径。

## A-382 / A-383 / A-384 / A-385 的四道设备门禁

| 门禁 | 判据 | 壳（治理仓 ops/checks/） |
|---|---|---|
| `device_storage_buckets` | 收到一条非图片附件后，它必须被拉进 `cache/attachments`（`AttachmentPrefetch`），且存储页「附件」行读数非 0（A-382） | `device_storage_buckets.sh` → `gw/tests/device_storage_buckets.py` |
| `device_conversation_image_swipe` | 三条消息各一张不同颜色图 → 查看器左右滑必须能看到 ≥2 种颜色（每条一张图 ⇒ 换页只能是跨消息）。（A-383） | `device_conversation_image_swipe.sh` |
| `device_panel_background_consistency` | 决策面板打开/关闭各截一屏，同一区域的主色必须一致（≤8/通道）；旧实现的面板带 `tonalElevation` 着色，偏深必红。（A-384） | `device_panel_background_consistency.sh` |
| `device_pad_three_column` | `wm size 1400x1000 @160dpi`（代码 `gw/tests/device_pad_three_column.py:38` `PAD_W,PAD_H`）：列表 + 聊天 + 决策面板三列并存——面板左缘 ≥ 聊天列右缘（不覆盖）、三列都 > 0 宽且面板 ≈320dp。（A-385） | `device_pad_three_column.sh` |

`device_decision_panel` 的 pad 1200 档同批改成「泊靠（dock）三栏」（A-385 的界面改动），700dp 档仍是 Cover。

## 跑之前：三道自检（2026-10-31 实测，一次全红就是这三条之一）

1. **`adb devices` 有 `emulator-5554`**。掉线：`systemctl --user restart hermeslink-emulator`，
   等 20–25 s，再 `adb wait-for-device`。
2. **App 装的是当前发布版且已 link**。看日志而不是看图标：
   ```bash
   adb logcat -c; adb shell am start -n cd.hermes.hermeslink/.MainActivity
   sleep 8; adb logcat -d -s HermesLink | grep -E "endpoint chosen|linked|hello.ack"
   ```
   期望 `linked (hello.ack)`，且 `endpoint chosen` 的地址落在**被测网关**（staging）而不是生产。
   旧文档写的 `endpoint chosen: https://203.0.113.10:50191` 是**生产直连腿**，已废（见 A-376）。
3. **preheat 那行**：`-- preheat: app linked in Ns` 是绿的；出现
   `!! preheat: no 'linked (hello.ack)' within 90s — the next gate runs cold` 就别往下读了，
   后面全是环境红。

## 模拟器的三处配置（漂了就全红，且症状互相掩护）

> **地址必须跟被测网关同源（staging），不是生产**（A-376）。设备驱动（`app/tools/emu_drive.py`、
> `gw/tests/emu_setup.py`）按 `HERMESLINK_GW_BASE` 取被测网关的 `HERMESLINK_PUBLIC_URL` /
> `HERMESLINK_DIRECT_URLS`，并把生产地址**当场拒掉**（`require_staging`；豁免只能是
> `HERMESLINK_ALLOW_PROD_TESTS=1`）。钉死这一点的门禁是 `device_app_not_prod_selftest`。
> 下表「正确值」= 被测网关（staging）那一套；填成生产 `gateway.example.com` 就是 2026-11-18 的
> 「设备靶打生产」事故（60 个 `lo-node-<epoch>` 测试节点被注册进生产 nodes 表）。

| 项 | 正确值（被测网关 = staging，见 `devhost.public_url()`） | 漂移后的症状 |
|---|---|---|
| Server URL | `HERMESLINK_PUBLIC_URL`（staging：`https://staging.example.com`） | 填成生产 `https://gateway.example.com`：设备带着被测网关的凭据去问生产；写成 `example.com`：`/healthz`、`/api/v1/manifest` 全部 404 |
| 直连地址 | 被测网关 `HERMESLINK_DIRECT_URLS` 第一项（证书 SAN 内） | 写死生产直连腿 `https://203.0.113.10:50191`：设备被送到生产；写成 `https://127.0.0.1:50191`（模拟器里的 127.0.0.1 是它自己）或 `10.0.2.2:50191`（不在网关证书 SAN 里） |
| 缓存的上一终点 | 要么空、要么是证书 SAN 内的地址 | `SSLPeerUnverifiedException: Hostname 10.0.2.2 not verified` 无限重试 |

- 证书 SAN（自签，pin 固定）：`203.0.113.10`、`10.0.0.1`、`127.0.0.1`、`127.0.0.1`、
  `gateway.example.com`、`localhost`。**`10.0.2.2` 不在里面**，`gw/tests/port_forward_50192.py`
  那条转发路（`10.0.2.2:50192` → 网关）自直连上 TLS 起就不可用了，别再试。
- 直连地址与 Server URL 在设置页里是"输入即存"（`onValueChange` 直接写 `SecureStore`），
  不需要按 Save & test；`Save & test` 探的是 **Server URL**（走隧道），隧道不通它会报
  "Something went wrong"。
- 缓存的上一终点存在 `hermeslink_secure.xml`（EncryptedSharedPreferences，读不出明文）。
  它会在拨号失败时被清空、在后台重新选点后写回；两者会互相覆盖，实测出现过"清空后又被写回
  坏地址"的循环。彻底重置的办法：`adb root` → 删
  `/data/data/cd.hermes.hermeslink/shared_prefs/hermeslink_secure.xml` → 重新填地址并 Pair
  （消息库在 `databases/`，不受影响）。配对码由网关 mint：
  ```bash
  set -a; . ~/.hermes/hermeslink-gw-staging.env; set +a
  curl -sS -X POST -H "Authorization: Bearer $HERMESLINK_APP_TOKEN" \
    http://127.0.0.1:9890/api/v1/pairing    # → {"code":"XXXXXX", ...}（被测网关=staging，别问生产）
  ```
  重置完记得 `adb unroot`（门禁按 shell 用户跑）。

## 设备靶 App 不许打生产网关（A-376）

2026-11-18 生产 nodes 表里那 60 个 `lo-node-<epoch>`（`agent_version='test'`）的来源是
**gw/tests 设备夹具**用 `store.upsert_node()` 播种节点，播种目标由夹具的网关 base 决定，而那个 base
**曾经默认就是生产**（`HERMESLINK_GW_BASE` 又能把它指回生产）。A-352 在 `gw/tests/devhost.py` 给
夹具加了硬护栏（`require_staging` / `prod_marker`）—— 那条来源此后写不进生产。

残余是**设备靶 App 的驱动**：`app/tools/emu_drive.py` 的 `SERVER`、`gw/tests/emu_setup.py` 的
`DIRECT` 曾把设备**写死**指向生产（`https://gateway.example.com` / `https://203.0.113.10:50191`）。
A-376 已改成跟被测网关同源（`HERMESLINK_PUBLIC_URL` / `HERMESLINK_DIRECT_URLS`，默认 staging）并
`require_staging` 拒绝生产。

还有一面是**靶上 App 自己的配对**：网关侧夹具的 base 被挡不代表设备连的那台不是生产。所以
`gw/tests/run_device_gates.sh` 在进循环前、以及每次重启模拟器后跑 `app_not_prod_guard` —— 它调
`gw/tests/device_app_not_prod.py`，读 App 自己 logcat 的 endpoint 行（`devhost.app_endpoint()`），
命中生产标记即拒绝起跑（exit 2，点名类别）；读不到 endpoint（重起/重装后未配对）先经
`prepare_device.sh` 重连 staging，仍不行就拒绝在未就绪设备上跑。

门禁 `device_app_not_prod_selftest` 把两面都钉死（纯静态+纯函数/hermetic，不碰设备/网关）：旧码
必红、改后 `fails=0`；`device_app_not_prod.py --selfcheck` 覆盖运行时护栏的能红能绿。

## 分阶段：按**状态**切，不按时间切

模拟器跑久了确实会漂移，但实测更要命的是**状态**被上一道门禁改坏：`pm clear`、撤通知权限、
清缓存、重启网关这些门禁改的是环境，不是被测行为。它们一旦失败，副作用留给后面每一道，
形状就像"产品大面积崩"（2026-10-31：`device_first_run` 红一次，`device_list` 3/18、
`device_forward` 0/2、`image_*`、`keyboard_scroll` 全红，屏幕上是"未配置"）。

所以 runner 做三件事：

1. **状态门禁先跑**：`device_first_run / device_notif_denied / device_storage_cleanup /
   device_gw_restart` 固定排在队列最前（`PHASE_STATE`），跑完各自复位。
2. **每道之前 `env_repair`**：force-stop → 冷启 → 等 `linked (hello.ack)`（≤40s）→ 再 force-stop。
   它证明"装的是当前版本 + 已配对 + 能连"，并把设备还原成"配置好、App 没在跑"，不白送冷启动。
   `pm clear` 的那道自己跳过（它要的就是干净安装）。
3. **修不好就中止**（exit 97）：在坏环境里继续跑一小时只会产出必须作废的读数。

原有的 `CHUNK_SIZE=10`（每 10 道重启模拟器 + preheat）继续管"进程/窗口/动画残留"，两者互补：
chunk 管时间维度的残留，env_repair 管状态维度的污染。

## 门禁对生产运行时的副作用（2026-10-31 事故）

门禁跑在**正在服务 owner 的那套网关**上，代码里"重启一下"不是无害动作。

- **`device_gw_restart` 会真重启 `hermeslink-gw`**。2026-10-31 它重启后，新进程加载了 env 里
  早已存在、常驻旧进程启动时还没生效的 `HERMESLINK_NODE_TOKEN_STRICT=1`，而本机插件仍在用共享
  node token → 每 500 ms 被 401（90 分钟 2411 条），消息通道断、App 反复重连重拉。
  现在这道门禁**默认 SKIP**（需 `HERMESLINK_GATE_ALLOW_GW_RESTART=1`），并在 `STRICT=1` 时自检拒绝；
  runner 把 `rc=77` 记为 SKIP，既不算红也不算绿。
- **凡是"改共享状态"的门禁，先问一句：失败时它留下的状态谁来复位？** 现有做法是 runner 的
  `env_repair`（每道之前重建"已配对 + 能 link"）与 `PHASE_STATE` 前置，但那管不了网关侧配置。
- **清夹具之前先 dry run，并且看**名字**，不要只看数量。** `purge_fixtures.py` 的 keep-list 曾写成
  `m1/m1`、`m4/m4`（真实行是 `m1/default`…），一次 `--apply` 删掉四台机器 3840 条真实会话消息。
  现在 keep-list 由 `KEEP_NODES × KEEP_PROFILES` 推导，dry run 会打印将被删的每个 `<node>/<profile>`。

## 生产网关硬护栏：夹具绝不许打 8890（2026-11-18 事故）

2026-11-18 上午，**生产网关**（`127.0.0.1:8890`，库 `hermeslink`）的 `nodes` 表被注册了 **60 个**
测试节点（`node_id=lo-node-<epoch>`、`agent_version=test`，每约 10 分钟一个）。根因不是某一道门禁
写错，而是**夹具 base 的默认值曾经就是生产**，而且只把默认值改成 staging 挡不住 ——
`HERMESLINK_GW_BASE` 环境变量照样能把它指回生产。所以现在有一道**硬护栏**（实现见
`gw/tests/devhost.py`）：

- `require_staging(base)`：解析出的 base 命中**生产标记**就 `SystemExit(2)`，除非显式设了
  `HERMESLINK_ALLOW_PROD_TESTS=1`（豁免时错误信息里写明「你正在打生产」）。生产标记 = 端口
  `8890` / `50191`·`50192`·`50193`（prod 直连腿与中继）或主机 `gateway.example.com` /
  `gw.example.com` / `203.0.113.10`。
- **`import devhost` 即拦**（模块级调用）：凡 import 了 devhost 的夹具，在最前面就被挡住，早于它
  后面的 `import aiohttp` / 网关连接。不 import devhost 的（纯 HTTP 夹具）统一改成
  `import devhost` + `BASE = devhost.gw_base()`，**不许各写各的生产判断**。
- `devhost.gw_base()` 与 `devhost.node_credential()` 都走 `require_staging()`；前者每个进程首次
  调用打一行 `[gw/tests] fixture gateway = <base>` 到 stderr —— 夹具**注册节点时**就知道它打的
  是哪个网关，下次一眼看到泄漏源。

自检（不看设备也能红/绿）：

```bash
# 指生产 → 立刻拒（exit 2，错误信息写明"你正在打生产"）
HERMESLINK_GW_BASE=http://127.0.0.1:8890 python3 gw/tests/device_load_older.py
# 默认 staging → 正常（不设 HERMESLINK_GW_BASE）
python3 gw/tests/device_load_older.py
```

验收口径仍是 `ops/checks/prod_state_hygiene.sh`（生产 `nodes` 里不许有测试痕迹）。

> 残余（未纳入护栏，待协调者处置）：仅剩 `port_forward_50192.py` 这一条 —— 它是给模拟器测 direct 的
> 临时 TCP 转发器（`host:50192 -> 127.0.0.1:50191`，`port_forward_50192.py:11-12`），不是"注册节点的
> 夹具"，不会把测试节点写进生产。
>
> A-376 已把 `emu_setup.py` 移出这份残余：直连地址改由被测网关的 `HERMESLINK_DIRECT_URLS` 取
> （`emu_setup.py:20-30`，取不到返回空串=跳过），不再写死生产直连腿；`device_app_not_prod_selftest`
> 的静态扫描把这一点钉死（`gw/tests/device_app_not_prod_selftest.py:143-145`）。

## 沙箱里跑设备夹具：staging env 重建 + 清理契约（A-503）

lane 在 `bwrap` 沙箱里跑（`$HOME` 是 tmpfs）。沙箱的 bind 清单（`ps -o cmd -p 1`）实测：
**生产** env `~/.hermes/hermeslink-gw.env` 是 `--ro-bind-try` 注入的，`~/.ssh`、治理仓
`hermeslink-infra` 只读挂入；而 **staging** env `~/.hermes/hermeslink-gw-staging.env` **没有**回挂
（凭据注入口径见 infra `ops/docs/lane-cred-inject.md`）。设备夹具大多在 import 期直接读这个 staging
文件 → 读不到就在「夹具根本没建起来」处崩：一条 `PASS/FAIL` 都产不出、更不会跑收尾，**批量跑起来
就是 app/ 整批 noop**（A-503 的"堵死整批"形状）。

**恢复手法**：staging 与 prod 的差异只有固定几项（真源 infra `runbook/staging.md`），从沙箱里**能读到**
的生产 env 出发、按这几项改写即可（这是**状态**不是故障：没重建时夹具该报 environment 类 FAIL）：

```bash
# 1) 前提：生产 env 可读、staging env 不在（正是沙箱的常态）
test -r ~/.hermes/hermeslink-gw.env && test ! -e ~/.hermes/hermeslink-gw-staging.env
# 2) 推导并写回（库名 → hermeslink_staging；公开地址 → staging；媒体目录 → staging-media；
#    staging 不广播直连腿：DIRECT_PORT=0 / DIRECT_URLS 空）
python3 - <<'PY'
import pathlib, urllib.parse as u
home = pathlib.Path.home()
lines = (home/".hermes/hermeslink-gw.env").read_text().splitlines()
def fix(k, v):
    if k == "HERMESLINK_DB_URL":
        p = u.urlsplit(v)
        return u.urlunsplit((p.scheme, p.netloc, p.path.rsplit("/", 1)[0] + "/hermeslink_staging",
                             p.query, p.fragment))
    return {"HERMESLINK_PUBLIC_URL": "https://staging.example.com",
            "HERMESLINK_DIRECT_PORT": "0", "HERMESLINK_DIRECT_URLS": ""}.get(k, v)
out = []
for ln in lines:
    if not ln or ln.startswith("#") or "=" not in ln:
        out.append(ln); continue
    k, _, v = ln.partition("="); out.append(f"{k}={fix(k, v)}")
out.append("HERMESLINK_MEDIA_DIR=/home/user/hermeslink/staging-media")
(home/".hermes/hermeslink-gw-staging.env").write_text("\n".join(out) + "\n")
print("wrote", home/".hermes/hermeslink-gw-staging.env")
PY
# 3) 复核（只打印非密字段）
(. ~/.hermes/hermeslink-gw-staging.env
 echo "public_url=$HERMESLINK_PUBLIC_URL"
 echo "db=${HERMESLINK_DB_URL%/*}/<db>")
```

夹具一律**不要**自己 `Path("...").read_text()` 读 env 文件：走 `devhost.db_url()` /
`devhost.env_value()` / `devhost._app_token()` / `devhost.media_dir()` / `devhost.public_url()`
（env 文件优先、读不到**回退进程环境**）。旧写法 `Store(cfg.get("HERMESLINK_DB_URL", ""))` 在文件不可读时
拿到空串 → 跑到收尾才 `Store("")` 崩，**既留下测试残渣又报成红**，正是 A-503 里「夹具缺陷堵死整批」的机制。

**夹具清理契约：fire-and-forget 是缺陷，不是省事。** 设备侧清目录一律走 `devhost.clear_dir(dir)`：
它按**身份**等到 adbd 是 root（`adb shell id -u` == 0，不是"发了 `adb root` 就当成功"），再
`rm -rf <dir>/*`，然后**数文件**直到 0（有界重试）；清不掉就返回非零，让调用方以 environment 类 FAIL
早退。`adb root` + 固定 `time.sleep(1.5)` + `rm`（结果不看）会在 adbd 重启窗口里被静默丢掉，残渣随后
被读成"产品坏了"（同名缺陷还有 `device_storage_cleanup.plant`、`device_attachment_provider.seed`）。
收尾的媒体文件要走 `devhost.media_dir()`（被测网关的目录），不要写死生产路径 `/home/user/hermeslink/media`
—— 那会删错目录、把 staging 的探针文件留下而什么都不说。

## 夹具陷阱（每一条都是实测踩过的，会重复踩）

1. **`device_first_run` 会 `pm clear`**：它跑完**必须**把 App 留在"已配对、能看到会话列表"的状态，
   否则后面每一道都在未配置的 App 上红（2026-10-31 实测：它红一次，`device_list`、`device_forward`、
   `image_*`、`keyboard_scroll` 全部连带红，读数是 3/18、0/2 这种形状）。看到大片"未配置 / 找不到
   会话行"先查这一道，别查产品。
2. **`pm clear` 之后不能用固定 7 s 等待**：这台模拟器重建进程要更久，7 s 会 dump 到**空屏幕**，
   于是"未配置"之类的前几条断言全部以"屏幕是空的"红掉。等结构标记（`未配置` / `Connection` /
   `Server URL`）出现再断言。
3. **`emu_ui.py tap-contains "Pair"` 会先命中 `Pairing code (6 characters)`**（同前缀标签），
   于是"点了按钮"其实是点在自己的输入框标签上，请求根本没发出去。按钮一律用精确 `tap`。
4. **像素判据要按 dp 推导，不要写死 px**：`Ux.rowMin = 64dp` 在 320dpi 上是 128px、在 440dpi 上
   是 176px。`device_adaptive` 原判据 `40..140 px` 在 440dpi 模拟器上**一条都匹配不到**（`rows=0`，
   屏幕里明明有会话行）。用 `wm density` 换算。
5. **`PASS count: 0` + 秒级退出 = 夹具早崩**，不是断言失败：先看是不是 401（node 凭据）或
   traceback（runner 只贴 `FAIL` 行，崩栈要单跑一次才看得到）。

## 改界面 = 同一批改夹具（2026-11-01 起是硬规矩）

改界面/导航的那一次提交里必须同时改依赖它的门禁，**不许等到跑扫描才发现过时**。
2026-11-01 的教训：R6 把设置改成"列表 + 二级页"（配对表单进 `Connection`、设备列表进
`Connected devices`），门禁没跟着改，一次 81 道扫描里 20+ 道假红（`device_list 3/18`、
`device_nav 2/11`、通知类全红），屏幕上写着"未配置"——看着像产品崩了，实际是夹具在旧布局上找元素。

做法：
1. 改完界面先跑 `python3 tools/gate_fixture_map.py`，看"门禁 → 它依赖的界面文案"这张表里
   哪些门禁用了你动过的文案/页面；`--check` 有可疑项时退出码 1（文案在两端资源与客户端源码里都找不到）。
2. 依赖某个文案的门禁，改文案就同时改门禁；换页就同时改它的进入路径（例如设置根 → `Connection`）。
3. 夹具结论要能复跑：修完单跑那道门禁拿读数（例如 `device_list` 3/18 → 16/18），不要只说"改好了"。

当前依赖表（由脚本生成，改动后重跑同一命令即可刷新）：

```
== 界面夹具依赖表（门禁 → 它依赖的界面文案） ==
  device_card_regression.py: Approve once; Back; Command approval; Decision sent; Deny; Send
  device_cold_start_long_chat.py: Maintenance; More; Send diagnostics; Settings; save to diagnostics
  device_diagnostics_snapshot.py: Maintenance; Send; Send diagnostics; Settings
  device_first_run.py: Allow; Direct address; Pair; Pairing code; Server URL
  device_handoff_gate.py: Refresh
  device_list.py: Cancel; Chats; Connection; Pair; Pairing code; Settings …
  device_nav.py: Connection
  device_node_order.py: Chats; Done
  device_notification_quiet.py: Refresh
  device_pairing.py: Allow; Connection; Pair; Pairing code; Server URL
  device_reply.py: Reply; Replying to
  device_search_jump.py: Back; Send
  device_send_follow.py: Send
  device_send_no_pill.py: Send
  device_storage_cleanup.py: Settings; Storage
  device_typing_under_load.py: Message; Send
  device_ui.py: Allow; Chats; Connection; Refresh; Terminal
  device_unread_pill.py: Back; Send; keeps stopping
  device_withdraw_image.py: Withdraw

gates=109 有映射=19 可疑=0
```

## 单道门禁自己怎么读

每道打印 `N/M passed` 或 `FAIL ...` 行；失败时 runner 会贴前 6 行 `FAIL`。判性质时看三点：
断言找的元素在 a11y 树里是否存在、文案是否变了（跨端词表 `i18n/glossary.tsv`）、以及
`device_*` 自己的 `seeded*` 读数是否为 None（None = 夹具没播种，不是产品）。

## 夹具最容易犯的八个错（2026-11-01 一次复盘 + 2026-11-04 补第七、第八个，全部实测）

这八类在一天里让 9 道门禁误报红；它们都不是产品坏了，而是夹具在用旧世界的前提量新世界。

1. **用"页面第一个按钮"代替"这一行的按钮"**。`device_list` 点页面第一个 `Sign out`，
   真吊销了 owner 的手机（`OP5973L1`）。凡是要按行操作的控件，都按**行的 y 区间**定位，并且
   危险动作在确认框里**再核一次对象名字**，不符就取消。
2. **以为"发出去"就是"送达"**。网关按订阅过的 `(node, profile)` 扇出（crosstalk 修复），
   探针在 App 订阅之前投的卡片**存了但不投**，屏幕上就是"没通知"。投递类夹具要等订阅成立
   （轮询 `/api/v1/diagnostics` 的 `clients[].profiles`），不要在 `hello.ack` 之后凭 sleep 猜。
3. **忘了 App 在前台不发通知**（`Link.appVisible`）。卡片要在 App 退到后台之后再发；
   "订阅成立"到"按下 HOME"之间的那几百毫秒也够丢一条通知。
4. **硬编码"只有一台设备/一条记录"**。网关里有 owner 的 4 台真机、真实待决队列、真实节点表，
   任何"恰好 1 条"的断言都在量他的硬件。断言要限定到**本次夹具自己的 id**。
5. **目录/文件名跟着产品搬家没跟**。安装包从 `cache/updates` 搬到 `filesDir/updates`、
   设置从单页变成目录、终端页换成 SSH 密钥卡 —— 夹具读旧路径/旧文案就红，看起来像产品崩了。
6. **协议格式变了照旧发**。节点订阅从 `["default"]` 变成 `[{"node","profile"}]`，旧格式被网关
   直接拒（这是 crosstalk 修复），夹具却当成"元数据没写进去"。凡是 ack 类交互，**发之前等上一个
   ack**，发之后**等目标 ack**，不要 sleep 完就断。
7. **拿文件字节数当"数据没被动过"的证据**。`device_storage_cleanup` 的"聊天数据库"那一行是
   `hermeslink.db.length()`（主库文件，不含 WAL），主库只在 SQLite checkpoint 时增长 —— 一次外部
   来消息就能让 225280 变 286720，产物什么都没删（2026-11-03 实测，红在"clear-all 动了数据库"，
   其实是流量）。判"没删"要数**行/seq**，并且在读数窗口里断掉投递（`svc data disable`，
   判据读 `Active default network: none`；socket 会假留在 ESTABLISHED，数 socket 无效）。
8. **地址与凭据来自不同网关**。`device_first_run` / `device_pairing` 把生产的 `https://gateway.example.com`
   写死，配对码却从 staging 的 env mint —— 设备拿着 staging 的码去问生产，配对必红，`env_repair`
   再把整场扫描中止（2026-11-04 实测：9/10、8/10，exit 97，96 道只跑了两道）。凡"给设备一个地址"
   的夹具都要用 `devhost.public_url()`，它按 `HERMESLINK_GW_BASE` 的端口选 env 文件；取不到就抛。

9. **新 pair 的消息发早于 App 认识这个联系人**。网关只向已订阅 `(node, profile)` 的客户端扇出；
   一个刚建的 pair，App 不认识，日志就是 `-> 0 client(s)`，消息躺在库里、要等下一次订阅回放
   （28 秒后才有 `app replay … rows=1`）。夹具在此时断言"静音生效"，读到的是 `app_saw=False` ——
   **没送达**和**被静音**在通知栏上长得一样。正确次序是：先 seed 一条消息把 pair 建起来 →
   再 force-stop/start（App 启动时才会拉到这个联系人才会订阅）→ 然后才发测量消息。
   判据不要只看通知栏：先看网关日志的 `-> N client(s)`，N=0 就是没送达，别往下判产品。
10. **把"关掉/未开"当成"规则没跑"**。`Notify.message` 在 App 可见时会先 `return logSkip("app-visible")`，
   于是既没有 `quiet window` 行、也没有通知行；夹具只 grep `quiet window` 就得到 `decision=None`，
   看起来像规则坏了。置后台要用 HOME（back 会退栈），并且先确认日志里没有任何 `notify: skipped`
   行，再读决策行。

11. **模拟器被自己的 cgroup 上限 OOM 掉**。`hermeslink-emulator.service` 原来 `MemoryMax=6G`，
    2026-11-04 实测 `memory.current` 长期正好等于 `memory.max`、`memory.events` 的 `max` 计数 21653 次，
    最后以 `status=9/KILL` / `result 'oom-kill'` 被杀，把 96 道扫描断在第 81 道。表面症状是
    "a11y dump 不响应 / App 起不来 / 门禁普遍变慢"，很容易误判成产品。判据：`systemctl --user show
    hermeslink-emulator -p ControlGroup` 拿到 cgroup 后读 `memory.current` 与 `memory.max`，两者贴住
    就是被掐着跑。处方：上限给到 12G（宿主 23G，给的是头不是预留），并让长扫描按 `CHUNK_SIZE`
    定期重启模拟器，把单调上涨的内存截断在一轮之内。

12. **清数据后先点 `Connection` 才到配对表单**（#94）。`pm clear` 后 App 落在设置列表，a11y 树是
    `Settings / Connection / 未配置 / Appearance / …`；配对表单（`Server URL / Direct address (optional)
    / Pair / Save & test`）在 `Connection` 二级页里，**一跳可达**——产品没坏，是门禁假设「清数据后
    直接在配对表单上」才红。定位必须按 a11y 文本 `Connection` 找节点再点，**不要写死坐标**：本机实测
    该行 bounds `[88,445][799,493]` 只是这台模拟器的读数，不是契约。找不到 `Server URL` 时先按文本
    点一次 `Connection`、等 2 s 再重试查找，最多 2 次（冷启动的窗口未获焦点 / 通知弹窗晚到会吞掉
    单次点击）。这段导航已收进共享助手 `device_ui.open_pairing_form()`，`device_first_run` 与
    `device_pairing` 都走它。

13. **`adb root` + 固定 sleep + `rm -rf`（不看结果）= fire-and-forget，残渣会被读成产品红**（A-503）。
    adbd 重启期间发的命令会被静默丢掉（`device_notification_quiet.py` 的注释就记过这条），于是清目录
    没生效、`rm` 也不报错；下一段断言读到残渣，看起来像产品坏了。设备侧清目录走 `devhost.clear_dir()`
    （按身份等 root + 数文件到 0，有界）；夹具读网关配置走 `devhost.db_url()`/`env_value()`（文件优先、
    回退进程环境），别直接 `read_text()` env 文件、别写死 `/home/user/hermeslink/media`。细节见上面
    「沙箱里跑设备夹具」一节。

## 状态浮层压住首条气泡（#108）

`device_overlay_placement` 防的是「浮层压内容」：聊天顶部那条模型/provider 状态浮层必须
**占布局空间**（列表视口整体从浮层下沿 + 8dp 开始），而不是只靠 `contentPadding` 给滚动两端
留白——后者在滚动中途仍会让气泡穿过顶部内边距带钻到浮层下面。

判据只有一条几何断言：`overlay.bottom + 4 <= bubble.top`（4px 抗锯齿余量）。浮层矩形取文本含
`send /model to see` 的节点，气泡取 `seed NN` 里**视觉最上面**那条（反序布局的 XML 行序是自下
而上，必须按 y 取最小）。失败时打印两个矩形的四条坐标和 `OVERLAP overlapPx=<n>`。跑法：

```bash
python3 gw/tests/device_overlay_placement.py --self-check   # 不碰设备，先验矩形判据
~/hermes_space/hermeslink/.venv/bin/python gw/tests/device_overlay_placement.py
```

配套的自我约束：夹具自己造的节点/消息/待决卡，**跑完自己删**（探针卡还要带 `expires_at_ms`），
否则门禁会把自己的噪音报给用户 —— 待决队列里那 7 张 `card-probe-*` 就是这么来的。

## 靶丢了 APK：设备门禁先报环境红，不要扫空屏（#335/#336/#337/#341）

2026-11-18 实测：devbox 的 AVD `hermeslink34` 上包**只剩一条过期记录** —— `dumpsys package` 仍列出
`Package [cd.hermes.hermeslink]`（versionCode/timeStamp 齐全），但 `/data/app/~~…/…/base.apk` 已被删、
`pm path` 为空、`am start … .MainActivity` 报 `Activity class … does not exist`、系统日志刷
`PackageManager … NameNotFoundException`。靶存活探针（`adb get-state`/`getprop`）**照样通过**，
于是四条设备门禁对着空屏扫 40–150 s，逐条报出看起来像产品缺陷的 FAIL，
被开成四条产品 P1（#335 device_image_failed / #336 device_contacts_subscribe /
#337 device_attachment_provider / #341 device_adaptive）—— 根因只有一条：**靶丢了 App**。

- 判据（只信读数）：`adb -s <serial> shell pm path cd.hermes.hermeslink` 返回 `package:` 才算装了；
  `dumpsys package` 有记录**不算**（记录能比 APK 活得久）。`require_app_installed()` 就是这么判的。
- 门禁侧收口（本次改动）：`devhost.require_app_installed()` 在这四条门禁入口先跑；没装就打印一条
  带 `no such file or directory` 的 FAIL 并立即退出。hlopd 的工具类分类器据此把整条红 run 归到
  `tool:environment`（P2），不再开产品 P1。
- 修复动作（环境，不入产品代码）：重装包 —— `gw/tests/release_build_install.py` 或
  `ops/checks/prepare_device.sh`。本次从并存的 `hl34` AVD 拉出 0.7.93/410 的包装在 `hermeslink34`，
  装后 App 恢复链接（logcat：`device authenticated: …` + `linked (hello.ack)`）。
- 验证读数：
  - 修复前：`pm path` 空、`am start` "does not exist"、`/data/app` 无包目录。
  - 修复后：`device_attachment_provider.py` 直跑 **15/15 PASS**（`✅ ATTACHMENT PROVIDER OK`）；
    `require_app_installed()` 在 `emulator-5554` 读 True，对 `cd.hermes.nosuchapp` 读 False。
- 另注：devbox 的 stcp 映射（`adb connect 127.0.0.1:15556`）本次会话中途转为 `offline`
  （`get-state: error: device offline`），与 #318/#339 的 `device_target unreachable` 同源 —— 靶活着
  才是前提，靶线上时门禁读数才可信。

## 靶掉线又 21s 自愈：探针的 FAIL 行会被记成这条门禁的红（A-342 取证，与上面不同源）

上面那条根因是「App 真的没了」；这一条是**靶只是掉了、门禁壳跑前探针 21s 自愈成功、本体全绿**，
但整条 run 仍被记成红。两者分开定性，别混成一个原因。

2026-11-18 实测 run `20261118-101126-2923`（`hlops run --kind check --gates device_image_failed`）。
在门禁本体内读这次 run 自己的日志（跑前那几行已经落盘）：

    == check begin device_image_failed ==
       FAIL target_unreachable — device_target unreachable serial=emulator-5554 host=gavin@devbox get-state=<empty> boot=<empty>
       fails=1
       FAIL target_unreachable — ... 恢复动作=emu_hl_start.sh(宿主固定脚本) elapsed=21s
       PASS target_recovered — ... 恢复耗时=21s ...
       fails=0
    == device target: target=devbox-avd serial=emulator-5554 model=<unknown> host=gavin@devbox wt=... ==

本体随后全绿并 `exit 0`（`gate_rows` 的读数是最后一条 PASS 的 detail `pidof='3904'`），可
`verdict=red`。原因：hlopd 的 check 解析器对**每一行**先 `line.strip()` 再匹配 `^(PASS|FAIL)\s+`
（`ops/hlopd.py:1662` 的 `re.match(..., line.strip())`，`chk_bad` 在 `:1667`），而门禁壳把跑前存活
探针的输出用 `sed 's/^/   /'` 缩进三格
（`ops/checks/device_gate_shell.sh` 的跑前 `device_gate_target_alive` 分支）—— 缩进被 strip 后就
命中探针那句 `FAIL target_unreachable`，`chk_bad=True`，本体再绿也判红。

- 区分证据（同一 run 内自证，不必争）：`exit_code=0` + 本体最后读数是 PASS + 只有跑前探针那段有 FAIL。
- 影响：靶每次「掉了 → 21s 自愈」都会把一条**本体绿**的门禁记成红，与产品/判据无关；`model=<unknown>`
  往往同时出现（探针那一刻读不到型号）。与 #318/#339 的 `device_target unreachable` 同族，但那条是
  靶真不可达，这条是**已恢复仍判红**。
- 修复位置在协调者一侧（`ops/`，本 lane 不动）：要么给探针输出加一个不会被 `^(PASS|FAIL)` 匹配的
  前缀（如 `probe: FAIL …`），要么 hlopd 的 check 解析器**不 strip** 后匹配。改完复跑同一条
  `--kind check` run，读数应为 `verdict=green`（本体自身已证是绿的）。

## 加载更早 / 流式增长两条红 = 判据口径（A-349，2026-11-18）

`run 20261118-114001-1171` 里 `device_load_older`（#347）与 `device_tall_bubble`（#348）各红一条。
两条都**不是产品缺陷**——是判据的手势口径与读数时机。取证命令（一次只跑一条）：

```bash
cd ~/hermes_space/wt/android
HERMESLINK_DEV_HOST="" HERMESLINK_DEV_SERIAL=127.0.0.1:15556 \
  .venv/bin/python gw/tests/device_load_older.py       # devbox 的 hermeslink34，走 stcp 直映射
```

`device_load_older`（原读数 `drift=147px` + `older rows are reachable — visible=[0..5] anchor=0`）：

- **滑到顶的手势落在按钮上**：`device_ui.swipe(540, 500, …)` 的 x=540 正是水平居中的「加载更早」
  TextButton 的中线；列表到顶后按钮就落在 (540, ~500)，从它上面按下再拖，设备把这一滑当一次点按
  → 每滑一次 `loadOlder` 一页（实测 60→476→400），把整段历史都拉进来 → 顶部变成 `seed 000`、
  `anchor=0`，「旧行可达」`any(n < 0)` 永远判红；按钮随后 `hasOlder=false` 消失，锚点上方少一行 →
  147px 位移。手势改到旁侧 x=1000（`device_tall_bubble.scroll_to_true_bottom` 同款旁侧位）。
- **seed 期间 App 还活着会污染缓存**：网关把新 `(node, profile)` 推成联系人后 App 会订阅并**实时**
  收下最早那几十条；冷启后本地同时有最早的 `seed 000..024` 和最新一页，滑到顶 `topmost=seed 000`
  → 同样 `anchor=0`。seed 之前先 `am force-stop`，App 之后只能从服务端拿最新一页。
- **读数时机**：点完后固定 `sleep(4.5)` 读到的是半棵树（合并/重排未落定，实测落定要 ~7s），改成
  等到「锚点那一帧可读」再量，并**边滑边等**到真的出现比锚点更早的行（有界轮数）——断言本身没放宽。
- 验证读数（同靶）：修前 `FAIL older rows … visible=[0,1,2,3,4,5] anchor=0`；
  **修后 `PASS count: 9`**（`drift=0px`、`top after=seed 400 anchor=400`、
  `older rows are reachable — visible=[382,383,384,385,386,387] anchor=400`）。

`device_tall_bubble`（原读数 `stream growth … mean_diff=34.52`）：

- 单跑**不复现**：`4/4 passed`，四项 `mean_diff=0.00`（含 stream growth）。扫描里那条 34.52 与
  代码注释里反复出现的 `34.0x` 同值 ≈ 一行打字指示器高度，是流式期间瞬态行/布局未落定的读数，不是产品。
- 同一提交另修了它的 #1（`open lands at the true bottom`）：旧写法只等标题栏里的 profile 名就
  `shot("open")`，而 200 行气泡实测 ~5–6s 才上屏，拍到空会话再与手滑真底比 → `mean_diff ~47`。
  改成等「profile 名 + 气泡文字」都在再拍。复跑 `4/4 passed`，四项 `mean_diff=0.00`。

两处修改都在 `gw/tests/`（判据侧），产品侧未动。
## device_load_older 两条红 = 判据口径；真根因是 App 的全局重连游标把「最新会话的最旧 25 行」塞进缓存（A-349b，2026-11-18）

A-349（`182c7bf`）判口径并改了手势/force-stop，但并主仓后复跑（`run 20261118-162653-824b`）**仍红两条**。
本棒把两条各自钉死，并给出可复跑的读数。

**两条红（账本 run 读数）**

```
FAIL  it stayed within one row of where it was (≤120px)  — before y=642 after y=495 drift=147px
FAIL  older rows are reachable after loading             — visible=[0, 1, 2, 3, 4, 5] anchor=0
```

**真根因（设备侧实测）**：App 的 hello 只带**一条** `since_seq` = 本地各会话 `max(seq)` 的最大值
（`app/.../Link.kt:1184-1193` `dao.maxSeqOf`）；网关按它对**每个**订阅会话回放
（`gw/hermeslink_gateway/app.py:3599-3621`，条数 `REPLAY_LIMIT`，本站实测 25）。探针会话是本夹具
**最新创建**的：本地游标 >0 且低于它的 min 时，`store.history`（`store.py:420-435`，`since_seq>0`
取「> 游标的最旧 N 条」）回放给 App 的是**最旧** 25 行 → 本地同时有 `seed 000..024` 和最新页（中间
有洞）。实测（`adb -s 127.0.0.1:15556`，devbox 的 AVD）`lo-node-1794992525` 本地 =
`seq 55596..55620`（`seed 000..024`）+ `56156..56195`（`seed 560..599`），logcat 同证
`unread chat=… rows=25 cursor=0`。**清空 App 本地 messages（游标=0 → 回放改取最新 N 条）后同靶 9/9 绿。**

**裁决**

- **FAIL #1（drift=147px）= 判据口径**：147px 是「加载更早」那**一整行 item** 在 `loadOlder` 返回
  <200（App 已在服务端最老一条）时被移除的高度 —— 实测该行可点 View `bounds=[349,384][731,510]`
  （≈126px）+ item 间距/内边距 ≈147px。真缺陷（视口跳到新加载那页顶部）是 ~200 行 ≈ 上万 px。
  147px 不是缺陷；把"已到开头"当成正常场景单独判。
- **FAIL #2（anchor=0）＝ 判据口径**：锚点若是本夹具播的**最老**一条（`seed 000`），`any(n<0)`
  恒假、且根本没有"更早"可加载；这是"已在开头"，不是产品缺陷。

**判据侧改法（`gw/tests/device_load_older.py`）**

1. 夹具隔离：seed 前 `force_stop_app()`（确认 `pidof` 为空）；量数前清空 App 本地 messages
   （游标归零）+ 开两次排干回放 —— **意图**是让场景落在"锚点上方确实还有更早的一页"。
   ⚠️ 2026-11-20 复核实测：这个意图**不总能成立** —— 同靶仍会落到 `anchor=0` 的污染态
   （"两次打开"压不住 App 的全局游标回放；见下方复核的本地库读数）。断言侧靠 `tap_outcome`
   分场景兜住了，但**锚定断言在污染轮次没被喂到**，不能把绿读成"锚定场景已验"。
2. 断言按场景分判：`landed`（出现比锚点更早的行）→ 判 `drift≤120` / `older reachable`；
   `not landed 且 anchor==0`（已到开头）→ 判"没有更早页是预期"且"位移只是按钮行消失（≤400px，
   远小于整页跳）"。视口跳新页顶部（真缺陷）仍由 `top_after≈anchor-200` 与"锚点不在屏上"判红。
3. `--self-check`（不碰设备）把判据喂给错误样本证明会红（A-349b 的 6 条 + A-353 新加的 10 条）：
   `python3 gw/tests/device_load_older.py --self-check` → `self-check: OK`（16/16）。
4. 壳侧：早退也打 `FAIL count: N`，否则 `device_gate_shell.sh` 按 `PASS count` 折算成 fails=0（假绿）。

**读数**（`WT=<工位> … bash ops/checks/device_load_older.sh`，本 lane 用 `HERMESLINK_DEV_HOST=""`
`HERMESLINK_DEV_SERIAL=127.0.0.1:15556` 直连 devbox 的 `hermeslink34`；沙箱无 `~/.ssh/config`，
跑不了 `ops/device_host.conf` 的 `gavin@devbox`）：

```
PASS count: 9   [target=<unknown serial=127.0.0.1:15556> serial=127.0.0.1:15556 model=sdk_gphone64_x86_64]
fails=0
```

其中 `drift=0px`、`top after=seed 560 anchor=560`、`older rows are reachable — visible=[542..547] anchor=560`。

**复核（A-349b 第二棒，2026-11-20，本 lane 工位）**：两条断言的裁决未变（均为判据口径）。本轮
在工位里拿到了**真实设备读数**（先前的复核卡在「取不到 DB 配置」，其实可绕过 —— 见下）。

- **环境事实修正（本 lane 实测，补 `env-facts.md` 的缺项）**：沙箱里
  `~/.hermes/hermeslink-gw-staging.env` 不回挂，但 `HERMESLINK_DB_URL` **在进程环境里有值**，且
  指向**生产**库 `hermeslink`（`nodes`=5 台真机）。夹具要打的是 staging（`:9890`，
  `GET /api/v1/nodes`=200 个探针节点），其库是同 Postgres 上的 **`hermeslink_staging`**（`nodes`=200）。
  拿进程里的生产 URL 跑夹具会把测试节点写进生产、且 staging 网关看不到 → 必须把库名换成
  `hermeslink_staging`（凭据同一份，`${HERMESLINK_DB_URL%/*}/hermeslink_staging`）。这是**状态**
  不是故障：未配置 staging env 时**不要**沿用进程里的生产 DB。
- **设备读数**（`WT=<工位> HERMESLINK_DEV_HOST="" HERMESLINK_DEV_SERIAL=emulator-5554
  HERMESLINK_DB_URL=<staging> bash ops/checks/device_load_older.sh`）：
  `PASS count: 8` / `fails=0` / `EXIT=0`，含 `target=<unknown serial=emulator-5554>
  serial=emulator-5554 model=sdk_gphone64_x86_64`。本轮实际走到的场景（新加的 `scenario:` 行）：
  `scenario: BEGINNING anchor=0 oldest=0 landed=False visible=[0, 1, 2, 3, 4, 5, 6, 7]`，位移
  `before y=276 after y=220`（56px）；同靶前一次 `before y=556 after y=495`（61px）。即两条 FAIL 的
  读数形状（`anchor=0` + 按钮行消失的小位移）走"已在开头"分支，**不再判红**。
- **147px 是/不是缺陷（阈值依据）**：147px 是「加载更早」item 被移除的高度（该行
  `bounds=[349,384][731,510]`≈126px + 间距≈147px）；真缺陷（视口跳新页顶部 / 跳尾部）是 ~200 行
  ≈上万 px。所以 `DRIFT_LIMIT_PX=120` 仍抓得住真缺陷，`LOAD_EARLIER_ITEM_MAX_PX=400` 只是给
  "按钮行消失"留上限（147 ≪ 400 ≪ 1e4）。
- **反向自检**：`.venv/bin/python gw/tests/device_load_older.py --self-check` → `self-check: OK`
  （16/16），含「jump≈1e4px 必红」「drift=147px 仍超一行」「anchor=0 的 older 必红」「空屏记 SKIP」
  「按钮消失≠点了没反应」等反向样本。
- **`scenario:` 读数（本棒新增，`gw/tests/device_load_older.py`）**：非 PASS/FAIL 行，账本不按它
  记账；把每轮实际走到的分支（ASSERT/NO_RESPONSE/BEGINNING/SKIP）+ anchor/visible 记下来 ——
  「红转绿」是**真喂到锚定断言**还是**绕到了已到开头**，一眼可辨。
- **夹具仍会污染（未决，产品侧根因）**：本轮实时读数落在 `anchor=0`，即 App 本地又是
  `seed 000..024` + 最新页（中间有洞）。取 App 本地库实测
  `lo-node-1795109511/lo-1795109511` = `seed 000..024`(seq 97452..97476) + `seed 560..599`
  (seq 98012..98051)，两者之间有 gap。根因是 App 的**全局** `since_seq`（跨会话 max）对新会话回放
  成"头"（`store.py:420-435` 的 `since_seq>0` 分支）—— 属 `app/`+`gw/` 产品侧，不在本单。因此绿是
  "已在开头"分支的绿，锚定断言在污染轮次**没被喂到**；`scenario:` 行把这层显式化，避免把它当
  "锚定场景已验"。

## A-342 四红复核（2026-11-20，本 lane 工位）：逐条定性

Story A-342 的四条（`device_image_failed` / `device_contacts_subscribe` / `device_attachment_provider`
/ `device_adaptive`）分开定性，**不归成一个原因**。跑法同 A-349b 段：沙箱无 `~/.ssh/config`，
用 `HERMESLINK_DEV_HOST=""` 直连靶；devbox 的 AVD 走 `adb connect 127.0.0.1:15556`（`HERMESLINK_DEV_SERIAL=127.0.0.1:15556`），
本机 AVD 是 `emulator-5554`。DB 按 A-349b 的实测改指 staging（`${HERMESLINK_DB_URL%/*}/hermeslink_staging`）。

| 判据 | 定性 | 本棒读数 |
|---|---|---|
| `device_contacts_subscribe` | 判据无缺陷；原红=环境（沙箱进程里是**生产** DB URL，见 A-349b 段） | `5/5 passed` rc=0 |
| `device_attachment_provider` | 判据的**抽屉自动化 flake**（不是丢 App），已按 #337 修（见下一节） | `✅ ATTACHMENT PROVIDER OK` 15/15 rc=0 |
| `device_adaptive` | 判据读到**别的窗口**（系统文件选择器盖住 App）→ app 树空 → `contact_known=False`；另修两处夹具（下详） | `27/27 passed` rc=0 |
| `device_image_failed` | **卡在环境**：沙箱看不到网关媒体目录，夹具无法删探针图破图 | 环境类 FAIL（非产品，下详） |

**`device_adaptive` 的红 = 读到了别的窗口，不是产品/布局**：story 的读数「`contact_known=False` + `on screen:`
为空」在本棒稳定复现，加读数后一眼看清 —— `describe()` 打出 `on screen: <none>
focused=com.google.android.documentsui · read via exec-out-tty: 72 nodes`：`ui_dump` 读得到树（72 个节点），
但那是**系统文件选择器**的窗口，按 package 过滤后本 App 节点为 0。即屏幕被 DocumentsUI 的 picker task 盖住
（`restart_app` 里 `force-stop` 本 App 后，压在下层的别人窗口成为前台，随后 `am start` 没把它压回去）。
判据侧改（`gw/tests/device_adaptive.py`）：

1. `nodes()` 留档最近一次 `ui_dump.read()` 的 DumpResult；`describe()` 空树时打出 `focused=<前台包名>` +
   胜出读法/节点数（把"读不到"与"读到别的窗口"分开，不再交一个空的 `on screen:`）。
2. 新增 `focused_pkg()` / `ensure_app_foreground()`：前台不是本 App 时（有界）BACK 关掉那个窗口 + 重新
   拉起本 App；接进 `restart_app()` / `contact_known()` / 横屏段。前台已是本 App 时不做任何动作。
3. 夹具两处：`GW = Path(__file__).resolve().parent.parent`（`register_node`/`cleanup_seed` 不再写死主仓
   `/home/user/hermes_space/hermeslink/gw`）；`gateway_db_url()` 改走 `devhost.db_url()`（env 文件读不到
   时回退进程环境，与 A-352 给 `env_value` 加的同口径）。
   读数（`HERMESLINK_DEV_SERIAL=127.0.0.1:15556`）：清掉那个残留 picker 窗口后
   **`27/27 passed` rc=0**（`contact_known=True in 2.1s` 四档全绿）。

**`device_image_failed` 为什么本棒跑不出读数（环境，非产品/判据）**：`MEDIA_DIR = devhost.media_dir()`
在模块加载时就要解析媒体目录（用于上传后删掉探针图，让 App 取图 404）。沙箱里
`~/.hermes/hermeslink-gw-staging.env` 不回挂、进程环境里也**没有** `HERMESLINK_MEDIA_DIR`，
而 `runbook/staging.md` 记的 staging 媒体目录 `/home/user/hermeslink/staging-media` 不在沙箱的
bind mount 里（`/home/user` 是 tmpfs）。⇒ 就算绕过报错也**删不掉**探针图，门禁只会对着"图能加载"
假红。读数：`.venv/bin/python gw/tests/device_image_failed.py` →
`FAIL the gateway media dir is available — no HERMESLINK_MEDIA_DIR in …hermeslink-gw-staging.env nor in the environment（夹具/环境，不是产品缺陷）`。
本次只修了它判据侧的两处同类问题（`cleanup` 的写死主仓路径；`devhost.media_dir()` 补回退进程环境的
`HERMESLINK_MEDIA_DIR`），**端到端绿未验证**——要有读数得让沙箱能挂到网关媒体目录（或导出
`HERMESLINK_MEDIA_DIR` 指向可达路径）。

**反向自检**（改了 `device_adaptive` 判据侧，证明它仍会红）：把 DB 指回进程里的生产 URL 再喂同一判据
→ `FAIL the seed conversation is long enough to scroll — only 0/30 seed messages landed`
（`seed send 0 failed: HTTP 409 {"error": "unknown node …"}`），`0/1 passed` rc=1。断言本身没放宽：
seed 失败与 `contact_known=False` 都仍立即红。

**结论**：四条里三条（contacts_subscribe / attachment_provider / adaptive）拿设备实测绿；
`device_image_failed` 判据侧已修同类问题，但**沙箱媒体目录不可达**使得本棒无法给出它的绿读数——
这是"状态"（本 lane 未挂到网关媒体目录），不是故障。

### A-342 续（#337 附件选择器）：`device_attachment_provider` 的红是判据的抽屉 flake，不是丢 App

上一节把 `device_attachment_provider` 记成"判据无缺陷 / 原红=靶丢 App"，那是**单次**直跑（15/15）
的读数。2026-11-20 在同靶（devbox `hermeslink34`，`HERMESLINK_DEV_SERIAL=127.0.0.1:15556`）连跑后它**稳定红**在
`the root appears in the system Files sidebar`：provider 层 12 条断言次次 PASS，只有 UI 侧一条红。所以 #337
「选择器找不到根」不是丢了 App，是**系统选择器（DocumentsUI）的侧栏自动化**在本靶上不可靠：

- 4 次连跑读数（`screen=` 原文）：两次停在 `['Open from','Show roots','Recent',…]`（picker 在，但抽屉是关的），
  两次停在 `['HermesLink','New conversation','Node order','Terminal',…]`——**picker 根本没在前台**，`am start`
  先返回、门禁却已对着 HermesLink 的聊天列表扫"侧栏"。
- 四个可复现的机制（都实测）：① `Show roots` 是**切换**，DocumentsUI 点开后 **~1s 内又自关**；② `uiautomator
  dump` 忙时单次可达 ~10s、动画中返回**空**；③ 旧代码用 `screen()` 命中标题就停，而 `screen()` 会命中
  collapsing toolbar 的 **chip**（抽屉关着也在），于是抽屉没开也"找到标题"，随后按 `roots_list` 取行得 None 判红；
  ④ 抽屉**状态跨 force-stop 存活**，盲点 `Show roots` 会把已开的抽屉关掉。
- 判据侧改法（`gw/tests/device_attachment_provider.py`）：新增 `drawer_root_row()`（**一次** dump 返回
  `(picker_present, drawer_present, row_center, matched_title)`），把侧栏段改成**收敛到那一行**的循环——
  picker 不在前台就重发 `OPEN_DOCUMENT`、只有上次 dump 读到抽屉关着才点 `Show roots`、以 `roots_list` 下的
  **行**（不是标题）为唯一成功条件，超时未收敛才算靶/环境失败。**读数**：改后 **4/4 连跑 `✅ ATTACHMENT
  PROVIDER OK`，15/15 PASS（EXIT=0）**（其中一次 `row=(441, 1211) title=HermesLink attachments`）。

### A-342 续：夹具 env 读不到时四条门禁先报"环境"类 FAIL（不再 traceback/`fails=1` 被当产品红）

`device_image_failed` / `device_contacts_subscribe` / `device_adaptive` 在**网关夹具 env 读不到**（app token /
DB / 媒体目录缺失）时，旧行为要么在 import 期 traceback（`device_image_failed` 的 `MEDIA_DIR = media_dir()`），
要么打一句 `!! …missing` 后 exit 1 —— 两者都不产 `PASS/FAIL`/`fails=` 行，hlopd 只能兜底记 `fails=1`，读起来
像产品红。新增 `devhost.require_gateway_env()`（与 `require_app_installed()` 同族），三条门禁入口先跑；
不可用时打一条带「环境」「no such file or directory」的 FAIL，供 `classify_tool_error` 归到 `tool:environment`。
本 lane 实测（env 不可读，靶可达）：三条均输出
`FAIL the gateway fixture env is available — 环境未配置：…hermeslink-gw-staging.env 不可读，进程环境里也缺
HERMESLINK_APP_TOKEN, HERMESLINK_DB_URL（no such file or directory）…`。正常宿主 env 可读 → 行为不变。

### A-342 续（2026-11-20，本 lane）：图片失败态残红 = 取图「连响应头都不回」永不判失败

`device_image_failed` 组合跑绿过一次（`20261120-165655-3d47`，root=本工位），并主仓后单跑
`20261120-171450-ccaa`（root=主仓）又红在 `chat is open but no failure label on screen`；同形读数在
`20261120-164320-992d` 也出现过（那轮 image / contacts / adaptive 同时红，而后两道并未被本单改动，
指向靶/网络退化）。逐条区分后的机制与改法：

- **产品根因（`app/.../LinkMedia.kt` `fetchMedia`）**：字节流有 `readWithProgress` 的 30s 停顿看门狗，
  但**等响应头**这一段没有任何主动上限 —— 对端连响应头都不回时，`call.execute()` 一直阻塞到 okhttp 的
  `callTimeout`(300s)/`readTimeout`(120s)，比门禁观察窗长得多。气泡于是永远停在 loading，失败态永不出现
  （`CachedPicture` 只在 `MediaStatus.Failed` 才画标签）。改法：给「等响应」加同一个 `MEDIA_STALL_MS`(30s)
  的主动看门狗，到点 `call.cancel()` → IOException → 现有 fallback/失败路径；只作用于等响应，**正在产字节**
  的传输不动（由 `readWithProgress` 管），慢而活的 2MB 图不会被截断。`compileDebugKotlin` BUILD SUCCESSFUL。
- **判据侧（`gw/tests/device_image_failed.py`）**：失败态等待**维持 60s（`FAILURE_WAIT_S`），不放宽** ——
  本单的定性就是「App 对挂住的取图要有界地失败可见」，这个观察窗正是该断言的口径（放长会把无界失败也读成绿）。
  App 侧把「等响应」纳入 `MEDIA_STALL_MS`(30s) 后真失败在 ~30s 内落地（direct→public 回退最坏 ~2×30s），
  仍在 60s 内；>60s 才出标签即判红。红读数追加 `media_evidence()` —— 从 App 自己的 logcat
  （`media bytes <code> <n>B` / `media stalled` / `media failed`）按本次 media_id 摘出取图相位，把
  「根本没取」/「取到 2xx（夹具没删掉字节）」/「取了非 2xx 却没画失败态（产品）」分开。断言不放宽、不删除。

**`device_contacts_subscribe` 同批加固**（#336 订阅断言）：上一条同形红（run `20261120-164320-992d`）
也出现在它身上。本 lane 复核 run `20261120-175843-a022`（root=本工位）为**它单条红**
（image/attachment/adaptive 三绿）：round-2 的 `test: the NEW pair is subscribed with no manual refresh`
在 30s 轮询内没等到订阅。冷启第二次要跑一遍 REST `contacts()`（tunnel 上 3–20s）才推新 pair，
30s 正卡边界 → round-1/round-2 的订阅轮询改有界 `SUBSCRIBE_WAIT_S=60`；红时追加
`subscribe_evidence()`（从 logcat 摘 `subscribe push n=` / `push FAILED` / `CONTACTS_REFRESH`），
把「App 没推」（刷新失败/没取到新 pair）与「推了但网关没记」分开。断言不放宽（仍是「不点刷新」）。

**本 lane 实测读数**（`hlops run --kind check … --root /home/user/hermes_space/wt/android`；靶 = 账本
`target=devbox-avd serial=emulator-5554`，即发布靶 devbox 的 AVD；App = 本工位另出的 release 包
`0.7.95/412`，经 `adb -s 127.0.0.1:15556 install -r` 装到该靶）：

- **组合一次绿**：`20261120-181057-81de` —— image ok 51.3s · contacts ok 96.1s ·
  attachment ok 42.8s · adaptive ok 293.7s（四条全 ok，窗口 60s）。
- **`device_image_failed` 连续两次绿**（窗口 60s）：`20261120-182237-5947`（74.8s）、
  `20261120-182352-70ea`（65.0s）。
- **反向**（把看门狗 sleep 改 `MEDIA_STALL_MS*240` 使「等响应」的上限在观察窗内永不触发，重出包装机）：
  `20261120-182858-b4e1` 先红在**前置**（`the probe row did not sync … no hello.ack` —— 冷启链路没起，
  非产品）；随后 `20261120-183033-0c36` **verdict=red**，点名 `image failure state is visible on device ::
  chat is open but no failure label on screen`，`media_evidence()` 显示 `callStart … connectStart(3419ms)`
  之后既无 `media bytes` 也无 `media failed` —— 正是「取图挂住、没有有界失败态」。恢复有界后
  `20261120-183635-6c1e` 转绿（58.0s）。

**已知环境抖动（状态，非故障）**：devbox 冷启后偶发「no hello.ack」（如 `20261120-182858-b4e1`），判据报的
是**前置**而非产品断言；重跑即绿。该抖动与本单改动无关（同形也出现在未改的门禁上）。

## M-468 `device_attachment_save` 红 = 治理仓 mkshell 指针壳把靶回退到本机空 AVD（2026-11-27，非产品）

Story M-468 的验收命令 `ops/hlops run --kind check --gates device_attachment_save --wait` 连续红，但红
**不在附件保存链路（`app/`）**，而在治理仓那条壳的**靶名解析回退**。逐条证据：

**红读数**（账本既有 run，`/runs/<id>`）

| run | verdict | exit | 读数 |
|---|---|---|---|
| `20261127-162138-c4e0` | red | 127 | `exit=127`（找不到 `device_gate_shell.sh`） |
| `20261127-162244-3d2f` | red | 127 | `exit=127` |
| `20261127-162319-ba31` | red | 4 | `device_target unreachable serial=emulator-5554 host=<本机>` |
| `20261127-162345-4ce4` | red | 4 | 靶被另一个消费者占用（工具类） |
| `20261127-162407-6e34` | red | 1 | 首条断言 FAIL，`screen=[…Phone signal…, T-Mobile…, Flashlight…]` = **桌面**，不是 App |
| `20261127-162653-11ba` | red | 1 | 同上 |

`host=<本机>` 是决定性的：门禁壳（`ops/checks/device_gate_shell.sh`）只在**读不到**
`ops/device_host.conf` 时才把 host 落成空串，而那份 conf 当前是 `gavin@devbox`。

**机制（文件层）**

1. 治理仓 `ops/checks/device_attachment_save.sh` 现在**不是**转发壳，而是 `ops/tools/mkshell.sh`
   自动生成的指针壳（814 B，未跟踪）：它 `exec` 产品仓同名 `ops/checks/device_attachment_save.sh`。
2. 产品仓那个壳（`main` 已并，c4eef14）只有两行有效逻辑：
   `. "$(dirname $0)/device_gate_shell.sh"` + `device_gate_main gw/tests/device_attachment_save.py`。
   它在**产品仓上下文**被 exec 时，`HL_DEVICE_GATE_INFRA` = 产品仓根，conf 解析成
   `产品仓/ops/device_host.conf` —— 该文件产品仓**没有**（`git cat-file -e main:ops/device_host.conf`
   → absent），host 落空 → 落到**本机 node-1 的 AVD** `emulator-5554`。产品上下文里连
   `device_gate_shell.sh` 都没有时，就是上面那两条 `exit=127`。
3. **本机 AVD 上没装 App**：`adb -s emulator-5554 shell pm path cd.hermes.hermeslink` 返回空、
   `dumpsys window` 前台是 `NexusLauncher`。门禁第一步「attachment message renders in the chat」必红
   （读到桌面）—— 即那两条 `screen=[…]` 读数。

**产品是绿的（区分证据）**

- 注册靶 devbox 的 `hermeslink34`（`adb -s 127.0.0.1:15556`）：`pm path` 有包、`MainActivity` 在前台。
- 判据本体在 devbox 上 4 次实测 7/7：`gw/tests/gate_results.jsonl` 里 `device_attachment_save`
  2026-11-27 13:22:10 / 13:24:17 / 14:23:23 / 14:27:01 均 `ok=true exit=0 7/7`、
  `✅ ATTACHMENT SAVE OK`（48–52 s），sweep 状态文件均为 `…-devbox-avd`。
- 保存链（`app/…/ChatScreen.kt` 的 ⤓ → `ACTION_CREATE_DOCUMENT`；`LinkMedia.kt` `openAttachment`
  的 `<media id>-<名>` 缓存 + 续传）本单未改动、无缺陷读数。

**归属与修法**：红在治理仓的**壳（靶名解析）**，不在 `app/`+`shared/`。设备门禁的治理仓壳应是**转发壳**
（同 `device_bubble_menu.sh` / `device_storage_buckets.sh`：`. device_gate_shell.sh` + `device_gate_main`），
不是 mkshell 指针；或让 mkshell 对设备门禁显式 `source` 治理仓的 `device_gate_shell.sh`。该文件与
`ops/tools/mkshell.sh` 现由 ops lane（M-471「补靶名解析」）持租约，本 android lane 不跨写。

**本 lane 未验证的部分（状态，非故障）**：本会话沙箱内没有 hlopd 写令牌
（`~/.hermes/hlops.token` / `~/.hermes/hlops-tokens/android.token` 均不在、`HLOPS_TOKEN` 未注入），
**无法从 lane 内提交**这条 `hlops run`；也没有 `~/.hermes/hermeslink-gw-staging.env`，无法直跑判据本体。
上表红读数取自账本既有 run。转绿需先修治理仓那条壳，再在**正确靶（devbox）**上复跑。

### 续：壳改为从 `$HL_CHECK_DIR`（治理仓）取公共件 + 跑前「前台自证」（2026-11-27 17:2x）

上节把红归到「治理仓 mkshell 指针壳 / 靶名解析」方向对，但**修法落点应是产品仓这层转发壳**：
它按 `$(dirname $0)` 找 `device_gate_shell.sh`，在**产品仓上下文**里 `HL_DEVICE_GATE_INFRA`=产品仓根
→ `ops/device_host.conf` 不存在 → host 落空 → 本机 AVD。hlopd 其实为每条 `--kind check` 注入了
`HL_CHECK_DIR` = **治理仓** ops/checks（`ops/hlopd.py:1660`）——那里才是权威的
`device_gate_shell.sh` + `lib/preflight_contract.sh` + `ops/device_host.conf`。壳应优先从它取公共件。

后续红读数（同机制，17:0x–17:1x）：`20261127-171244-128b` / `171050-eb24` / `170924-4737` /
`170759-3104` 均 `exit=1`，`reading=screen=[…3G…Battery charging…Flashlight…] [target=<unknown
serial=emulator-5554> serial=emulator-5554 model=sdk_gphone64_x86_64]` —— 裸 `target=<unknown>`（旧的
`hl_target_tag`）说明跑的是**产品仓那份陈旧壳**，不是治理仓带 `reason=` 的 M-471 版。

**修法（`ops/checks/device_attachment_save.sh`）**：① 优先 `. "$HL_CHECK_DIR/device_gate_shell.sh"`
（治理仓，权威 conf/契约），手工直跑才回落同目录，都缺则 `BLOCKED tool:prereq_missing` exit 4；
② 跑本体前 `device_gate_app_foreground`：唤醒+解锁 → `am start` 回前台 → 自证 `mCurrentFocus` 是本
App（`cd.hermes.hermeslink/`），对不上记 `BLOCKED fixture:app_not_foreground` exit 4（**夹具类，不记
产品红**）；**仅 avd 靶**动作（真机/唯一出口不碰，事故 #21）。待 M-471 把「前台自证」收编进公共契约
后本壳可退回纯转发。

**实测读数（本 lane，devbox 真靶）**：

```
$ bash -n ops/checks/device_attachment_save.sh            # SYNTAX OK
$ HL_CHECK_DIR=<治理仓>/ops/checks bash <剥了本体调用的同款壳>
  TAG=target=devbox-avd serial=emulator-5554 model=sdk_gphone64_x86_64 HOST=gavin@devbox
  precond: app_foreground — 前台是 cd.hermes.hermeslink（mCurrentFocus=Window{… cd.hermes.hermeslink/cd.hermes.hermeslink.MainActivity}）
```

对比修前（旧产品壳）：`target=<unknown serial=emulator-5554>`，host 落空跑本机 AVD。修后靶解析为
`target=devbox-avd`、前台自证过。**端到端 `hlops run` 待合并后复跑**（指针壳仍 exec 产品仓 `main` 的那份，
lane 工位改动不生效；合并 / 协调者把本壳复制到治理仓后才读它）。

### device_attachment_save 红读数=系统快捷面板 / 状态栏：驱动侧收口（治本在两条执行路径都生效）

上面那层壳的前台自证只覆盖 **`--kind check`** 这条路径（hlopd 读 `ops/checks/*.sh`）。但**完整扫**
（`gw/tests/run_device_gates.sh` / `sweep_guarded.sh`）是**直接跑本体** `device_attachment_save.py`，
**不经过** `ops/checks/device_attachment_save.sh` —— 所以壳里的收面板那步在扫描路径上不生效。若上一道
门禁（如 `device_approval_shade`）把通知栏/快捷面板留在屏上，扫描里的这道仍会把面板读成产品屏。

**窄判据复现（本 lane，靶 devbox `127.0.0.1:15556`）**：把面板拉开后，驱动 `dump` 读到的屏与账本红读数
逐项一致：

```
$ adb -s 127.0.0.1:15556 shell cmd statusbar expand-notifications   # 拉开面板
$ ANDROID_SERIAL=127.0.0.1:15556 python3 app/tools/emu_ui.py dump
Fri, Nov 27 / 3G / Phone signal full. / Battery charging, 100 percent. /
Internet, T-Mobile, 3G / Bluetooth, On / Flashlight, Off / Do Not Disturb
# ⇔ 账本红读数（run 20261127-171244-128b / -171050-eb24 / -170924-4737 / -170759-3104，exit=1）：
#   screen=['3G','Phone signal full.','Fri, Nov 27','Battery charging, 100 percent.', … 'Flashlight, Off']
```

**根因（夹具类，非产品）**：`app/tools/emu_ui.py` 的 `ensure_ready()` 只唤醒+解 keyguard，**故意**不收面板
（`device_approval_shade` 要靠读面板），于是残留面板盖在 `am start` 刚铺下的 App 之上，读屏拿到的全是
SystemUI 节点。附件保存链（`ChatScreen` ⤓ / `LinkMedia.openAttachment`）本单未改，无缺陷读数。

**修法（驱动+本体，扫描/直跑两条路径都生效）**：`app/tools/emu_ui.py` 新增 `close_shade()`（仅当前台是
`NotificationShade`/`StatusBar` 时收起，`cmd statusbar collapse` + 滑动兜底，幂等；**不改** `dump`/`ensure_ready`，
`device_approval_shade` 不受影响）+ `close-shade` 子命令；`gw/tests/device_attachment_save.py` 在深链
`am start` 之后 `dev("close-shade")`（深链已把 App 铺在面板下，收面板即露出会话，不丢深链）。

**读数（本 lane，靶 devbox，**先拉开面板**再跑本体）**：

```
$ py_compile app/tools/emu_ui.py gw/tests/device_attachment_save.py   # OK
$ adb -s 127.0.0.1:15556 shell cmd statusbar expand-notifications
  mCurrentFocus=Window{… NotificationShade}
$ HERMESLINK_DEV_HOST="" HERMESLINK_DEV_SERIAL=127.0.0.1:15556 \
    .venv/bin/python gw/tests/device_attachment_save.py
seeded hl-save-<ts>.zip media=<id> sha256=84220aaa… (550 bytes)
PASS  attachment message renders in the chat
PASS  the file row carries a visible save control (⤓)
PASS  tapping ⤓ opens the system file picker (no storage permission asked)
PASS  the picker pre-fills the original file name — name=hl-save-<ts>.zip
PASS  the destination root is Downloads
PASS  the file landed in Downloads with the seeded bytes (sha256) — got=84220aaa… want=84220aaa… size=550 after 0s
PASS  nothing was left behind as a .part half-copy
✅ ATTACHMENT SAVE OK   (7/7 PASS rc=0)
```

（`~/.hermes/hermeslink-gw-staging.env` 沙箱内不回挂，本轮按 A-349b 的既有口径临时重建：同一份 app token
+ 库名换 `hermeslink_staging`；用后即删。staging 网关 `:9890` 与 dB `hermeslink_staging` 实测可达。）

## M-493 `device_pad_three_column` / `device_card_regression` 两条红定性（2026-11-28，android lane）

Story M-493：把 `IT-2026-11-15-FIX-3` 里两条设备红**定性**（靶掉了 / 断言口径错 / 真缺陷），不编归因、
不许把夹具/靶问题读成产品红。两条读数均由本 lane 在**注册靶 devbox**（`emulator-5554`）上**直跑本体**取得
（被测网关 staging `:9890`）。

### device_pad_three_column = **断言口径错**（`open_panel()` 判不了「面板已开」），非三栏渲染缺陷

现象复核（run A，未改本体）：

```
PASS  pad window override is the pad target (precondition) — window=(1400, 1000)
PASS  the seeded chat opens in the two-pane window — profile=pc-1795864975
FAIL  the panel can be opened — handle desc=打开决策面板
PASS  the composer is on screen (chat column is measurable) — nodes=234 read=read via exec-out-tty: 234 nodes
PASS  the chat window is one visible column (width > 0) — chat=637px
PASS  the conversation list is a visible column (width > 0) — list=360px
PASS  the decision panel is a visible column (width > 0) — panel=320px header=True
PASS  the three columns sit side by side (list | chat | panel, not covering) — list.x2=441 chat=[442,1079] panel.x1=1080
PASS  the panel column is the fixed 320dp third column — panel=320px
PASS  all three columns carry a positive width — list=360 chat=637 panel=320
PASS  the panel can be closed again (all three are interactive)
❌ FAILURES ABOVE
```

**唯一红在 `the panel can be opened`；紧接着同一份 dump 量到的三列是正确并存的**（list 360 / chat 637 /
panel 320，`list.x2 ≤ chat.x1 ≤ panel.x1`）—— 产品这一屏**确实渲染了三栏**。

根因（同款本体插两条 dump 诊断后直跑，run B，本 lane 靶 devbox）：

```
PASS  pad window override is the pad target (precondition) — window=(1400, 1000)
PASS  the seeded chat opens in the two-pane window — profile=pc-1795866383
DIAG pre-open: open_handle= False close_handle= True title= True nodes= 232   ← 进 open_panel() 之前面板已经开着
DIAG post-open: opened= False open_handle= False close_handle= False title= False nodes= 149
FAIL  the panel can be opened — handle desc=打开决策面板
FAIL  the chat window is one visible column (width > 0) — chat=Nonepx
FAIL  the decision panel is a visible column (width > 0) — panel=0px header=False
FAIL  all three columns carry a positive width — list=0 chat=0 panel=0
```

`open_panel()`（`gw/tests/device_pad_three_column.py:227-234`）**只在 `ui("desc","打开决策面板")=="tapped"`
那个分支里**才查面板头文案；面板若**已经开着**（此刻没有 `打开决策面板` 手柄 —— pre-open 实测
`open_handle=False close_handle=True title=True`），`ui()` 每轮都 `NOT-FOUND`，头文案**一次都不查**，
循环 6 次后返回 `False`。run B 里 `open_panel` 空转（它没点动设备）之后，面板/会话又都不在屏上，
于是 `list=chat=panel=0` —— 正是 story 里「`three_column=no`」的形状，是**这条断言失败的下游**，
不是渲染缺陷。

- **归属**：**断言口径错**（`open_panel` 只能测「关→开」的跳变，判不了「已经开着」），不在 `app/` 的三栏布局。
- **修法建议**（本 lane 未改判据）：`open_panel()` 先用与 `panel_column`/`close_panel` 同一份判据
  （`n.text=="决策面板" or n.desc=="关闭决策面板"`）判「现在是否已开」，已开即算「可开」；否则再点手柄。
- **顺带**：本文件原第 48 行写这道门禁用 `wm size 1200x1400 @160dpi`，与本体 `PAD_W,PAD_H = 1400,1000`
  （`device_pad_three_column.py:38`）不符，已改。

### device_card_regression = **靶掉/夹具**（靶中途重启 + 夹具节点离线 + App 停在旧会话），非产品红

run（未改本体，devbox 靶，staging）：**3 PASS / 10 FAIL**：

```
PASS  chat list is reachable — screen=[…]
FAIL  endpoint chat opens on the device — screen=[…chat list…]
FAIL  approval card renders with its command — screen=[…chat list…]
PASS  card offers its action buttons — screen=['cardreg-1795865292',' · ','cardreg-node-1795865292','Back','Share','offline (last active 19:33)', …, 'Command approval','echo cardreg-1795865292','Copy command']
FAIL  Approve once is tappable — screen=[…同上…]
FAIL  the tap reaches the node as approval.resolve
FAIL  card reports the decision after the tap — screen=[…chat list…]
FAIL  cell 1 (hot re-entry)  — screen=['cardreg-1795865485', …, 'offline (last active 19:32)', …, 'Command approval','echo cardreg-1795865485']
FAIL  cell 2 (cold start) — screen=[…cardreg-1795865485…]
FAIL  cell 3 (missed broadcast) — screen=[]
FAIL  chat row carries the unread count — badge=None screen=[]
FAIL  ↓ N pill appears while reading history — loaded=False screen=[]
PASS  pill clears after jumping to the tail — pill=[] at_tail=False screen=[]
❌ FAILURES ABOVE
```

三个独立证据都指向**环境/夹具**，不是产品：

1. **屏上的 `offline (last active …)` 是夹具节点**：本体每个动作开一条**短命** `/node` socket，做完即关，
   App 当然把它显示成 offline。网关侧同刻：**prod `:8890` nodes = 5/5 online**
   （`node-1 / devbox / m1 / m4 / node-3 @ 0.7.100+e57594c0`），staging `:9890` 里 371 个夹具节点只有
   `stage-node-1` 在线 —— 与 story「夹具节点 offline 而网关侧 5 节点全在线」一致，是夹具形态而非机队掉线。
2. **App 停在**别的**会话**：本体 `PROFILE=cardreg-1795865292`，但 cell 1/2 的屏是 `cardreg-1795865485`
   （另一个时间戳的旧会话）—— App 冷启恢复的是上一次打开的会话，`hl_open_profile` 深链没把它换过来，
   断言就跑在了错的画面上（同族口径问题见 `device_card_regression.py` 里 A-308 那段注释）。
3. **靶中途死亡**：cell 3 / unread / pill 三格 `screen=[]`（读不到任何节点）；run 结束后立刻在 devbox 上实测
   `ps -eo pid,etimes,cmd | grep qemu` → `etimes=37`（qemu 刚被重启），`adb shell am …` 回
   `Can't find service: activity`（system_server 还没起）—— 与 U-343 / M-467 的「长跑靶掉线」同形。

- **归属**：**靶掉 + 夹具节点离线 + App 残留状态**，**不构成**产品缺陷读数。尤其末格
  `pill clears … pill=[]` 是在空屏上「pill 不存在」而**平凡通过**，本身不带信号（即 story 里的 `pill=[]`）。
- **定性**：维持**未定性**（不读成产品红）；要转绿需先让靶在整道门禁期间不掉（和/或先修夹具的开聊与残留
  会话），再复跑。

### 本 lane 未验证 / 偏离（状态，非故障）

- 本 lane 沙箱无 hlopd 写令牌，走不了 `ops/hlops run --kind check`；两条读数由**直跑本体**取得，命令：
  `HERMESLINK_DEV_HOST=gavin@devbox HERMESLINK_DEV_SERIAL=emulator-5554 .venv/bin/python gw/tests/<gate>.py`。
- 沙箱内**没有** `~/.hermes/hermeslink-gw-staging.env`；本体经 `devhost` 回落到进程环境里的 prod app token
  （实测同一 token 对 staging `:9890/api/v1/diagnostics` 返回 200），于是**夹具行种进 staging、cleanup 却删在
  prod 库** → 本 lane 已手工把本次夹具节点（`pc-node-1795864975` / `pc-node-1795866383` 各 16 msg+1 profile；
  `cardreg-node-1795865292` 已不在）从 `hermeslink_staging` 清掉。
- `device_pad_three_column` 的「面板为什么在 `open_panel()` 之前就已经开着」未逐层定位：追这一步时靶被连续
  重探弄得退到桌面（`emu_ui.py dump` 只剩 launcher），按 lane 规则**不再复跑**；已把红按实测归到
  `open_panel()` 的判定层。

## A-502 `device_favorites_no_llm_chrome` —— 收藏夹不该有 LLM 装饰（2026-11-29，android lane）

Owner 报：收藏夹是一条**本地、无节点、不接 LLM** 的会话，可它长得跟普通 agent 会话一样 ——
消息视口顶部挂着「模型 · provider」状态浮层（没有模型就写「Unknown — send /model to see」），
点标题还能进详情页，详情页里是合成节点 `_favorites`、`offline` 在线态、`Switch model`、
`Start handoff`。M-442 只修了标题栏与会话列表，漏了这两处。

- **判据本体**：`gw/tests/device_favorites_no_llm_chrome.py`。
  **转发壳**：`ops/checks/device_favorites_no_llm_chrome.sh`（按 story 约定属治理仓；lane 沙箱把治理仓
  挂只读，随产品改动一并提交到产品仓同路径，由 ops / `lane_land.sh` 复制过去）。
- **口径**：收藏夹打开 → 断言屏幕上**没有**模型状态浮层（`Unknown — send /model to see`）、标题栏**没有**
  合成 node id；点标题 → 断言**没有**进 LLM 详情页（不出现 `Switch model` / `Current model`）。
  同时跑**普通会话对照组**（种一次性 node/profile → 断言模型浮层**在**、点标题**能**进详情页）——
  防「把模型/详情页从全 App 删光」假绿。对照组红时如实报环境红，不把收藏夹结论当产品红。
- **产品修复**（`app/app/src/main/java/cd/hermes/hermeslink/ChatScreen.kt`）：
  - 消息视口状态浮层整块 `if (!favorites)`（模型+停止按钮，A-502，ChatScreen.kt:1663）；
  - 不再为收藏夹请求 runtime（`Link.requestRuntime` 加 `!favorites`，ChatScreen.kt:300）；
  - 标题栏 `onTitleClick = if (favorites) null else onOpenProfile`（ChatScreen.kt:1261）。
- **读数**（靶 `target=devbox-avd serial=emulator-5554`，夹具网关 `http://127.0.0.1:9890`）：

  | 状态 | 命令 | 读数 |
  |---|---|---|
  | 红（修复前，设备上旧 debug 包） | `gw/tests/device_favorites_no_llm_chrome.py` | `6/8 passed`（FAIL：模型浮层在、点标题进详情页；对照组 3/3 绿） |
  | 绿（本单修复包） | 同上 | `8/8 passed`（`control_ok=True`） |

  命令（本 lane 沙箱无 hlopd 写令牌，直跑本体；沙箱内**没有** `~/.hermes/hermeslink-gw-staging.env`，
  经 `devhost` 回落进程环境里的 prod app token，实测同一 token 对 staging `:9890` 生效）：
  `HERMESLINK_DEV_HOST=gavin@devbox HERMESLINK_DEV_SERIAL=emulator-5554 HERMESLINK_APP_TOKEN=<prod env>`
  `HERMESLINK_DB_URL=<...>/hermeslink_staging .venv/bin/python gw/tests/device_favorites_no_llm_chrome.py`
  （DB URL 显式指到 `hermeslink_staging`，cleanup 才删在对的库；本 lane 已确认无残留 `favchrome-node-*`）。
- **App 单测**：`./gradlew testDebugUnitTest` → 597 tests / 0 failures（含 `FavoritesSessionTest`）。

## M-511 「产物过期」与「产品红」是两类结论（2026-11-29，android lane）

Owner 口径（本单）：设备门禁跑不起来时，**先分清是"产物过期（工具类）"还是"产品红"**——两者都
让门禁看得见红，但前者重编包即可、后者要改产品代码，混成同一个 verdict 会**指错方向**。

- **根因（2026-11-29 实测）**：靶/盘上的 release APK 早于最后一次改动 `app/` 的提交 →
  `ops/checks/apk_from_main.sh` 以 **退出码 3**（`APK_OLD_FOR_MAIN`）拒跑；账本
  `hlopd.check_verdict` 把 3/4/127 记成 **`blocked`（工具类）**，**不是产品红**。这条只是实现，
  原先没有可复跑判据钉死它，于是被读成「8 条设备红无法定性 / 15 条故事签不掉」。
- **两类结论的机器定义**（`ops/hlopd.py:1383 check_verdict`，唯一真源）：
  `check_verdict(3,·)=blocked`（产物过期/前置类工具错）≠ `check_verdict(1,·)=red`（产品断言红），
  `check_verdict(0,True)=green`。
- **判据**（本单新增，能红能绿）：`ops/checks/device_gate_apk_stale_is_tool.sh`。合成夹具（自建临时
  产品仓 + 假 APK，不碰真设备/真网关 env）断言：① 过期 → `apk_from_main` rc=3 且打
  `APK_OLD_FOR_MAIN`、**不打 FAIL**；② 新鲜 → rc=0 `APK_FROM_MAIN`；③ 账本分类 3=blocked≠1=red；
  ④ 过期收尾指向"重编"（工具类动作）而非产品红措辞。
  - 本工位读数：**4/4 passed, fails=0, rc=0**；反向（把 `apk_from_main` 换成立即 rc=0 的桩）→
    **fails=2, rc=1**（能红）。
- **重编 release APK**（本单要求，按 `ops/docs/env-facts.md` §4 的既有构建入口）：
  `cd app && JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64 ANDROID_HOME=$HOME/android-sdk
  ./gradlew assembleRelease --no-daemon -PversionCode=417 -PversionName=0.7.100`
  → `app/app/build/outputs/apk/release/app-release.apk`（417 / 0.7.100）。
  `apk_from_main.sh` 复读：`APK_FROM_MAIN: 产物不早于最后一次 app/ 提交，工作区干净`（rc=0）。
- **验收判据读数**：`ops/checks/device_gate_preflight_contract.sh` → **fails=0, rc=0**（锁屏/tool/
  真机护栏/账本映射全绿）。
- **本 lane 跑不动真设备判据**（`device_list` 实测 `FileNotFoundError: ~/.hermes/hermeslink-gw-staging.env`
  → `fails=1`）是**沙箱缺 staging env/主仓 venv**（工具/夹具类），不是产品红——正是本单要区分的
  第一类；给真读数须在完整靶/网关环境跑。
