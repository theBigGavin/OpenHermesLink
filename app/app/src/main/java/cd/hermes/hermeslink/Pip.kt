package cd.hermes.hermeslink

import androidx.compose.runtime.mutableStateOf

/**
 * 当前 Activity 是否处在画中画（"浮窗"）状态。
 *
 * 用全局状态而不是把参数一路传下去：PiP 的切换来自 Activity 回调（onPictureInPictureModeChanged），
 * 而读它的是小程序页的顶栏 —— 中间隔着导航栈，传参会污染一串不相干的签名。
 */
object Pip {
    val active = mutableStateOf(false)
}
