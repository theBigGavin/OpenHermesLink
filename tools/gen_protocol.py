#!/usr/bin/env python3
r"""从 protocol/protocol.json 生成三端代码：Kotlin（shared）、Swift（macos）、Python（gateway）。

为什么要有这一步：线上契约以前是三份手写实现（Kotlin、Swift、Python 插件），每加一个字段都要
在三个地方各改一次，漏一处就是"某个端收不到/显示不全"。macOS 端踩过的坑（`hello` 里 `\#(sinceSeq)`
插值失效、`optString` 把 null 变成字符串 "null"、时间戳两种形状）本质上都是**同一份契约有三份
理解**。现在契约只有 `protocol.json` 一份，三端代码由它生成。

用法：
  python3 tools/gen_protocol.py           # 重新生成三份文件（写盘）
  python3 tools/gen_protocol.py --check   # 只比对，有漂移则退出码 1（门禁用）
"""
from __future__ import annotations

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCHEMA = ROOT / "protocol/protocol.json"

KT_OUT = ROOT / "shared/src/main/kotlin/cd/hermes/hermeslink/protocol/Protocol.kt"
SWIFT_OUT = ROOT / "macos/Sources/HermesLink/ProtocolGenerated.swift"
PY_OUT = ROOT / "gw/hermeslink_gateway/protocol_generated.py"

SCALARS = {"string", "int", "long", "bool"}


def parse_type(t: str) -> dict:
    """`string?` / `Attachment[]` / `Attachment[]?` / `enum(a,b)` / `literal(x)` → 结构化描述。"""
    optional = t.endswith("?")
    if optional:
        t = t[:-1]
    if t.startswith("literal("):
        return {"kind": "literal", "value": t[8:-1], "optional": optional}
    if t.startswith("enum("):
        return {"kind": "enum", "values": t[5:-1].split(","), "optional": optional}
    if t.endswith("[]"):
        return {"kind": "array", "item": parse_type(t[:-2]), "optional": optional}
    if t == "any":
        return {"kind": "any", "optional": optional}
    if t in SCALARS:
        return {"kind": t, "optional": optional}
    return {"kind": "ref", "name": t, "optional": optional}


def load() -> dict:
    return json.loads(SCHEMA.read_text())


def camel_ok(name: str) -> str:
    return name.replace(".", "_")


# --------------------------------------------------------------------------- Kotlin

KT_TYPES = {"string": "String", "int": "Int", "long": "Long", "bool": "Boolean"}


def kt_type(d: dict, types: dict) -> str:
    k = d["kind"]
    base: str = {
        "any": "Any?", "string": "String", "int": "Int", "long": "Long", "bool": "Boolean",
        "enum": "String", "literal": "String",
    }.get(k) or "String"
    if k == "array":
        base = "List<" + kt_type({**d["item"], "optional": False}, types) + ">"
    elif k == "ref":
        base = d["name"]
    return base + ("?" if d["optional"] else "")


