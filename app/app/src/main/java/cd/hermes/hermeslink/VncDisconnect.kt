package cd.hermes.hermeslink

import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities

/**
 * 远程桌面断开**原因的归因**（A-381）。
 *
 * 由来：页面以前不管为什么断，都只显示一句「已断开（异常）」——上游（m1 / 网关）关的、本机网络
 * 掉的、登录过期的、服务端直接拒的，看起来一模一样。m1 那条腿一抖，用户没法自诊，只会一遍遍
 * 重连、换网络、怀疑密码。
 *
 * 归因只用**本机拿得到的客观事实**，不猜：
 *   * 断开时本机还有没有可用网络（[deviceOnline]）；
 *   * WebSocket 的关闭码 —— 对端发了关闭帧（1000/1001/…）说明是**上游**关的；
 *     1005/1006（没等到关闭帧，链路直接断了）说明是本机到网关那一跳断的；1008/101x 是服务端
 *     显式拒绝；
 *   * 页面加载拿到的 HTTP 码（401/403）是登录/凭据过期的**直接证据**。
 *
 * 纯函数（[vncDisconnectReason] / [vncDisconnectCopy]）不碰 Android 资源，JVM 单测能钉死每一类；
 * [deviceOnline] 只读系统事实。判定结果由小程序 Bridge 的 `vncDisconnect` 交给页面显示。
 */
internal enum class VncDisconnectReason {
    /** 本机没有可用网络（Wi-Fi / 蜂窝 / 代理 都不可达）。 */
    LOCAL_NETWORK,

    /** 有网，但到网关的 WS 没有关闭帧就断了（1005/1006）—— 本机到网关那一跳的问题。 */
    LOCAL_LINK,

    /** 有网，且收到了对端的关闭帧 —— 上游（m1 / 网关）主动关的。 */
    UPSTREAM,

    /** 登录 / 短票过期（页面或 WS 握手拿到 401/403）。 */
    AUTH_EXPIRED,

    /** 服务端显式拒绝（策略违规 1008，或服务端错误/重启/过载 1011–1014）。 */
    SERVER_REJECTED,

    /** 关闭码缺失（拿不到），归因不了。 */
    UNKNOWN,
}

/**
 * 归因。优先级按"最硬的凭据在前"：
 *   1. HTTP 401/403 = 登录过期的直接证据；
 *   2. 本机没网了 —— 再去看关闭码是舍本逐末，用户第一件事是修本机网络；
 *   3. 有关闭码：无关闭帧（1005/1006）= 本机到网关那一跳断；1008/101x = 服务端拒绝；
 *      其余有关闭帧 = 上游关的；
 *   4. 没有关闭码 = 未知。
 *
 * `closeCode` 是浏览器 WebSocket `close` 事件的 `code`；1005 = 对端没给码，1006 = 通道异常关闭，
 * 两者都表示「没收到正常的关闭帧」，与「对端发了关闭帧说再见」是相反的事实。
 */
internal fun vncDisconnectReason(
    online: Boolean,
    closeCode: Int?,
    httpStatus: Int? = null,
): VncDisconnectReason = when {
    httpStatus == 401 || httpStatus == 403 -> VncDisconnectReason.AUTH_EXPIRED
    !online -> VncDisconnectReason.LOCAL_NETWORK
    closeCode == null -> VncDisconnectReason.UNKNOWN
    closeCode == 1005 || closeCode == 1006 -> VncDisconnectReason.LOCAL_LINK
    closeCode == 1008 || closeCode in 1011..1014 -> VncDisconnectReason.SERVER_REJECTED
    else -> VncDisconnectReason.UPSTREAM
}

/** 每种归因给用户的一句中文话。旧版一律「已断开（异常）」，这里把每一类分开说。 */
internal fun vncDisconnectCopy(reason: VncDisconnectReason): String = when (reason) {
    VncDisconnectReason.LOCAL_NETWORK -> "已断开 · 本机网络不可达（检查 Wi-Fi / 蜂窝 / 代理）"
    VncDisconnectReason.LOCAL_LINK -> "已断开 · 到网关的链路中断（本机网络抖动）"
    VncDisconnectReason.UPSTREAM -> "已断开 · 上游关闭（m1 / 网关的链路断了）"
    VncDisconnectReason.AUTH_EXPIRED -> "已断开 · 登录已过期（重新打开远程桌面换票）"
    VncDisconnectReason.SERVER_REJECTED -> "已断开 · 服务端拒绝了这次连接（请稍后重试）"
    VncDisconnectReason.UNKNOWN -> "已断开 · 原因未知（对端未给关闭码）"
}

