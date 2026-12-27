# HermesLink 小程序开发指南

**给谁看**：别的节点上想把一个小页面挂进 App 小应用列表的作者。
**一句话**：小程序 = **一个网页 + 宿主注入的一层 JS Bridge**，宿主是各端系统自带的 WebView，
你只写一份 HTML，五个端共用。

> 契约底座是 [`MINIAPP-RUNTIME.md`](MINIAPP-RUNTIME.md)（运行时为什么是 WebView、Bridge 有哪些方法）。
> 本文是**作者向**的：从最简示例到注册发布、逐条对照代码、安全边界、自测、五端差异、常见坑。
> 文档里每条结论都带 `文件:行号`，可自行核对。

---

## 0. 30 秒读懂

| 事实 | 取值 | 怎么自己核 |
|---|---|---|
| 运行时 | 系统 WebView（不是自研引擎，Lynx 已移除） | [`MINIAPP-RUNTIME.md`](MINIAPP-RUNTIME.md) |
| 页面里唯一入口 | `window.hermeslink` | `app/app/src/main/assets/miniapp/hermeslink.js:127` |
| 宿主↔页面协议 | **一个** `invoke(method, argsJson) -> JSON 字符串` | `hermeslink.js:18`、`HLBridge.kt:43` |
| 页面能打的网络 | **只有网关 REST**，路径必须 `/api/` 开头 | `hermeslink.js:81`、`HLBridge.kt:118` |
| 清单表 | `manifest(node_id, slug, title, url, raw, updated_at)` | `gw/schema.sql:118` |
| 页面从哪来 | 你自托管（自有域名）**或**网关托管（`miniapps/web/<slug>/index.html`） | `app.py:4000` |
| 上层契约文档 | `MINIAPP-RUNTIME.md`；本文是作者向补充 | `docs/INDEX.md` |

**先记住两条硬边界**，它们决定你所有设计：

1. 页面**碰不到**设备文件、shell、聊天消息、任意网络；要数据只能 `request('/api/...')` 打网关。
2. `request` 的白名单在 **JS 和宿主两层各判一次**（`hermeslink.js:81` 挡非法路径，`HLBridge.kt:118`
   再挡一次）。这不是重复，是纵深防御：只靠页面自觉等于没有边界。

---

## 1. 最简示例（照抄即可）

仓库里有一份**可运行**的示例，本文所有约定都照着它来：
[`miniapps/web/hello/index.html`](../miniapps/web/hello/index.html)。它就是下面这段（略去样式）：

```html
<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
  <title>Hello 小程序</title>
  <!-- 样式必须内联：网关只下发 index.html 这一个文件，不服务同目录的 css/js -->
</head>
<body>
<h1>Hello 小程序</h1>
<pre id="ctx">…</pre>

<script>
(function () {
  // 1) 没有 Bridge 时（普通浏览器打开）不要假装能用 —— 这是"未在 App 内运行"，不是故障
  if (!window.hermeslink) {
    document.getElementById('ctx').textContent = '这个页面要在 HermesLink 应用里打开';
    return;
  }
  // 2) ready() 返回上下文（slug / node / profile / theme / locale / appVersion / build）
  window.hermeslink.ready().then(function (c) {
    document.getElementById('ctx').textContent = 'slug=' + c.slug + ' node=' + c.node + ' theme=' + c.theme;
  });
  // 3) 要数据只打网关 REST，由宿主带设备凭据；页面自身不接触 token
  window.hermeslink.request('/api/v1/app-version').then(function (r) {
    console.log('HTTP ' + r.status, r.body);
  });
})();
</script>
</body>
</html>
```

**为什么是"单文件"**：网关的网页小程序端点只下发 `<web_apps_dir>/<slug>/index.html`
（`gw/hermeslink_gateway/app.py:4000`，`handle_miniapp_page`），**不服务**同目录的 `.css`/`.js`。
所以样式和脚本都内联进 `index.html`。（原型目录 `miniapps/web/bobproto/` 是先写成 html + css
再内联的，构建脚本 `tools/bob_proto_build.py:1` 说明原因。）

### 在 App 里打开它

