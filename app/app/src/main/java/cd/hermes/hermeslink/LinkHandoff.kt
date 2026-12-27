package cd.hermes.hermeslink

import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/*
 * 交接（handoff）这一块从 Link.kt 搬出来（体量棘轮：Link.kt 只许变小）。
 *
 * 只是逻辑搬走：`handoffState` / `handoffStep` / `handoffNote` / `handoffEnabled` /
 * `handoffModels` / `lastHandoffRefusal` 这些对外可见的状态仍留在 Link.kt（特性锚点
 * `Link.kt:handoffState` 就在那里），这里拿到的只是「怎么驱动这一串步骤」。
 * 每轮运行才用的私有簿记（handoffJobs / handoffPaths / …）跟着这些函数一起搬过来。
 */

/** Handoff: how long the agent gets to produce the document, and the gaps between steps. */
private const val HANDOFF_WRITE_TIMEOUT_MS = 10 * 60_000L
/** Handoff: max wait for the stopped turn to go quiet before sending the instruction anyway. */
private const val HANDOFF_STOP_QUIET_MS = 8_000L
private const val HANDOFF_ROTATE_DELAY_MS = 4_000L
private const val HANDOFF_RESUME_DELAY_MS = 2_000L
private const val HANDOFF_MODEL_DELAY_MS = 3_000L
/** Where handoff documents go; the node writes to the same path. */
private const val HANDOFF_DIR = "/home/user/hermes_space"

/**
 * 用服务端的权威状态对齐本地：会话详情打开时调用。
 *
 * 为什么需要：交接状态是**广播**推来的，而广播只发给当时订阅了这一对的设备。冷启动、
 * 或先停在列表、或刚刚重连的这台机器，都没收到那条 handoff.alert —— 于是页面读到 null，
 * 把"有待交接"显示成"没有待交接"，按钮永远点不了（owner 2026-11-02 实测）。
 * 本设备自己正在跑（handoffStep 有值）时不动它：那是本地更精确的状态。
 */
fun Link.applyHandoffState(node: String, profile: String, state: String?) {
    if (node.isBlank() || profile.isBlank()) return
    val k = "$node/$profile"
    // SnapshotStateMap 的写入与 dismissHandoffAlert 保持一致：直接写，不经过 suspend 的 onMain
    // （这个函数是给界面的 load() 调的，非挂起调用路径上不能再引入一个挂起点）。
    if (handoffStep.containsKey(k)) return
    when (state) {
        null, "", "resolved" -> handoffState.remove(k)
        else -> handoffState[k] = state
    }
}

/** Banner-dismiss = resolve on the server, so it clears on EVERY device, not just this one. */
fun Link.dismissHandoffAlert(node: String, profile: String) {
    handoffState["$node/$profile"] = "resolved"
    scope.launch { runCatching { api?.resolveHandoff(node, profile) } }
}
private val handoffJobs = mutableMapOf<String, Job>()
/** The exact document path this run asked for (per profile). */
private val handoffPaths = mutableMapOf<String, String>()
/** The last `HANDOFF_READY` row handled per profile (one row is handled exactly once). */
private val handoffReadyHandled = mutableMapOf<String, String>()
/** How many "you wrote the wrong path" corrections this run has sent. */
private val handoffCorrections = mutableMapOf<String, Int>()
/** Automated messages this run has sent — a hard budget, so no state bug can flood the chat. */
private val handoffSends = mutableMapOf<String, Int>()

