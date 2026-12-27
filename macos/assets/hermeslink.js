/**
 * HermesLink 小程序 SDK（v1）—— 五个端共用这一份。
 *
 * 宿主约定（Android: addJavascriptInterface("HermesLinkNative")；macOS/iOS: WKScriptMessageHandler
 * "hermeslink"；Windows/Linux: 各自的等价物）暴露同步方法，SDK 把它们包成 Promise。
 * 页面只应该用 `window.hermeslink`，不要直接碰原生对象 —— 那是实现细节，换端会变。
 */
(function () {
  if (window.hermeslink) return;

  var native = window.HermesLinkNative || null;
  var pending = {};
  var seq = 0;

  // 统一入口：invoke(method, argsJson) -> JSON 字符串。
  // 每个宿主只实现这一个方法（Android 的 @JavascriptInterface、WKWebView 的 message handler、
  // WebView2 的 postMessage 都能做到），SDK 不关心端。
  function call(method, args) {
    return new Promise(function (resolve, reject) {
      if (!native || typeof native.invoke !== "function") {
        reject(new Error("bridge unavailable: " + method));
        return;
      }
      try {
        var raw = native.invoke(method, JSON.stringify(args || []));
        var out = typeof raw === "string" ? JSON.parse(raw) : raw;
        if (out && out.error) reject(new Error(out.error));
        else resolve(out);
      } catch (e) {
        reject(new Error(String(e && e.message ? e.message : e)));
      }
    });
  }

  // 异步回调形态（部分端只能异步回包：WKWebView 的 message handler）
  // 宿主若只能异步回包（WKWebView/WebView2），实现 invokeAsync(id, method, argsJson)，
  // 完成后调 hermeslink.__resolve(id, ok, payload)。
  function callAsync(method, args) {
    if (native && typeof native.invokeAsync === "function") {
      return new Promise(function (resolve, reject) {
        var id = String(++seq);
        pending[id] = { resolve: resolve, reject: reject };
        try {
          native.invokeAsync(id, method, JSON.stringify(args || []));
        } catch (e) {
          delete pending[id];
          reject(e);
        }
      });
    }
    return call(method, args);
  }

  /** 宿主回包入口（异步端调用）：hermeslink.__resolve(id, ok, payload) */
  function __resolve(id, ok, payload) {
    var p = pending[id];
    if (!p) return;
    delete pending[id];
    var value;
    try {
      value = typeof payload === "string" ? JSON.parse(payload) : payload;
    } catch (e) {
      value = payload;
    }
    if (ok) p.resolve(value);
    else p.reject(new Error((value && value.error) || "bridge error"));
  }

  var api = {
    version: 1,
    __resolve: __resolve,

    /** 上下文：slug / node / profile / theme / locale / appVersion / build */
    ready: function () {
      return callAsync("context", []);
    },

    /** 只允许打网关的 REST：path 必须以 /api/ 开头 */
    request: function (path, init) {
      init = init || {};
      if (typeof path !== "string" || path.indexOf("/api/") !== 0) {
        return Promise.reject(new Error("request path must start with /api/"));
      }
      return callAsync("request", [{
        method: (init.method || "GET").toUpperCase(),
        path: path,
        body: init.body == null ? null : String(init.body),
        headers: init.headers || {}
      }]);
    },

    storage: {
      get: function (key) { return callAsync("storageGet", [String(key)]); },
      set: function (key, value) {
        var v = typeof value === "string" ? value : JSON.stringify(value);
        if (v.length > 65536) return Promise.reject(new Error("value exceeds 64KB"));
        return callAsync("storageSet", [String(key), v]);
      },
      remove: function (key) { return callAsync("storageRemove", [String(key)]); }
    },

    toast: function (text) { return callAsync("toast", [String(text)]); },
    log: function (text) { return callAsync("log", [String(text)]); },
    close: function () { return callAsync("close", []); }
  };

  window.hermeslink = api;
})();