1. 把 `index.html` 放到**网关宿主**的网页小程序目录：`<web_apps_dir>/hello/index.html`。
   目录默认 `~/hermes_space/hermeslink/miniapps/web`（`gw/hermeslink_gateway/config.py:194`）。
2. 注册（见 §2），让 App 的清单里出现这条 `url`。
3. App → 小应用列表 → 点「Hello 小程序」，应看到 `ready()` 的上下文与一行 `HTTP 200`。

> slug 规则：`[a-z0-9][a-z0-9-]{0,40}`（`app.py:4011`）。不合规的 slug 端点直接返回 400。

---

## 2. 注册与发布

### 2.1 清单条目的结构

一个条目就是一个 JSON 对象，字段如下（App 的解析见 `GatewayApi.kt:1324-1345`）：

| 字段 | 必填 | 用途 | 落点 |
|---|---|---|---|
| `slug` | ✅ | 唯一标识，也是页面路由段 | `app.py:1426` 空则跳过 |
| `title` | | 列表显示名，空则退回 slug | `GatewayApi.kt:1335` |
| `url` | ✅ | 宿主加载的地址（App 读它 `web.loadUrl`） | `GatewayApi.kt:1332` 空则跳过 |
| `icon` | | 图标：`http(s)` URL 或一个短字形/emoji；空=首字母块 | `GatewayApi.kt:1340` |
| `public_url` | | 交给**系统浏览器**时用的原域名（App 内走直连域名，见 §5） | `GatewayApi.kt:1342` |
| `icon_file` | | 本地图标文件路径；把文件内容摘要折进 `icon` 的 `v=` 查询参数做缓存失效 | `adapter.py:604-623` |

示例（一个网关托管的页面）：

```json
{ "slug": "hello", "title": "Hello 小程序",
  "url": "https://<你的网关直连 origin>/miniapp/hello/" }
```

### 2.2 三处配置来源（节点侧，`extra` 优先）

节点在**每次心跳**读取自己的清单并在内容变化时推送（`adapter.py:2710` `refresh_miniapps`）。
来源按优先级（`adapter.py:2674-2708`）：

1. `~/.hermes/config.yaml` 的 `platforms.hermeslink.extra.miniapps`（一个 JSON 数组）；
2. 环境变量 `HERMESLINK_MINIAPPS_FILE` 指向的 JSON 数组文件（**可写文件 → 改完不用重启**，心跳会重读）；
3. 环境变量 `HERMESLINK_MINIAPPS`（一个 JSON 数组字符串）。

```yaml
# 该节点 ~/.hermes/config.yaml
platforms:
  hermeslink:
    enabled: true
    extra:
      server: wss://<公网IP>:50191   # 直连端点（禁 CF 隧道域名，见 §8）
      token: <网关 HERMESLINK_NODE_TOKEN>
      node: <该节点 id>
      miniapps:
        - { slug: hello, title: Hello 小程序, url: "https://<网关 origin>/miniapp/hello/" }
```

### 2.3 发布链路（帧 → 表 → 广播 → 前台重载）

```
节点 adapter.upsert_manifest   → 帧 {"op":"manifest.upsert","node":…,"apps":[…]}
  adapter.py:2740
→ 网关 op 分支                  app.py:4913
→ store.upsert_manifest(表 manifest, raw=整条 app)  store.py:1423
→ 广播 {"op":"manifest","node":…} 给所有在线 App       app.py:4922
→ App 前台收到 "manifest" 就重读 /api/v1/manifest       Link.kt:1828 / AppState+Frames.swift:35
→ GET /api/v1/manifest → {apps:[{node_id,slug,title,url,raw,updated_at}], maintenance_node}
  app.py:1358 / store.list_manifest store.py:1448
```

**关键性质**：链接保持时节点改了清单也会**主动重推**（内容指纹变了才推，`adapter.py:2720`），
App 不用重连就能看到。图标字节变了 → `v=` 变 → 新 URL，绕过 Coil/WKWebView 的 URL 键缓存
（`adapter.py:592`）。删除用 `manifest.remove`（显式删，不靠"条目消失"暗示，`adapter.py:2749`）。

### 2.4 手工验证发布链路（不改配置）

