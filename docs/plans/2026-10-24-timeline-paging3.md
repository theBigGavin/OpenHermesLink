# 时间线换 Paging 3 —— 计划

**支撑什么决策**：是否继续自研聊天表面。结论：继续自研 UI，但把「历史消息」这一层交给 Paging 3 + Room，
协议与 agent 能力（卡片/审批/流式/停止）不动。
**完成定义**：`ChatScreen` 的历史列表来自 `LazyPagingItems`；冷启动首帧即整页；上翻分页不跳行、不重复；
现有设备门禁（`device_forward` / `device_stop_button` / `device_diagnostics_snapshot` / `device_links` /
`device_composer_typing`）全部仍绿；单测 195+ 不回归。
**明确排除**：不迁 Matrix、不换协议、不做端到端加密、不改设置/诊断结构。

## 为什么

这一轮六个 bug 里五个是「把不可变历史当成可变列表自己维护」的后果：冷启动先画本地气泡再刷整页
（`chat.trace` 实测 55ms timeline=0 → 164ms outbox=1 → 389ms 整页）、排序依赖本地时钟偏移、上翻补页与
新消息竞争、图片/附件缓存无上限、i18n 漏键。Paging 3 把「分页 + 稳定键 + 失效重载」变成库的职责。

## 目标形态

```
[ 历史：Room PagingSource(profile, ORDER BY seq DESC).cachedIn(viewModelScope) ]
                              ↓ LazyPagingItems（最近一页在最上面）
[ 尾部 overlay：outbox 待发 / 流式中 / 草稿 ]   ← 只有几行，永远是"最新"
```

- 历史**不可变**：只从 `messages` 表读；`seq` 是唯一且单调的键（`pagingByProfile` 已加）。
- 尾部**可变**：outbox/流式/草稿继续走现有 state，渲染在列表末尾，不参与分页。
- 冷启动：`initialLoadSize = 60`，首帧即一整页，`COLD_START_MAX_MS` 等待逻辑可以删除。
- 时钟偏移排序：历史按 `seq` 排，不再看本地时间；只有尾部 overlay 用 `sortAtMs`（它永远在最末）。

## 步骤

1. ✅ 依赖与数据源：`paging-runtime` / `paging-compose` / `room-paging`；`MessageDao.pagingByProfile`。
2. `ChatViewModel`（或 `Link`）：`Pager(PagingConfig(pageSize = 40, initialLoadSize = 60, enablePlaceholders = false))`，
   `cachedIn(scope)`；`Link` 现有的 catch-up 写入仍负责把服务端增量落库，UI 只观察。
3. `ChatScreen`：`LazyColumn` 换成 `items(lazyPagingItems.itemCount)`；`loadState` 显示顶部/底部的加载与重试。
   尾部 overlay 作为额外若干行追加。
4. 跟随最新：`followLocked` 语义保留，但改为「`lastVisibleItemIndex == itemCount-1`」判定；新消息到达时若
   未锁定则不强制滚动。
5. unread 跳转 / 引用定位：`scrollToItem(index)` 需要 seq→index 映射，改用 `pagingItems.itemSnapshotList.indexOfFirst { it.seq == target }`，
   找不到时先 `load(...)` 到目标页再定位。
6. 门禁：现有五格设备门禁 + 新增 `gw/tests/device_paging_timeline.py`：
   - 打开会话首帧 `chat.trace` 第一行 `timeline >= 40`（不再是从 0 长起来）；
   - 上翻三次不出现重复 `seq`；
   - 新消息到达后 `lastSeq` 递增且视图跟随；
   - 撤销窗口 / 流式 / 转发三条路径仍可用。
7. 发布：正式+调试同 code（`release.sh --code N`）；正式通道先在模拟器上跑满门禁再发。

## 实测（2026-10-24，220 行的长会话，正式包 0.1.163）

```
0ms    enter cs-…
63ms   rows=0  timeline=0            ← 冷启动闸门按住，不画半截
452ms  rows=60 timeline=0            ← 首屏 60 行已到（INITIAL_PAGE_SIZE=60）
527ms  rows=110 timeline=110         ← 首帧即整页（不是一条气泡）
coldStart = { firstRows: 0, seededAtMs: 452 }
```

结论：**冷启动的瓶颈是那一次网络往返（~450ms），不是行数**——200 行版本是 389ms，60 行版本 527ms，
差别在噪声里。所以 Paging 的收益是**正确性**（跳转/补页不丢行、稳定键），不是速度。

因此暂不做 UI 迁移：现存的 seq 游标补页已经避免了重复/跳行，迁移的代价（时间线 500 行代码 + 跳转
定位重写）换不到用户能感知的改善。触发条件写死在这里：**出现「跳转到旧消息定位失败」或「上翻补页
重复/丢行」的实例报告**，再按上面步骤 3–6 执行。依赖与 `pagingByProfile` 保留（零运行时成本）。

## 风险与回退

- 风险：上翻定位（引用跳转）在 Paging 里没有下标，需 `itemSnapshotList`；流式行更新频率高，注意
  `LazyPagingItems` 的刷新成本（尾部 overlay 独立，不受影响）。
- 回退：整段改动集中在一个提交，`git revert` 即可；`pagingByProfile` 与依赖是纯增量，可留下。
