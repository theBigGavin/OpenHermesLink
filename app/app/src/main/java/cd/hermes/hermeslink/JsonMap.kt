package cd.hermes.hermeslink

import org.json.JSONArray
import org.json.JSONObject

/**
 * `JSONObject` → `Map<String, Any?>`。
 *
 * `protocol/` 生成的解析器只吃 Map：`shared/` 这个模块刻意不依赖 Android 与 org.json（它要在
 * 纯 JVM 里编译），所以"把 JSON 解成 Map"这一步留在客户端。放在这里而不是 GatewayApi 内部，
 * 是因为协议边界上每一处都要用它（帧、HTTP 响应、附件元数据）。
 */
internal fun JSONObject.toProtocolMap(): Map<String, Any?> = keys().asSequence().associateWith { key ->
    when (val value = get(key)) {
        is JSONObject -> value.toProtocolMap()
        is JSONArray -> (0 until value.length()).map { i ->
            when (val item = value.get(i)) {
                is JSONObject -> item.toProtocolMap()
                JSONObject.NULL -> null
                else -> item
            }
        }
        JSONObject.NULL -> null
        else -> value
    }
}