用真实节点协议发一条 `manifest.upsert`（走 staging 网关，用完自动清理）：

```bash
~/hermes_space/hermeslink/.venv/bin/python \
  ~/hermes_space/hermeslink/gw/tests/publish_manifest.py --clean
```

---

## 3. SDK 接口逐条对照代码

`window.hermeslink` 只有下面这些（`app/app/src/main/assets/miniapp/hermeslink.js`）。
异步方法一律返回 Promise；宿主不支持某方法时 Promise **reject**，页面据此退回自己的兜底。

> 本表与 SDK 逐条对齐，并有机器判据：`python3 miniapps/tools/sdk_surface.py`
> （从 `hermeslink.js` 抽导出面、从本节表抽方法名做集合差；实测 `matched 14/14 PASS`）。
> 改了 SDK 或本表，跑一次。

| JS 入口 | SDK 行 | 底层 `invoke` 方法 | 参数 | 备注 |
|---|---|---|---|---|
| `hermeslink.version` | `:70` | — | — | 当前 `1` |
| `ready()` | `:74` | `context` | `[]` | 返回 `{slug,node,profile,theme,locale,appVersion,build}` |
| `request(path, init)` | `:79` | `request` | `[{method,path,body,headers}]` | **path 必须 `/api/` 开头**（`:81`） |
| `storage.get(key)` | `:93` | `storageGet` | `[key]` | 按 slug 隔离的 KV |
| `storage.set(key,value)` | `:94` | `storageSet` | `[key,value]` | value > **64KB** reject（`:96`） |
| `storage.remove(key)` | `:99` | `storageRemove` | `[key]` | |
| `credentials.get(key)` | `:106` | `credentialGet` | `[key]` | **加密**存储（见下） |
| `credentials.set(key,value)` | `:107` | `credentialSet` | `[key,value]` | value > **4KB** reject（`:109`） |
| `credentials.remove(key)` | `:112` | `credentialRemove` | `[key]` | |
| `toast(text)` | `:115` | `toast` | `[text]` | 宿主原生提示（Android 截断到 120 字，`HLBridge.kt:70`） |
| `log(text)` | `:116` | `log` | `[text]` | 写进 App 诊断（Android 截断到 300 字，`HLBridge.kt:153`） |
| `vncDisconnect(info)` | `:120` | `vncDisconnect` | `[info]` | 远程桌面断开归因，返回 `{online,reason,text}` |
| `ui(opts)` | `:123` | `ui` | `[opts]` | `{fullscreen?,orientation?,keyboard?,float?}` |
| `close()` | `:124` | `close` | `[]` | 关闭当前小程序回到列表 |

### 3.1 协议形状：一个入口

宿主只实现**一个**派发点，SDK 只有一条调用路径：

- **同步端**（Android）：宿主暴露 `HermesLinkNative.invoke(method, argsJson)` 返回 JSON 字符串。
  Android 的 `@JavascriptInterface` 按「方法名 + 参数个数」派发，给每个能力单开一个方法时
  JS 传错参数个数就报 `Method not found`（页面只看到笼统失败）。所以只留一个入口，
  自己按 `method` 派发 —— `HLBridge.kt:43-65`，理由写在 `HLBridge.kt:36-42`。
- **异步端**（macOS WKWebView）：宿主只实现 `invokeAsync(id, method, argsJson)`，完成后调用
  `hermeslink.__resolve(id, ok, payload)` 回包（`hermeslink.js:38-67`；mac 侧 `MiniAppWeb.swift:50-56`
  是把 `invokeAsync` 转成 `postMessage`）。SDK 的 `callAsync` 自动二选一：有 `invokeAsync` 用它，
  否则退回同步 `invoke`（`hermeslink.js:39`）。

### 3.2 `request` 的返回与鉴权

- 返回 `{status, body}`（`HLBridge.kt:127`）：`status` 是 HTTP 码，`body` 是响应体字符串。
  `body` 可能是 JSON 字符串，页面要自己 `JSON.parse`（`nodestatus/index.html:129-132` 的写法可参考）。