def kt_parse_expr(field: str, d: dict, types: dict) -> str:
    """把 Map 里的值读成目标类型；数字来自 JSON，可能是 Int/Long/Double，统一走 Proto 的窄化函数。"""
    k = d["kind"]
    if k == "any":
        return f'm["{field}"]'
    if k in ("string", "literal"):
        # 必填走 reqStr：空串是合法值（见 reqStr 的注释），可选才用会折叠空串的 str。
        return f'Proto.{"str" if d["optional"] else "reqStr"}(m["{field}"])' + ("" if d["optional"] else ' ?: error("missing {0}")'.format(field))
    if k == "int":
        return f'Proto.int(m["{field}"])' + ("" if d["optional"] else ' ?: error("missing {0}")'.format(field))
    if k == "long":
        return f'Proto.long(m["{field}"])' + ("" if d["optional"] else ' ?: error("missing {0}")'.format(field))
    if k == "bool":
        return f'Proto.bool(m["{field}"])' + ("" if d["optional"] else ' ?: error("missing {0}")'.format(field))
    if k == "enum":
        return f'Proto.{"str" if d["optional"] else "reqStr"}(m["{field}"])' + ("" if d["optional"] else ' ?: error("missing {0}")'.format(field))
    if k == "array":
        item = d["item"]
        if item["kind"] == "ref":
            inner = f'{item["name"]}.parse(Proto.obj(it) ?: emptyMap())'
        elif item["kind"] in ("int", "long"):
            inner = f'Proto.long(it)?.toInt()' if item["kind"] == "int" else 'Proto.long(it)'
        else:
            inner = "Proto.str(it)"
        base = f'Proto.list(m["{field}"]).mapNotNull {{ {inner} }}'
        # 可选数组：字段不存在时给 null，而不是空列表（空列表会丢掉"这一帧没带附件"和
        # "带了一个空附件列表"的区别，网关据此判断是否要回补）。
        return base if not d["optional"] else f'if (m["{field}"] == null) null else {base}'
    if k == "ref":
        # 可选对象：字段不存在时是 null，**不能**拿 emptyMap() 硬解析（会报"缺必填字段"，
        # 而这类帧（比如没有增量补丁的 app_version）本来就是合法的）。
        if d["optional"]:
            return f'Proto.obj(m["{field}"])?.let {{ {d["name"]}.parse(it) }}'
        return f'{d["name"]}.parse(Proto.obj(m["{field}"]) ?: error("missing {field}"))'
    raise SystemExit(f"未支持的 Kotlin 类型：{d}")


def kt_wire_expr(field: str, d: dict) -> str:
    k = d["kind"]
    if k == "array":
        call = "?." if d["optional"] else "."
        if d["item"]["kind"] == "ref":
            return f'"{field}" to {field}{call}map {{ it.toWire() }}'
        return f'"{field}" to {field}'
    if k == "ref":
        return f'"{field}" to {field}?.toWire()'
    return f'"{field}" to {field}'


def gen_kotlin(schema: dict) -> str:
    types = schema["types"]
    out = ['''package cd.hermes.hermeslink.protocol

/**
 * 由 `protocol/protocol.json` 生成，**不要手改**。
 * 改契约：编辑 protocol/protocol.json → `python3 tools/gen_protocol.py` → 三端一起变。
 *
 * 为什么 Kotlin 侧用 `Map<String, Any?>` 而不是某个 JSON 库：`shared/` 这个模块刻意不依赖
 * Android / org.json（它要能在 JVM 客户端里编译），所以生成的解析只吃 Map，由宿主自己把
 * JSON 解成 Map。
 */
object Proto {
    const val VERSION = %d

    // ---- 线上 op 常量（拼错就是"某个端收不到"） -------------------------------------
%s

    internal fun str(v: Any?): String? = when (v) {
        null -> null
        is String -> v.takeIf { it.isNotEmpty() && it != "null" }
        else -> v.toString().takeIf { it.isNotEmpty() && it != "null" }
    }

    /**
     * 必填字符串：**只把缺失/字面量 "null" 当缺**，空串是合法值。
     *
     * 上面的 [str] 把 "" 归一成 null（那是给可选字段的显示语义用的）。必填字段沿用它就会把
     * 合法数据判成缺字段：纯媒体消息的 `text` 就是 ""（网关 `str(frame.get("text") or "")`），
     * 于是每一帧这样的消息都抛 `missing text`，客户端整条掉进逐键回退 —— 2026-11-03 设备上实测
     * 9 条告警、`parseMessage: 行不符合契约`，而字段其实齐全。Python 侧 `_req()` 从来只判缺席，
     * Swift 侧 Codable 也不折叠空串，只有这里不一致。
     */
    internal fun reqStr(v: Any?): String? = when (v) {
        null -> null
        is String -> v.takeIf { it != "null" }
        else -> v.toString().takeIf { it != "null" }
    }

    internal fun long(v: Any?): Long? = when (v) {
        is Int -> v.toLong()
        is Long -> v
        is Double -> v.toLong()
        is String -> v.toLongOrNull()
        else -> null
    }

    internal fun int(v: Any?): Int? = long(v)?.toInt()

    internal fun bool(v: Any?): Boolean? = when (v) {
        is Boolean -> v
        is String -> when (v.lowercase()) { "true" -> true; "false" -> false; else -> null }
        is Int -> v != 0
        else -> null
    }

    internal fun list(v: Any?): List<Any?> = v as? List<Any?> ?: emptyList()

    internal fun obj(v: Any?): Map<String, Any?>? = when (v) {
        is Map<*, *> -> v.entries.associate { it.key.toString() to it.value }
        else -> null
    }
''' % (schema["version"], "\n".join(
        f'    const val OP_{camel_ok(name).upper().replace(".", "_")} = "{name}"' for name in schema["frames"]))]

    def emit_type(name: str, spec: dict) -> str:
        lines = [f"data class {name}("]
        for f, t in spec["fields"].items():
            d = parse_type(t)
            lines.append(f"    val {f}: {kt_type(d, types)},")
        lines[-1] = lines[-1].rstrip(",")
        lines.append(") {")
        lines.append("    fun toWire(): Map<String, Any?> = mapOf(")
        for f, t in spec["fields"].items():
            d = parse_type(t)
            lines.append("        " + kt_wire_expr(f, d) + ",")
        lines.append("    )")
        lines.append("")
        lines.append("    companion object {")
        lines.append("        fun parse(m: Map<String, Any?>): " + name + " = " + name + "(")
        for f, t in spec["fields"].items():
            d = parse_type(t)
            lines.append("            " + f + " = " + kt_parse_expr(f, d, types) + ",")
        lines[-1] = lines[-1].rstrip(",")
        lines.append("        )")
        lines.append("    }")
        lines.append("}")
        return "\n".join(lines)

    body = []
    for name, spec in types.items():
        body.append("\n" + emit_type(name, spec))
    for name, spec in schema["frames"].items():
        body.append(f"\n/** 帧 `{name}` */\n" + emit_type(kt_class_name(name), spec))
    for name, spec in schema["http"].items():
        body.append(f"\n/** HTTP `{spec['method']} {spec['path']}` */\n" + emit_type(kt_class_name("http_" + name), spec))

    def indent(text: str) -> str:
        return "\n".join("    " + line if line.strip() else line for line in text.splitlines())

    out.append("\n    // ---- 契约类型（嵌套在 Proto 内，避免与客户端已有类型撞名） --------------------\n")
    out.append(indent("\n".join(body)))
    out.append("\n}\n")
    return "\n".join(out)


