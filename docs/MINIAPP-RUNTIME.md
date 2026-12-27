# 小程序运行时（HermesLink Mini-App Runtime）

一句话：**小程序 = 一个网页 + 一层我们自己的 JS Bridge**。宿主是各平台系统自带的 WebView，
不嵌第二个 JS 引擎，五个端（Android / macOS / Windows / Linux / iOS）宿主代码各自几百行，
小程序本身只有一份。

> 本文是**契约**（运行时为什么这么选、Bridge 有哪些方法）。**要写小程序**（最简示例、注册发布、
> SDK 逐条对照代码、安全边界、自测、五端差异、常见坑）见 [`MINIAPP-DEV-GUIDE.md`](MINIAPP-DEV-GUIDE.md)。

**Lynx 已整块移除**（2026-10-30）：依赖、`LynxRuntime`/`LynxMiniApp`、R8 keep 规则、许可清单里的
条目、以及"网页/原生"分栏全部删掉；最后那个原生小程序 `nodestatus` 已改写成网页版
（`miniapps/web/nodestatus/index.html`，由网关 `/miniapp/{slug}/` 下发）。

## 为什么不是自研渲染引擎

| 方案 | 多端 | 代价 |
|---|---|---|
| 原生渲染引擎（如已移除的 Lynx） | 只有 Android 接了 | 另外四端要各移植一套引擎；DEX 里 1500 个类、R8 还要专门 keep，装包多 1 MB |
| 自研渲染引擎 | 理论上 | 要重做布局、文本、图片、动画、无障碍 —— 这是几年级别的工程 |
| 系统 WebView + 自己的 Bridge | 五端都是系统能力 | 各端宿主 200–400 行；页面只能用 Web 能力，拿不到的通过 Bridge 补 |

选第三种：**排版由系统 WebView 保证，能力由 Bridge 补齐，一致性由同一份 JS SDK 保证。**
这不是"用浏览器打开"，小程序仍然在自己的壳里跑：没有地址栏、外链拦在本应用内、证书按指纹校验、
Bridge 只暴露白名单里的能力。

## 小程序的两类来源

1. **托管网页**（现状，15 个小应用）：`https://<name>.example.com` 或 `*.d.example.com`，
   宿主直接加载，SDK 注入后即可用 Bridge。
2. **网关托管的网页**（我们自己写的那些，如 `nodestatus`）：`GET /miniapp/{slug}/` 直接下发
   `miniapps/web/<slug>/index.html`。好处是一条命令改完即生效，五端加载同一份，不用重新发版。

## Bridge（v1）

JS 侧统一入口 `window.hermeslink`，宿主各自实现同样的方法名。所有异步方法返回 Promise。
**逐方法的参数/返回清单以 [`MINIAPP-DEV-GUIDE.md`](MINIAPP-DEV-GUIDE.md) §3 为准**（那份照
`hermeslink.js` 抄，并有 `miniapps/tools/sdk_surface.py` 机器复核）；下表只列方法与要点。

| 方法 | 说明 | 备注 |
|---|---|---|
| `ready()` | 返回上下文 `{slug, node, profile, theme, locale, appVersion, build}` | 页面 DOMContentLoaded 后调用 |
| `request(path, init)` | 通过宿主已 pin 的客户端请求网关 REST | `path` 必须以 `/api/` 开头；方法/头/体受白名单约束 |
| `storage.get(key)` / `set(key, value)` / `remove(key)` | 按小程序隔离的 KV（宿主用自己的存储，不碰 `localStorage` 的跨页共享） | 单值上限 64KB |
| `credentials.get(key)` / `set(key, value)` / `remove(key)` | 按小程序隔离的**加密**存储（Keystore 主密钥），用于"记住密码"这类需要回填的字段；不进备份 | 单值上限 4KB；宿主不支持时页面必须退回手填 |
| `toast(text)` | 宿主原生提示 | 2s |
| `log(text)` | 写进 App 诊断 | 不落消息正文之外的隐私数据 |
| `ui(opts)` | 全屏 / 屏幕方向：`{fullscreen?, orientation?:"landscape"\|"portrait"\|"auto"}` | 宿主不支持时页面退回浏览器 Fullscreen API |
| `vncDisconnect(info)` | 远程桌面断开归因：`info={closeCode?, httpStatus?}` → `{online, reason, text}` | 宿主不支持时 reject，页面退回兜底判据 |
| `close()` | 关闭小程序回到列表 | |