- 方法白名单 `GET/POST/PUT/DELETE`（`HLBridge.kt:123`）。
- 由**宿主**补齐网关 base 并带上**设备凭据**：页面拿不到 URL 也拿不到 token（`Link.bridgeRequest`
  → `GatewayApi.rawRequest`，`LinkGateway.kt:34`）。
- 路径两层白名单：SDK `hermeslink.js:81` + 宿主 `HLBridge.kt:118`。

### 3.3 `storage` vs `credentials`

| | `storage` | `credentials` |
|---|---|---|
| 隔离 | 按 slug（`SharedPreferences "miniapp-$slug"`，`HLBridge.kt:194`） | 按 slug |
| 加密 | 否 | **是**（Android Keystore 主密钥，`HLBridge.kt:196+`） |
| 备份 | 随应用 | **不进任何备份** |
| 上限 | 64KB/值 | 4KB/值 |
| 用途 | 缓存、计数、偏好 | "记住密码"这类必须回填的字段 |

**为什么有 `credentials` 而不靠系统密码库**：小程序跑在**自签直连原点**（`*.d.example.com:50191`）上，
Android 密码管理器认得表单但只在**可信原点**上释放密码，证书不可信的原点上它只给看、不给填
（`HLBridge.kt:200`、`MINIAPP-RUNTIME.md` §Bridge）。所以回填只能宿主自己做，数据留在设备上。
**宿主不支持 `credentials` 时，页面必须退回手填**，不要假装记住了。

---

## 4. 可用的 REST 端点

`request` 只能打网关 REST（`/api/v1` 下）。列出与本类能力相关的主要端点（路由在
`gw/hermeslink_gateway/app.py`，行号为路由注册处）：

| 端点 | 行 | 用途 |
|---|---|---|
| `GET /api/v1/nodes` | `:1087` | 节点列表与在线状态（`nodestatus` 用它） |
| `GET /api/v1/manifest` | `:1092` | 小程序清单（App 自身也读它） |
| `GET /api/v1/app-version` | `:1133` | 当前发布版本（自检页用它当探针） |
| `GET /api/v1/contacts` | `:1097` | 联系人（节点·profile） |
| `GET /api/v1/messages` | `:1074` | 历史消息 |
| `POST /api/v1/send` | `:1073` | 发消息 |
| `GET /api/v1/decisions` | `:1093` | 决策列表 |
| `GET /api/v1/audit` | `:1109` | 审计 |
| `GET /api/v1/diagnostics` | `:1134` | 诊断快照 |

> 端点很多且会演进；**以路由注册处为准**，不要照抄本文的清单当契约。

---

## 5. 安全边界

小程序仍然在**自己的壳**里跑：没有地址栏、外链拦在本应用内、证书按指纹校验、Bridge 只暴露白名单能力
（`MINIAPP-RUNTIME.md` §安全边界）。逐条落到代码：

| 边界 | 机制 | 代码 |
|---|---|---|
| **origin 白名单** | 只在 `example.com` 家族内导航；其它外链交给系统浏览器，不留在无地址栏的壳里 | `MiniApps.kt:643-652` |
| **证书 pin** | `onReceivedSslError` 按 SHA-256 校叶证书；不符直接拒载 | `MiniApps.kt:585-601`、`MiniAppPins` `:841-877` |
| **只看网关** | `request` 路径必须 `/api/` 开头（JS + 宿主两层） | `hermeslink.js:81`、`HLBridge.kt:118` |
| **凭据不外流** | 宿主补 base + 带设备凭据；页面拿不到 URL/token | `LinkGateway.kt:34` |
| **KV 隔离** | 按 slug 前缀分文件，不碰 `localStorage` 的跨页共享 | `HLBridge.kt:194` |
| **凭据加密** | `credentials` 走 Keystore 主密钥、不进备份 | `HLBridge.kt:196+` |

**明确排除的能力**（v1 不做）：任意网络请求、读设备文件、执行 shell、访问聊天消息
（`MINIAPP-RUNTIME.md` §Bridge 的"不做的事"）。需要时另开一条**带用户授权**的通道，不在 v1。

