# hermes 升级（5 台 node + 网关宿主）

**这份文件支撑什么决策**：什么时候升、按什么顺序升、升完看哪两个读数。
2026-11-01 m1 升级中途断在下载/握手，升级完成后又因为 OpenSSL 变严 + 自签证书 `CA:FALSE`
连不上网关 —— 两件事都不是"升级失败"，但表现都像失联。

## 一条命令，三个前置

```bash
hermes update --check      # 只看有没有新版本，不改任何东西
hermes update --yes        # 真升：拉最新代码、重装依赖、重启 gateway
```

前置：
1. **不要在跑长任务时升**：update 会重启 gateway，正在跑的回合直接断（m1 就是这么断的）。
2. **确认 node 的 `HERMESLINK_CA_FILE` 指向当前根的 CA**（2026-11-01 之后是 `hermeslink-root-ca`）。
   新版 OpenSSL 对信任锚更严：拿 `CA:FALSE` 的自签证书当 CA，会被判 `not standards compliant`，
   表现是"进程活着、网络通、就是连不上网关"。
3. **一台一台升**，升完核对读数再下一台。

## 升完核两个读数

```bash
# 1) 版本变了
curl -s -H "Authorization: Bearer $HERMESLINK_APP_TOKEN" \
  https://gateway.example.com/api/v1/nodes | grep -o '"node_id": "m1"[^}]*'
# 2) 跑着的插件版本 == 期望版本：端到端看各节点自报值，不看磁盘哈希
ops/hlops run --kind check --gates plugin_reported_matches_expected --wait
```

`agent_version` 变化 + `online=true` + `plugin_reported_matches_expected` 全绿，才算升完。

（旧判据是在节点上看 `~/.hermes/plugins/hermeslink.PENDING-RESTART` 标记——那是**只写不消**的历史遗留，
重载后仍在、文案与实际相反，M-451 已删除，别再拿它当依据。机制见 `tools/sync-plugin.sh` 头部注释：
盘上一致 ≠ 已加载，只有端到端自报值算数。）

## 网关宿主（node-1）是例外：它带本地补丁

这台跑的是 `hermes ... .dirty`（本地 patch），**直接 `hermes update` 会把补丁冲掉**。
顺序是：先用 `hermes-core-patch-keeper` 那套把补丁导出/复用到新版本，再升；
升完还要复核网关、插件、cron 是否都按补丁后的行为在跑。**没有这条复核，不要动它。**

## 回滚

升级前 Hermes 自己会留备份（`hermes update` 默认备份，`--no-backup` 才跳过）。
回滚 = 按备份目录恢复 + 重启 gateway；动手前先 `hermes update --plan` 看清它会改什么。

## 插件漂移的小时级检查（2026-11-01 补）

`hermeslink-plugin-drift.timer` 以前只比对本机（`~/.hermes/plugins/hermeslink`），远端节点漂移
看不见 —— 实测 node-3 曾落后 4 天、devbox 落后一版，而本机每小时都打印 `plugin in sync`。

现在 drop-in 里追加了远端检查：

```
~/.config/systemd/user/hermeslink-plugin-drift.service.d/remote-nodes.conf
  ExecStart=…/tools/check_plugin_drift_all.sh     # 只读比 5 台磁盘插件的 sha256
```

- 任一节点 DRIFT → 单元失败，`systemctl --user --failed` 可见；不可达的节点打印 `unreachable`，不判红。
- 它比的是**磁盘**；"跑的是哪一版"看 `/api/v1/nodes` 的 `agent_version`（文件已同步但没重启时会不一致）。
- 判定逻辑用负例验过：把 WANT 改成假值 → 5 台全 `DRIFT`、exit 1。

## 自报版本与「期望值」（A-424，2026-11-25）

两件事必须分清：

- **自报**：节点在 `hello` 与**每次心跳**里带上插件版本（`plugin/hermeslink/version.py` 每次现读
  `<plugin.yaml>+<sha256(adapter.py)[:8]>`）。`reload-plugins` 不重连链路，但 `register()` 会唤醒在活链路
  上的 adapter 立刻重报，所以**重载后一轮内**网关就见到新哈希，不再"滞后一版"。
- **期望**：网关的 `plugin_expected` 读的是**已下发批次** —— 下发脚本
  (`tools/deploy_plugin_all.sh` / `tools/sync-plugin.sh`) 落盘 `~/.hermes/hermeslink-plugin-expected`，
  网关只读。没下发记录时期望为空串，客户端不亮「可升级」（"从没发过" ≠ "落后"）。这样开发主仓里未下发的
  合并不会把期望值抬高。

判据：`ops/hlops run --kind check --gates plugin_no_drift`（本体
`tools/check_plugin_no_drift.py`；含 hermetic 自检 E/F/G/H + 逐节点 磁盘/自报/期望 对照）。
