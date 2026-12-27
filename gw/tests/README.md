# gw/tests —— 设备门禁本体：在 lane 沙箱里怎么跑 + 夹具的两类坑

这份文件只回答两件让 lane 反复白跑的事：**怎么在 lane 沙箱里真跑一条设备判据**，
以及**写/清设备侧文件的夹具为什么"时红时绿"**。两条都来自 2026-11-29（A-503）的现场读数。

## 1. 在 lane 沙箱里跑一条设备判据（staging env 恢复手法）

**现象（#656）**：lane 沙箱把 `$HOME` 挂成 tmpfs、只**按文件**回挂少数几个（见 bwrap 的
`--ro-bind-try …/hermeslink-gw.env`），**`~/.hermes/hermeslink-gw-staging.env` 不回挂**。
而 `gw/tests` 的夹具默认打 staging（`devhost.STAGING_DEFAULT` = `http://127.0.0.1:9890`），
读不到那个文件时 `devhost.gw_env_file()` 指向一个不存在的路径 —— 十几道判据在"夹具还没建起来"
就崩，**看起来像产品红**。恢复手法原先只在会话里口口相传，现落在这里：**source 已回挂的 prod env，
再把 DB 名换成 staging、base 指到 9890**（网关本体照常跑在 :9890，不用起第二个）。

```bash
cd <你的工位>                       # 例：/home/user/hermes_space/wt/gw-plugin
set -a; . ~/.hermes/hermeslink-gw.env; set +a     # 已回挂的 prod env（值不打印）

# staging 覆盖：同 host/端口，只换库名 + base；靶 host/serial **从 ops/device_host.conf 解析**
export HERMESLINK_DB_URL="${HERMESLINK_DB_URL%/*}/hermeslink_staging"
export HERMESLINK_GW_BASE=http://127.0.0.1:9890
# 靶：只用 ssh 别名（m1 / devbox …），别手拼 user@ip（见 ops/docs/env-facts.md §1）
export HERMESLINK_DEV_HOST=gavin@devbox   # 当前 ops/device_host.conf 第一条
export HERMESLINK_DEV_SERIAL=emulator-5554

# 夹具本体：devhost/ui_dump 在 gw/tests 里，解释器用被测树的 venv
PYTHONPATH=gw/tests .venv/bin/python gw/tests/<gate>.py
```

- **首选入口仍是 `ops/hlops run`**（`--kind check`）——它由 hlopd 在沙箱**外**起子进程，
  那边 `~/.hermes/hermeslink-gw-staging.env` 是齐的，不用这套覆盖。上面这套只在**沙箱内直跑**、
  排障、或想立刻看逐条 `PASS/FAIL`（hlopd 落账只给最后一条 detail，看不全）时用。
- 真跑前确认靶上装的是对的包（`devhost.require_app_installed`），换靶要重新 prepare。
- **别把值打进日志**：只引文件，不 `cat`/`echo $HERMESLINK_*`（W-298 / 事故 #36）。

## 2. 夹具缺陷那一类：设备侧命令被**宿主机** shell 先吃掉了（A-503）

**根因（不是"某一处写错"）**：门禁不经手设备 —— `devhost.shell(cmd)` 先在本机 `bash -c` 或
`ssh <别名> …` 上跑，**只有里面的 `adb shell` 才把命令交给设备**。所以 `cmd` 里没加引号的
`*` / `|` / `;` / `>` 会被**宿主机** shell 先展开/解释：

- 靶宿主 devbox/m1 的登录 shell 是 **zsh**，默认 `nomatch`：`rm -rf /data/data/…/*` 里的 `*` 在
  宿主上匹配不到（`/data/data` 只在设备里存在）→ **整条命令中止**（`zsh: no matches found`）。
- `devhost.shell()` 只留 stdout，把宿主的报错丢了 → rm 静默 no-op，目录没清干净 →
  下一条断言把"上一轮的残留"读成**产品缺陷**。实测：`device_storage_buckets` 的
  "starts empty" 读到 `files=3 du=634880B`（真红读数）。

**为什么"时红时绿"**：宿主 glob 匹配与否、`adb root` 重启 adbd 期间命令是否被丢，都跟
本轮/上一轮的设备状态有关 —— 同码不同绿红，lane 拿不到可复现的绿。

**唯一正确姿势**：让**设备**去展开，而不是宿主 —— 把整条设备命令交给 `devhost.device_cmd`：

```python
devhost.shell(devhost.device_cmd("rm -rf /data/data/<pkg>/cache/attachments/*"))
#       └ adb shell '…'   ← shlex.quote 成宿主的**一个词**，宿主不展开，设备 sh 才展开
```

**共用工具（都在 `devhost.py`，别各写一份）**：

| 函数 | 保证 |
|---|---|
| `devhost.device_cmd(argv)` | 一条设备命令按宿主机"一个词"传过去（设备侧才展开 `*` / 管道） |
| `devhost.adb_root()` | `adb root` 后按身份（`adb shell id -u`==0）**等到** adbd 真的起来了，不是发完就算 |
| `devhost.file_count(dir)` | 数目录里的**文件数**（空目录 `du -sk` 也有 8 KiB，别拿它判"空"） |
| `devhost.clear_dir(dir)` | 等 root → `rm`（设备侧 glob）→ **数到 0 才算清干净**；非 0 = 夹具/环境故障，不是产品红 |

**同类的两副面孔**（都收口到上面的工具）：

1. **fire-and-forget 清理**：`adb root` + 固定 `time.sleep(1.5)` + 清理命令，发完不校验 ——
   命令在 adbd 重启窗口里被丢就静默不生效。
2. **未引号的设备侧路径/glob**：宿主 shell 先吃（本节主症状）。

**已经按这一类收口的判据**（一次清干净，别再重踩）：
`device_storage_buckets`、`device_storage_cleanup`、`device_attachment_provider`、
`device_attachment_save`、`device_notification_quiet`。

**新增设备夹具时**：凡是写/清 `/data/data/<pkg>/…` 的，一律走 `adb_root()` + `clear_dir()`；
凡是自己拼 `adb shell … | ; * >` 的，一律走 `device_cmd()`。宿主 shell 是什么（bash/zsh）
不该再影响读数。

## 3. 自证读数（A-503，2026-11-29）

修前红读数：直跑拿到 `FAIL the attachment cache starts empty — files=3 du=634880B`
（旧 `clear_attach_dir` 的 `rm -rf <dir>/*` 被 devbox 宿主 zsh 的 `nomatch` 吃掉，rm 没跑）。
修后两条判据**各连续两轮绿**（`ops/hlops run --kind check … --dev-pool 1 --wait`，
`target=devbox-avd serial=emulator-5554`）：

| run id | 判据 | 读数 |
|---|---|---|
| `20261129-002848-0333` | device_storage_buckets + gates_can_fail | `row=204800B dir=217088B` / `判据 197 条` |
| `20261129-002940-e84d` | device_storage_buckets | `row=204800B dir=217088B` |
| `20261129-003025-a08c` | device_storage_cleanup | `1468006 → 1468006` |
| `20261129-003140-4b9c` | device_storage_cleanup | `1468006 → 1468006` |