**直连口径（owner 2026-11-23 硬口径）**：所有 Hermes 节点**不许**走 CF 隧道域名
`gateway.example.com`，一律 IP 直连（判据 `plugin_no_drift`，见 `NODE-ONBOARDING.md:104`）。
这条约束的是**节点→网关**的链路；对小程序而言：
- 页面 `url` 若指向网关托管页，用**网关直连 origin**（App 侧直连命名空间 `*.d.example.com:50191`，
  证书是自签通配符，靠 `MiniAppPins.WILDCARD_PIN` 放行，`MiniApps.kt:843`）。
- 交给系统浏览器时用 `public_url` 声明的原域名（`GatewayApi.kt:248-262`）。

---

## 6. 自测

### 6.1 宿主自检页（跨端判据）

网关提供一页 HTML，依次调 `ready()` / `request('/api/v1/app-version')` / `storage` 往返 / `toast`，
**三块全绿**才说明这个端的宿主实现合格（`app.py:3992` + `_MINIAPP_SELFTEST_HTML` `app.py:4965`）。
在 App 内打开 `<网关 origin>/miniapp/selftest` 即可。

### 6.2 发布机制自测（本 lane 可跑）

```bash
cd /home/user/hermes_space/wt/plugin
/usr/bin/python3 plugin/hermeslink/tests/miniapp_propagation_test.py
```

覆盖两件事：清单变化时节点**主动重推** `manifest.upsert`（#4）；图标字节变化 → 新 URL（#5）。
本文实测：`7/7 passed  fails=0`。

### 6.3 你自己的小程序怎么自测

1. **在 App 内打开**，看 `ready()` 是否返回正确上下文（`node`/`theme`/`locale` 与宿主一致）。
2. **`request` 一条端点**，看 `status===200` 且 `body` 能解析。
3. **`storage` 往返**：设一个值，杀掉 App 重进，值还在。
4. **断开/取消语义**：把在途请求的页面关掉再回，确认不会静默丢（对照宿主行为，别假设）。
5. **无 Bridge 退化**：直接用浏览器打开页面，应看到"请在 App 内打开"的提示，而不是空白或报错。

---

## 7. 五端差异

小程序本身**只有一份**（同一份 SDK、同样的方法名），差异只在宿主。

| 端 | 宿主 | 状态 | 依据 |
|---|---|---|---|
| Android | `WebView` + `@JavascriptInterface("HermesLinkNative")` + document-start 注入 | **完成** | `MiniApps.kt:548-570` |
| macOS | `WKWebView` + `WKScriptMessageHandler "hermeslink"` | **完成**（但**内置 SDK 落后**，见下） | `MiniAppWeb.swift:35-47` |
| Windows | WebView2 | 未做 | `MINIAPP-RUNTIME.md:65` |
| Linux | WebKitGTK | 未做 | 同上 |
| iOS | WKWebView | 未做 | 同上 |

- Android 走**同步** `invoke`；macOS 走**异步** `invokeAsync`（`WSKScriptMessageHandler` 只能异步回包）。
  页面无感，SDK 内部二选一。
- 未做三端的工作量：宿主 **200–400 行**，**SDK 与方法名不变**（`MINIAPP-RUNTIME.md:65`）。

### ⚠️ 已知漂移：mac 内置 SDK 落后于 Android

两份 SDK 源**现在不一致**（实测 diff）：

```bash
diff macos/assets/hermeslink.js app/app/src/main/assets/miniapp/hermeslink.js
```

`macos/assets/hermeslink.js`（108 行）**缺** `credentials`、`vncDisconnect`、`ui` 三个 API
（Android 版 128 行有）。而 mac 宿主的 `MiniAppWeb.swift` 里**已经实现了** `ui` 的派发
（`MiniAppWeb.swift:161`），页面调 `window.hermeslink.ui(...)` 时会因为 SDK 缺这个方法而失败。
mac 打包脚本 `macos/tools/make_app.sh` 默认把这份**旧** SDK 拷进 App bundle（`MiniAppWeb.swift:59-68`
在 bundle 资源缺失时才回退读 Android 资产）。