/** The agent reported the document; rotate the session and resume from it. */
private suspend fun Link.onHandoffReady(node: String, profile: String, text: String, rowKey: String) {
    val hkey = "$node/$profile"
    if (handoffStep[hkey] != Link.HandoffStep.WRITING) return
    // One row is handled once. merge() re-reads the same history on every replay/catch-up and
    // cold start, so without this a single completion line re-fires the sequence each pass.
    if (handoffReadyHandled[hkey] == rowKey) return
    handoffReadyHandled[hkey] = rowKey
    handoffJobs.remove(hkey)?.cancel()
    val path = Regex("HANDOFF_READY\\s+(\\S+)").find(text)?.groupValues?.get(1).orEmpty()
    val expected = handoffPaths[hkey]
    if (handoffPathMismatch(expected, path)) {
        // The agent reused an older document's path. Rotating on that would carry the previous
        // run's context into a new session while this run's work is unrecorded — so send it
        // back to the exact path and keep waiting (the write timeout still guards the loop).
        //
        // Bounded on purpose: 0.1.60 shipped this correction without an attempt cap and without
        // backoff, and a model that kept repeating its stale path turned it into a ~1 message/s
        // ping-pong (104 messages, 20:05-20:08). Two corrections, then stop and say so.
        val attempts = (handoffCorrections[hkey] ?: 0) + 1
        handoffCorrections[hkey] = attempts
        DebugLog.add("handoff", "READY with unexpected path $path (expected $expected) attempt=$attempts")
        if (!handoffCorrectionAllowed(attempts)) {
            abortHandoff(
                node,
                profile,
                uiString(R.string.handoff_note_wrong_path, path, attempts),
            )
            return
        }
        onMain { handoffNote[hkey] = uiString(R.string.handoff_note_rewrite, attempts) }
        delay(HANDOFF_CORRECTION_BACKOFF_MS)
        runCatching {
            sendImmediate(
                node, profile,
                "交接文档必须写到这次的指定路径：$expected\n刚才的 $path 不算，请重写到指定路径，完成后最后一行只输出：HANDOFF_READY $expected",
            )
        }
        return
    }
    onMain {
        handoffStep[hkey] = Link.HandoffStep.ROTATING
        handoffNote[hkey] = uiString(R.string.handoff_note_ready)
    }
    runCatching { sendImmediate(node, profile, "/new") }
    delay(HANDOFF_ROTATE_DELAY_MS)
    // The model switch must come AFTER /new: `/model X` applies to the current session only
    // (verified: config.yaml keeps its default), so switching first would be undone by the
    // fresh session. It is a plain message — the core's typed path resolves it.
    // 键是 (node, profile) 复合键、值带 provider（#104）；命令走与手动换模型同一个构造点（#105）。
    val wanted = handoffModels[handoffConfigKey(node, profile)].orEmpty()
    val wantedModel = parseHandoffModel(wanted).second
    if (wanted.isNotBlank()) {
        runCatching { sendImmediate(node, profile, handoffSwitchCommand(wanted)) }
        delay(HANDOFF_MODEL_DELAY_MS)
        DebugLog.add("handoff", "model switch requested: node=$node profile=$profile model=$wantedModel")
    }
    onMain {
        handoffStep[hkey] = Link.HandoffStep.RESUMING
        handoffNote[hkey] = if (wanted.isBlank()) {
            uiString(R.string.handoff_note_resuming)
        } else {
            uiString(R.string.handoff_note_resuming_model, wantedModel)
        }
    }
    val resume = if (path.isBlank()) {
        "读取刚写好的交接文档，先用一句话复述当前目标和下一步，然后继续工作。"
    } else {
        "读取交接文档 $path，先用一句话复述当前目标和下一步，然后继续工作。"
    }
    runCatching { sendImmediate(node, profile, resume) }
    delay(HANDOFF_RESUME_DELAY_MS)
    onMain {
        handoffStep.remove(hkey)
        handoffState[hkey] = "resolved"
        handoffNote[hkey] = uiString(R.string.handoff_note_done)
    }
    // Clear it server-side so every OTHER device's banner drops too.
    runCatching { api?.resolveHandoff(node, profile) }
    handoffReadyHandled.remove(hkey)
    handoffCorrections.remove(hkey)
}

private suspend fun Link.abortHandoff(node: String, profile: String, reason: String) {
    val hkey = "$node/$profile"
    handoffJobs.remove(hkey)?.cancel()
    handoffReadyHandled.remove(hkey)
    handoffCorrections.remove(hkey)
    onMain {
        handoffStep.remove("$node/$profile")
        handoffState["$node/$profile"] = "resolved"
        handoffNote["$node/$profile"] = uiString(R.string.handoff_note_aborted, reason)
    }
    // A failed handoff must not leave every other device stuck on "handled on another device".
    runCatching { api?.resolveHandoff(node, profile) }
    DebugLog.add("handoff", "aborted profile=$profile: $reason")
}

/** Automated steps must not sit in the 10s undo window — they are not user messages. */
private suspend fun Link.sendImmediate(node: String, profile: String, text: String) {
    val hkey = "$node/$profile"
    // Hard budget per run. The individual steps are bounded already, but this is the belt that
    // keeps any future state bug from turning into a message flood.
    val sent = handoffSends[hkey] ?: 0
    if (!handoffSendAllowed(sent)) {
        throw IllegalStateException("handoff send budget exhausted ($sent) — not sending")
    }
    handoffSends[hkey] = sent + 1
    val id = send(node, profile, text)
    runCatching { outboxOrNull()?.fireNow(id) }
}
suspend fun Link.refreshHandoff() {
    val client = api ?: return
    val cfg = runCatching { client.handoffConfig() }.getOrNull() ?: return
    onMain {
        handoffEnabled.value = cfg.first
        handoffModels.clear()
        handoffModels.putAll(cfg.second)
    }
}

suspend fun Link.saveHandoff(enabled: Boolean, models: Map<String, String>): Boolean {
    val client = api ?: return false
    val ok = runCatching { client.setHandoffConfig(enabled, models) }.isSuccess
    if (ok) {
        onMain {
            handoffEnabled.value = enabled
            handoffModels.clear()
            handoffModels.putAll(models)
        }
    }
    return ok
}

/** Model catalogue a node reported (`GET /api/v1/models`), for the per-node handoff config. */
suspend fun Link.modelsFor(node: String): List<Pair<String, List<String>>> =
    api?.models(node).orEmpty()