# `error` 帧不能直接生成 `Error` 类：那会遮住 `kotlin.Error`（在同一个包里抛异常时，
# 编译器会去找我们的 data class）。加后缀，三端统一。
RENAMES = {"error": "ErrorFrame", "message": "MessageFrame"}


def kt_class_name(name: str) -> str:
    if name in RENAMES:
        return RENAMES[name]
    parts = name.replace(".", "_").split("_")
    return "".join(p[:1].upper() + p[1:] for p in parts if p)


# --------------------------------------------------------------------------- Swift

SW_TYPES = {"string": "String", "int": "Int", "long": "Int64", "bool": "Bool"}

# Swift 里 `protocol` 是关键字：属性名要加反引号，但 CodingKeys 仍按原名生成（JSON 键不受影响）。
SW_KEYWORDS = {
    "protocol", "class", "struct", "enum", "func", "let", "var", "in", "is", "as", "return",
    "self", "super", "nil", "true", "false", "import", "default", "case", "switch", "extension",
    "where", "guard", "defer", "do", "catch", "throw", "throws", "operator", "subscript",
    "typealias", "init", "deinit", "static", "public", "private", "internal", "open", "final",
    "lazy", "override", "required", "convenience", "inout", "some", "any", "await", "async", "try",
}


def swift_field(name: str) -> str:
    return f"`{name}`" if name in SW_KEYWORDS else name


def swift_type(d: dict) -> str:
    k = d["kind"]
    if k == "array":
        return "[" + swift_type({**d["item"], "optional": False}) + "]" + ("?" if d["optional"] else "")
    base = {"any": "JSONValue", "string": "String", "int": "Int", "long": "Int64", "bool": "Bool",
            "enum": "String", "literal": "String"}.get(k) or d.get("name", "String")
    if k == "any":
        return base + "?"  # JSONValue 已经含 null 分支，但缺键仍需可选
    return base + ("?" if d["optional"] else "")


