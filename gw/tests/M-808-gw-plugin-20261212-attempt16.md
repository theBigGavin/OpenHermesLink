# M-808 gw-plugin attempt16 读数（oc-lane，token-present）

工位：`/home/user/hermes_space/wt/gw-plugin-2`（分支 `lane/gw-plugin`）
结论：§1/§2 已满足；§3 窄判据 **BLOCKED**（网关未重载 + 设备单消费者）。

## §1 与 main 同源（rc=0）
- `git merge-base main lane/gw-plugin` → `919cae48ca13f864b0b78ee602702cbee5296e67` **rc=0**
- `lane/gw-plugin = fbd70459e89360879d4969744faa6df3d6df5659` = `919cae4` + 1（docs）
- `git rev-list --count main..lane/gw-plugin` = **1**（同源，不再 rc=3）
- `main = 919cae48ca13f864b0b78ee602702cbee5296e67`

## §2 prose_ask 依赖链在树
- `git ls-tree HEAD gw/hermeslink_gateway/prose_ask.py` → `100644 blob b55205bbcda564eea1ffc5ee0ca7607cb20186b2`
- `git show HEAD:gw/hermeslink_gateway/app.py` 第 61 行 = `from . import prose_ask`
- 产品修复在树：`app.py:267 MAX_WS_MSG`（8MiB），用在 `:3918/:4587/:4772`；并集 `apply_subscription_frame`（`:134`，用在 `:3979`）

## §3 窄判据（唯一验收口径）— BLOCKED
- run `20261212-093503-99cf`（`--kind check --gates gateway_runs_current_code --wait`）→ **red**：
  「网关跑的是**旧代码**：进程启于 2026-12-03 17:30:05，而网关运行时路径（gw/hermeslink_gateway gw/run.py）在 2026-12-12 08:53:14 之后还改过」
- run `20261212-093526-74a1`（`--kind check --gates service_freshness --wait`）→ **red** `fails=3`
  （常驻网关族两单元均早于 12-12 08:53 的代码；`ops/state/release-20261212-0020.log:66-67` 记录 prod 启于 12-03 17:30、staging 启于 12-04 05:22，其后无重载记录）
- run（`--kind check --gates device_approval_shade --wait`）→ **409 `device_run_serialized`**：
  「已有整轮扫 run 在跑（20261212-092622-7945）——设备是单消费者资源」。状态，非故障。
- 期望值：`gate=device_approval_shade` 绿；实测：跑不到（设备被占）且即便跑到也必红（网关是旧进程）。
  修点（并集投递 + `MAX_WS_MSG` 8MiB）已在 main（#2090934 重植），但**跑着的网关是 12-03/12-04 的旧代码**，
  重载属发版链（`ops/checks/resident_units.tsv` 里 `hermeslink-gw(.service)`/`hermeslink-gw-staging.service` 的 action=restart，M-834）。
  lane 铁律禁重启服务 ⇒ 本 lane 无法把该判据跑绿。

## 环境修复（非产品改动，无产品文件变更）
- 工位 `.git` 链接原指向不存在的 `.../.git/worktrees/gw-plugin-2`（git 报 "not a git repository"）；
  重指到既有元数据 `.../.git/worktrees/gw-plugin`，并把其 `gitdir` 反向指回本工位。git 恢复。
- 工作树原为**重植前的旧快照**（`app.py` 无 `MAX_WS_MSG`、缺 `prose_ask.py`、判据壳是 lane 改过的观测版）
  ⇒ `git reset --hard HEAD` 归位到 `919cae4`。

BLOCKED: device_approval_shade 需网关重载（gateway_runs_current_code red：进程 12-03 17:30 vs 代码 12-12 08:53，重载面 M-834/发版链）＋设备单消费者（409，扫 20261212-092622-7945 持唯一靶）；两者均在本 lane 边界外。

Gate: device_approval_shade
Lane: gw-plugin
