# 路径转发试点的实测结论（2026-10-28）

配置：`nginx-sapp-path-proxy.conf`（`/sapp/ss/` → `127.0.0.1:8801`），用 `sub_filter_types *`
+ `proxy_set_header Accept-Encoding ""` 把 HTML/JS 里的根路径改写成带前缀的。

## HTTP 层：通过

| 请求 | 结果 |
|---|---|
| `GET /sapp/ss/` | 200，引用已改写为 `/sapp/ss/assets/...` |
| `GET /sapp/ss/assets/index-*.js` | 200 / 285 KB，bundle 内 `/api/result` 已改写为 `/sapp/ss/api/result` |
| `GET /sapp/ss/api/result` | 200 / 157 KB / 23 ms（对比经 Cloudflare 的 1–5 s）|

## 运行时：失败

WebView 打开 `/sapp/ss/` 后整页白屏；nginx 访问日志显示 JS 被反复请求 6 次、HTML 1 次、接口 1 次 ——
是 SPA 的**重载循环**。原因不是路径改写不全，而是这些前端把 `base: '/'` 编进了 router 与资源解析：
页面路径是 `/sapp/ss/`，路由表里没有这一项，渲染不出任何东西。

## 结论

路径转发本身可行且快（23 ms），但要真正跑起来，必须让每个前端以自己的前缀**重新构建**
（Vite 一行：`base: '/sapp/<slug>/'`），否则只能靠改写 HTML/JS 打补丁，路由和懒加载仍会失败。

对比另一条路（Host 路由）：前端零改动，但子域名 DNS 要指向本机 + 自签通配符证书 + WebView 按指纹放行。
两条都不开新端口、都不过 Cloudflare。