def gen_swift(schema: dict) -> str:
    out = ['''import Foundation

/// 由 `protocol/protocol.json` 生成，**不要手改**。
/// 改契约：编辑 protocol/protocol.json → `python3 tools/gen_protocol.py`。
///
/// Swift 侧用 Codable 而不是手写解析：字段名与 JSON 完全一致（契约里就是 snake_case），
/// 缺字段在可选类型上自动为 nil —— macOS 端之前手写 `init(from:)` 忘了 `certPins`，
/// 旧凭据文件直接解不出来（表现为"凭据消失"）。生成代码不存在"忘一个字段"这件事。
enum Proto {
    static let version = %d

    enum Op {
%s
    }

''' % (schema["version"], "\n".join(
        f'        static let {camel_ok(n).replace(".", "_")} = "{n}"' for n in schema["frames"]))]

    def emit(name: str, spec: dict) -> str:
        lines = [f"struct {name}: Codable {{"]
        for f, t in spec["fields"].items():
            d = parse_type(t)
            lines.append(f"    let {swift_field(f)}: {swift_type(d)}")
        lines.append("}")
        return "\n".join(lines)

    inner = []
    for name, spec in schema["types"].items():
        inner.append("\n" + emit(name, spec))
    for name, spec in schema["frames"].items():
        inner.append(f"\n/// 帧 `{name}`\n" + emit(kt_class_name(name), spec))
    for name, spec in schema["http"].items():
        inner.append(f"\n/// HTTP `{spec['method']} {spec['path']}`\n" + emit(kt_class_name("http_" + name), spec))

    def indent(text: str) -> str:
        return "\n".join("    " + line if line.strip() else line for line in text.splitlines())

    out.append(indent("\n".join(inner)))
    out.append("}\n")
    return "\n".join(out)


# --------------------------------------------------------------------------- Python

PY_TYPES = {"string": "str", "int": "int", "long": "int", "bool": "bool"}

# Python 关键字不能做属性名：`from`（deliver 帧带这个字段）必须落成 `from_`，
# 而 to_dict 仍然写回原键名 `from` —— 线上字节不能因为语言限制而变。
PY_KEYWORDS = {"from", "class", "import", "global", "lambda", "pass", "raise", "return",
               "in", "is", "not", "and", "or", "if", "else", "elif", "for", "while",
               "try", "except", "finally", "with", "as", "def", "del", "assert", "yield",
               "break", "continue", "nonlocal", "async", "await", "match", "case"}


def py_field(name: str) -> str:
    return name + "_" if name in PY_KEYWORDS else name


