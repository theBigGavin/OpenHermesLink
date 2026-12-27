# 网关 fan-out 反压（慢客户端不得拖慢节点链路）

状态：**已生效并验证**（2026-11-03 18:02 重启网关，A/B 与端到端读数见 §4）。
判据门禁：`gw/tests/app_fanout_backpressure_test.py`（新增）。

## 1. 证据（2026-11-03 11:39–11:40，改前）

`device_cold_start_long_chat` 种 100 条，只落库 9 条。网关日志同一 node 的相邻两条：

```
11:39:52.404 seq=64449
11:39:52.453 seq=64450   ← 30–50ms/条
11:39:52.518 seq=64452
11:39:55.197 seq=64453   ← 突然塌到 1–3s/条
11:40:06.131 seq=64458
```

同期只有模拟器一个慢客户端在线。机制：`Gateway.broadcast()` 在**节点摄入路径上**顺序
`await client.send(payload)`，`AppClient.send()` 直接 `await ws.send_str()`。TCP 窗口满 →
整条节点链路停摆。

## 2. 不变量

**客户端 I/O 永远不出现在节点摄入路径上。** 一个卡住的手机只能拖慢它自己。

## 3. 实现（`app.py`）

| 件 | 说明 |
|---|---|
| `AppClient.QUEUE_MAX` | 单客户端有界队列，默认 256，可用 `HERMESLINK_APP_QUEUE` 覆盖 |
| `AppClient.offer(payload)` | 入队即返回，**从不 await socket**；队列满时丢**最旧**并计数 |
| `AppClient._drain()` | 每客户端一个 writer，串行出队保序；写失败即收摊 |
| `AppClient.send()` | **保留**给控制帧（auth / hello.ack / pong / error / 回放），这些是请求-应答语义，必须已发出 |
| `broadcast()` | 改调用 `offer()`；返回值语义变为「接受入队的链路数」，不是「字节已落地」 |
| 关闭路径 | `stop_writer()` 统一收尾（handler finally / 同装重连顶替 / 设备吊销），清队列并取消 writer |
| 关闭网关 | `_on_shutdown` 先等队列排空（≤0.5s）再断 socket，保证 `server.restarting` 不丢 |
| 诊断 | `/healthz` 每链路新增 `dropped` / `queue`；首次丢帧及每 100 次打一条 warning（含 cid） |

关于「每 60s 打一次 dropped」的偏差：网关没有常驻 ticker，为此新增一个周期任务只为一
条日志不划算。改成「首次丢帧 + 每 100 次丢帧」告警 + `/healthz` 实时读数，观测性等价且
无需新任务。

## 4. 判据

- **单元（已过）**：假 socket 的 `send_str` 永远阻塞，`offer` 1000 次 **2.75 ms**、
  队列稳定 256、丢最旧 744、恢复后按 seq 严格保序、`stop_writer` 之后拒绝入队。
- **门禁 A/B（同一门禁，两个网关实例）**：`app_fanout_backpressure_test.py` —— 一个订阅后
  停止读的客户端（`transport.pause_reading()`）+ 一个正常客户端，节点推 200 条 × 60 KB
  （12 MB，必须大于 socket 缓冲；12 KB × 200 = 2.4 MB 会被内核整个吃下，慢客户端根本不停，
  这条门禁在旧实现上也是绿的 —— 18:04 实测踩过）：

  | 网关 | 结果 | 读数 |
  |---|---|---|
  | 旧（HEAD~1，8899 端口独立实例） | **1/5** | 10s 只 ack 70/200，健康客户端只收到 69/200 |
  | 新（当前 8890） | **5/5** | 200/200 ack 用 **1.43s**，健康客户端 200/200，慢客户端 queue=130 |

- **端到端**：`device_cold_start_long_chat` **7/7 passed（100 条种子）**，改前 9/100。
- **回归**：`app_ws_test`、`app_socket_supersede_test`、`replay_batch_test`、
  `silent_delivery_test`、`concurrency_test` 全绿。

## 5. 风险与取舍

- **顺序性**：同一客户端的广播帧由 writer 串行发送，队内保序；控制帧走 `send()` 理论上
  可与队列帧交错。受影响的只有 `pong` / `hello.ack` 这类无内容帧，回放与 live 帧的原有
  交错形态与改前一致（改前两者也共用同一把锁、也会交错）。
- **丢帧策略是丢最旧**：慢客户端回来后看到的是**最新**尾巴，缺口由客户端自己的游标修复
  —— 重连时的 `hello(since_seq)`，或 catch-up 轮询（`device_catchup_poll`）。
  若将来发现 live 期缺口无人修，下一步是 app 侧按 seq 连续性检测后主动 `resyncAll()`
  （`Link.kt` 已有该入口），而不是把广播改回阻塞。
- **重启才生效**：`systemctl restart hermeslink-gw` 会掐断所有经网关的会话，需要 owner 的窗口。