**为什么有 `credentials` 而不靠系统密码库**：小程序页面跑在直连域名 + 自签证书上
（`*.d.example.com:50191`，证书由 App 按 pin 放行）。Android 的密码管理器认得表单、会把条目列出来，
但只在**可信原点**上释放密码 —— 证书不可信的原点它只给看、不给填（Chrome 在证书错误页上禁用 autofill
是同一条策略），表现就是"选中了却没反应"。所以回填只能由宿主自己做，数据留在设备上。

**不做的事**（明确排除）：任意网络请求（只能打网关，防止小程序变成数据外泄通道）、读取设备文件、
执行 shell、访问聊天消息（需要时另开一条带用户授权的通道，不在 v1）。

## 安全边界

- 只加载清单里的 origin；`shouldOverrideUrlLoading` 把外链拦在本应用内并提示，不交给系统浏览器。
- 自签证书按指纹校验（`MiniAppPins`），指纹不符直接拒绝加载。
- Bridge 的 `request` 只允许相对 `/api/` 路径，宿主补全 base 并带上本机设备凭据；页面拿不到 URL 与凭据。
- 页面不能读 `localStorage` 里的宿主数据：Bridge 的 KV 在宿主侧按键前缀隔离。

## 现状

| 端 | 宿主 | 状态 |
|---|---|---|
| Android | `WebView` + `@JavascriptInterface` + document-start 注入 SDK | 完成（自检页与 `nodestatus` 实测通过） |
| macOS | `WKWebView` + `WKScriptMessageHandler` | 完成（**内置 SDK 落后**：`macos/assets/hermeslink.js` 缺 `credentials`/`ui`/`vncDisconnect`，见 DEV-GUIDE §7） |
| Windows / Linux / iOS | WebView2 / WebKitGTK / WKWebView | 未做；宿主 200–400 行，SDK 与方法名不变 |

判据：任何一个小程序，`ready()` 返回的 `node/profile/theme/locale` 与宿主一致，`request('/api/v1/...')`
能走通，`storage` 重进页面还在，`close()` 回到列表 —— 五个端行为一致。

## 自检页（跨端判据）

`GET /miniapp/selftest` 返回一页 HTML，依次调用 `ready()` / `request('/api/v1/app-version')` /
`storage` 往返 / `toast`，三块结果全绿才算这个端的宿主实现合格。

临时把它挂进小应用列表（验完删掉，别留给用户）：

```sql
insert into manifest(node_id, slug, title, url, updated_at, raw)
values ('node-1','selftest','Bridge 自检','https://gateway.example.com/miniapp/selftest', now(),
        '{"kind":"web","runtime":"web"}'::jsonb)
on conflict (node_id, slug) do update set url=excluded.url, updated_at=now();
-- 验完： delete from manifest where slug='selftest';
```

macOS 实测（0.5.9，App 内探针）：

```
open -a /Applications/HermesLink.app --args --miniapp-probe-file /tmp/mp.json
cat /tmp/mp.json
# {"hasBridge":true,
#  "ctx":"ok: {appVersion 0.5.9, build 282, node node-1, theme dark, locale zh_CN}",
#  "req":"ok: HTTP 200 ...",
#  "sto":"ok: round-trip: 1793294663505"}
```

探针必须在**已启动的 App 里**跑：WKWebView 在命令行进程里不加载页面（实测 `about:blank`、
连 `didFail` 都没有）。这就是为什么 `--miniapp-probe`（CLI）保留但只当调试用。

Android 实测（模拟器 0.1.0 debug）：`node=node-1 theme=light locale=en-US appVersion=0.1.0
slug=selftest`，`request` HTTP 200，`storage` round-trip 有值。

两次踩到的坑记在这里，移植到其余四端时别再踩：
1. `onPageStarted` 里 `evaluateJavascript` 注入的 SDK 会被随后提交的新文档冲掉 —— 页面里
   `window.hermeslink` 是 `undefined`。要用 `WebViewCompat.addDocumentStartJavaScript`。
2. Android 的 `@JavascriptInterface` 按「方法名 + 参数个数」派发，SDK 传错个数报
   `Method not found`。所以宿主只实现 **一个** `invoke(method, argsJson)`，SDK 也只有一条调用路径。