def gen_python(schema: dict) -> str:
    out = ['''"""由 `protocol/protocol.json` 生成，**不要手改**。

改契约：编辑 protocol/protocol.json → `python3 tools/gen_protocol.py`。

插件与网关都用这一份解析，避免"网关加了字段、插件没跟上"这种只在某条链路上才暴露的错。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

PROTOCOL_VERSION = %d

OPS = {
%s
}


def _req(d: Dict[str, Any], key: str) -> Any:
    if key not in d or d[key] is None:
        raise ValueError(f"missing required field: {key}")
    return d[key]


def _opt_str(d: Dict[str, Any], key: str) -> Optional[str]:
    v = d.get(key)
    if v is None:
        return None
    s = str(v)
    # 与两端一致：JSON null / 空串 / 字面 "null" 都按"没有"处理
    return None if s in ("", "null") else s


def _opt_int(d: Dict[str, Any], key: str) -> Optional[int]:
    v = d.get(key)
    if v is None or v == "":
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


''' % (schema["version"], "\n".join(
        f'    "{n}": "{n}",' for n in schema["frames"]))]

    def emit(name: str, spec: dict) -> str:
        lines = ["@dataclass", f"class {name}:"]
        req = [(f, t) for f, t in spec["fields"].items() if not parse_type(t)["optional"]]
        opt = [(f, t) for f, t in spec["fields"].items() if parse_type(t)["optional"]]
        if not spec["fields"]:
            lines.append("    pass")
        # 必填字段必须排在带默认值的字段前面，否则 dataclass 直接 TypeError。
        for f, t in req + opt:
            d = parse_type(t)
            py_t = "Any" if d["kind"] == "any" else "str" if d["kind"] in ("string", "enum", "literal") else (
                "int" if d["kind"] in ("int", "long") else (
                    "bool" if d["kind"] == "bool" else
                    ("List[" + d["item"]["name"] + "]" if d["kind"] == "array" and d["item"]["kind"] == "ref" else
                     ("List[str]" if d["kind"] == "array" else d.get("name", "Any")))))
            lines.append(f"    {py_field(f)}: {py_t}" + (" = None" if d["optional"] else ""))
        lines.append("")
        lines.append("    @classmethod")
        lines.append(f"    def from_dict(cls, d: Dict[str, Any]) -> \"{name}\":")
        lines.append("        return cls(")
        for f, t in spec["fields"].items():
            d = parse_type(t)
            k = d["kind"]
            if k == "any":
                expr = f"d.get('{f}')"
            elif k in ("string", "enum", "literal"):
                expr = f"str(_req(d, '{f}'))" if not d["optional"] else f"_opt_str(d, '{f}')"
            elif k in ("int", "long"):
                expr = f"int(_req(d, '{f}'))" if not d["optional"] else f"_opt_int(d, '{f}')"
            elif k == "bool":
                expr = f"bool(_req(d, '{f}'))" if not d["optional"] else f"d.get('{f}')"
            elif k == "array":
                if d["item"]["kind"] == "ref":
                    expr = f"[{d['item']['name']}.from_dict(x) for x in (d.get('{f}') or [])]"
                elif d["item"]["kind"] in ("int", "long"):
                    expr = f"[int(x) for x in (d.get('{f}') or [])]"
                else:
                    expr = f"[str(x) for x in (d.get('{f}') or [])]"
            else:  # ref
                inner = f"{d['name']}.from_dict(d['{f}'])"
                expr = inner if not d["optional"] else f"({inner} if d.get('{f}') else None)"
            lines.append(f"            {py_field(f)}={expr},")
        lines.append("        )")
        lines.append("")
        lines.append("    def to_dict(self) -> Dict[str, Any]:")
        lines.append("        out: Dict[str, Any] = {}")
        for f, t in spec["fields"].items():
            d = parse_type(t)
            attr = py_field(f)
            if d["kind"] == "array" and d["item"]["kind"] == "ref":
                lines.append(f"        out['{f}'] = [x.to_dict() for x in self.{attr}]")
            elif d["kind"] == "ref":
                lines.append(f"        out['{f}'] = self.{attr}.to_dict() if self.{attr} else None")
            else:
                lines.append(f"        out['{f}'] = self.{attr}")
        lines.append("        return out")
        return "\n".join(lines)

    for name, spec in schema["types"].items():
        out.append("\n" + emit(name, spec))
    for name, spec in schema["frames"].items():
        out.append(f"\n\n# 帧 `{name}`\n" + emit(kt_class_name(name), spec))
    for name, spec in schema["http"].items():
        out.append(f"\n\n# HTTP `{spec['method']} {spec['path']}`\n" + emit(kt_class_name("http_" + name), spec))
    return "\n".join(out) + "\n"


def main() -> int:
    schema = load()
    files = {
        KT_OUT: gen_kotlin(schema),
        SWIFT_OUT: gen_swift(schema),
        PY_OUT: gen_python(schema),
    }
    check = "--check" in sys.argv
    drift = []
    for path, content in files.items():
        current = path.read_text() if path.exists() else ""
        if current != content:
            drift.append(path)
            if not check:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content)
    if check:
        for p in drift:
            print(f"  ✗ 生成文件与 protocol.json 不一致：{p.relative_to(ROOT)}")
        if drift:
            print("协议门禁未通过：跑 `python3 tools/gen_protocol.py` 重新生成并提交")
            return 1
        print(f"协议门禁通过：三端生成代码与 protocol.json 一致（{len(files)} 个文件）")
        return 0
    print(f"已生成 {len(files)} 个文件" + (f"（变更 {len(drift)} 个）" if drift else "（无变更）"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