/**
 * 本机是否有**可用**网络。只看 `NET_CAPABILITY_VALIDATED`：连上了 Wi-Fi 但走不出去（热点无出口、
 * 代理挂了）不算「有网」——那正是远程桌面断线的常见本机原因，判成 online 会把归因甩给上游。
 *
 * 拿不到系统服务时返回 true（保守：不把「未知」说成「本机网络」）。
 */
internal fun deviceOnline(ctx: Context): Boolean = runCatching {
    val cm = ctx.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager ?: return true
    val network = cm.activeNetwork ?: return false
    val caps = cm.getNetworkCapabilities(network) ?: return false
    caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) &&
        caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
}.getOrDefault(true)

/**
 * document-start 注入脚本：把 WebSocket 包一层记下关闭码，页面状态栏一旦出现「已断开」就把
 * WS 关闭码交给宿主归因（本机网络事实由宿主读，见 `HLBridge.vncDisconnect`），再把状态栏换成
 * 宿主返回的人话。只在远程桌面那两格里注入（见 `MiniApps.kt`）。
 *
 * 为什么不改页面 `gw/vnc/index.html`：那是网关下发的共享资产（浏览器里也跑），而「本机网络」
 * 这一半事实只有宿主拿得到；由宿主注入既不动共享资产，也让两端处理一致。
 *
 * 不依赖页面内部变量（`rfb` / `setStatus` 都在模块作用域里，够不到），只认页面**一定**会写的
 * 那块 DOM（`#status`）和全局 `WebSocket`。
 */
internal val VNC_DISCONNECT_INJECTION = """
(function () {
  if (window.__hlVncReasonHook) return;
  window.__hlVncReasonHook = true;
  var state = { last: null, applied: false, connected: false };
  // 页面（浏览器里直接开）没有桥：什么都不做，让页面保留自己的兜底文案，不编造原因。
  function ask(code) {
    return new Promise(function (resolve) {
      var h = window.hermeslink;
      if (!h || typeof h.vncDisconnect !== 'function') { resolve(''); return; }
      try {
        Promise.resolve(h.vncDisconnect({ closeCode: code })).then(
          function (r) { resolve((r && r.text) ? r.text : ''); },
          function () { resolve(''); });
      } catch (e) { resolve(''); }
    });
  }
  // 包一层原生 WebSocket：noVNC 的 disconnect 事件不携带关闭码，只有这里能拿到。
  var Orig = window.WebSocket;
  if (typeof Orig === 'function') {
    var Wrapped = function (url, protocols) {
      var ws = (arguments.length > 1) ? new Orig(url, protocols) : new Orig(url);
      try {
        ws.addEventListener('close', function (ev) {
          state.last = { code: ev.code, reason: ev.reason || '', clean: !!ev.wasClean };
          state.applied = false;
        });
      } catch (e) {}
      return ws;
    };
    Wrapped.prototype = Orig.prototype;
    try {
      Wrapped.CONNECTING = Orig.CONNECTING;
      Wrapped.OPEN = Orig.OPEN;
      Wrapped.CLOSING = Orig.CLOSING;
      Wrapped.CLOSED = Orig.CLOSED;
    } catch (e) {}
    window.WebSocket = Wrapped;
  }
  function apply() {
    var el = document.getElementById('status');
    if (!el) return;
    var text = el.textContent || '';
    if (text.indexOf('已连接') === 0) {
      state.connected = true;
      state.applied = false;
      return;
    }
    if (text.indexOf('已断开') !== 0 || state.applied) return;
    state.applied = true;
    var code = state.last ? state.last.code : null;
    ask(code).then(function (label) {
      if (label) el.textContent = label;
    });
  }
  function watch() {
    var el = document.getElementById('status');
    if (!el) { setTimeout(watch, 300); return; }
    try {
      new MutationObserver(apply).observe(el, { childList: true, characterData: true, subtree: true });
    } catch (e) {}
    apply();
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', watch);
  } else {
    watch();
  }
})();
""".trimIndent()