**给作者的结论**：v1 的 `ready/request/storage/toast/log/close` 两端都有；`credentials`/`ui`/`vncDisconnect`
目前实际上**只有 Android 可用**，mac 上会 reject。写跨端页面时对这三个方法要有兜底（见 §3 末）。
（这是产品侧的待修项，不在本文范围内；此处如实标注，避免作者照"五端一致"踩空。）

---

## 8. 常见坑（都踩过）

1. **SDK 注入时机**：`onPageStarted` 里 `evaluateJavascript` 注入的脚本会被随后提交的新文档冲掉，
   页面里 `window.hermeslink` 是 `undefined`。必须用 `WebViewCompat.addDocumentStartJavaScript`
   （`MiniApps.kt:566`；`MINIAPP-RUNTIME.md:102`）。
2. **`@JavascriptInterface` 按"名字+参数个数"派发**：宿主只留一个 `invoke(method, argsJson)`
   （`HLBridge.kt:43`），别给每个能力单开方法。
3. **网关只服务 `index.html`**：不服务同目录 `.css`/`.js`。页面必须是**单文件**（内联样式与脚本），
   否则线上 404（`app.py:4000`；`tools/bob_proto_build.py:1` 就是这么内联的）。
4. **`request` 路径必须 `/api/` 开头**，否则 reject（`hermeslink.js:81`）。
5. **`storage` 值上限 64KB、`credentials` 4KB**，超了 reject（`hermeslink.js:96`/`:109`）。
6. **favicon/图标缓存**：同 URL 的图片会被 Coil/WKWebView 一直缓存。图标变内容时用 `icon_file`
   让节点把摘要折进 `v=`（`adapter.py:592`），或换 URL。
7. **slug 正则** `[a-z0-9][a-z0-9-]{0,40}`：大写、下划线、点都不行（`app.py:4011`）。
8. **外链导航**：非 `example.com` 家族的链接会被交给系统浏览器并离开小程序（`MiniApps.kt:643-652`）；
   需要站内跳转就用同域相对路径。
9. **节点链路禁 CF 隧道**：`wss://gateway.example.com` 一律拒（owner 硬口径 + 判据 `plugin_no_drift`，
   `NODE-ONBOARDING.md:104`）；用 `wss://<公网IP>:50191`。
10. **空清单不是"删光"**：节点配置里 `miniapps` 为空 = "没有小程序"，**不会**隐含删除已有条目；
    删除必须显式 `manifest.remove`（`adapter.py:2723-2728`）。

---

## 9. 验收（DoD）

**完成定义**：照本文做出来的示例，真能在 App 里打开。

自查清单（每条都要有读数，不是"看起来对"）：

- [ ] 示例文件就位：`miniapps/web/hello/index.html`（单文件、样式内联）。
- [ ] 网关能下发：`GET <网关 origin>/miniapp/hello/` 返回该 HTML（`handle_miniapp_page`，`app.py:4000`）。
- [ ] 已注册：App 的 `/api/v1/manifest` 里出现 `slug=hello`（`app.py:1358`）。
- [ ] App 内打开能看到 `ready()` 上下文 + 一行 `HTTP 200`（§1「在 App 里打开它」）。
- [ ] 发布机制自测绿：`miniapp_propagation_test.py` → `fails=0`（§6.2）。

> **本 story 的门禁读数**：`ops/hlops run --kind check --gates miniapp_manifest_test --wait`
> → run `20261124-220824-9d18`，`verdict=green`，
> `miniapp_manifest_test ok tests=2 failures=0 errors=0 skipped=0 88.2s`。
> 注意：该判据壳当前跑的是 **A-5/#216 的远程桌面门票单测**（`VncAllocationTraceTest`，
> 见 `ops/checks/miniapp_manifest_test.sh` 头部），**与小程序无直接关系** —— 是 W-416 复用了这个
> 门禁名。小程序侧真正缺的机器读数（清单推送前台刷新 / 图标按清单刷新）登记在
> `ops/checks/gate_backlog.tsv` 的 `device_miniapp_list` / `device_miniapp_icons`（待建）。
> 本 story 可自证的机器读数是 `miniapps/tools/sdk_surface.py`（14/14）与
> `plugin/hermeslink/tests/miniapp_propagation_test.py`（7/7）。
