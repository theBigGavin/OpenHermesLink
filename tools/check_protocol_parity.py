#!/usr/bin/env python3
"""协议一致性门禁。

三道检查，任何一道红都说明"三端对同一份契约的理解已经不一致"：

1. **生成物与契约同步** —— `tools/gen_protocol.py --check`。有人手改了生成代码，或改了
   `protocol.json` 忘了重新生成，这里立刻红。
2. **fixture 符合契约** —— 每个 fixture 只能出现 schema 声明过的字段，必填字段必须在，
   类型与枚举要合法。未知字段报错（不是为了严格而严格：Kotlin/Swift 客户端会静默忽略未知
   字段，只有在这里才能发现"网关加了字段、schema 没加"）。
3. **Python 往返一致** —— 用生成的解析器读 fixture，再写回，结果必须与 fixture 逐字段相同。
   这是"解析器真的按契约工作"的实证，而不是"文件生成了"。

Kotlin 与 Swift 侧用同一批 fixture 各跑一遍往返（`ProtocolFixtureTest` / `ProtocolFixtureTests`），
两边都断言"解析后写回 == fixture"，于是三种语言对齐到同一组字节。

用法：`python3 tools/check_protocol_parity.py`
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT / "protocol/protocol.json"
FIXTURES = ROOT / "protocol/fixtures"

sys.path.insert(0, str(ROOT / "gw"))
from hermeslink_gateway import protocol_generated as P  # noqa: E402

SCALARS = {"string", "int", "long", "bool"}


def parse_type(t: str) -> dict:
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


def check_type(value, d: dict, types: dict, path: str, errs: list[str]) -> None:
    k = d["kind"]
    if value is None:
        if not d["optional"] and k != "array":
            errs.append(f"{path}: 必填字段为 null")
        return
    if k == "any":
        return  # 任意 JSON：形状由业务决定，契约只保证"键存在"
    if k in ("string", "literal"):
        if not isinstance(value, str):
            errs.append(f"{path}: 期望 string，实际 {type(value).__name__}")
        elif k == "literal" and value != d["value"]:
            errs.append(f"{path}: 期望字面量 {d['value']!r}，实际 {value!r}")
    elif k in ("int", "long"):
        if isinstance(value, bool) or not isinstance(value, int):
            errs.append(f"{path}: 期望整数，实际 {type(value).__name__}")
    elif k == "bool":
        if not isinstance(value, bool):
            errs.append(f"{path}: 期望 bool，实际 {type(value).__name__}")
    elif k == "enum":
        if value not in d["values"]:
            errs.append(f"{path}: {value!r} 不在枚举 {d['values']} 中")
    elif k == "array":
        if not isinstance(value, list):
            errs.append(f"{path}: 期望数组，实际 {type(value).__name__}")
            return
        for i, item in enumerate(value):
            check_type(item, d["item"], types, f"{path}[{i}]", errs)
    elif k == "ref":
        if not isinstance(value, dict):
            errs.append(f"{path}: 期望对象，实际 {type(value).__name__}")
            return
        check_object(value, types[d["name"]]["fields"], types, path, errs)


def check_object(obj: dict, fields: dict, types: dict, path: str, errs: list[str]) -> None:
    for name, spec in fields.items():
        d = parse_type(spec)
        if name not in obj:
            if not d["optional"] and d["kind"] != "array":
                errs.append(f"{path}.{name}: 缺少必填字段")
            continue
        check_type(obj[name], d, types, f"{path}.{name}", errs)
    known = set(fields)
    for name in obj:
        if name not in known:
            errs.append(f"{path}.{name}: 契约里没有这个字段（网关加了字段？schema 忘了加？）")


def normalize(value):
    """去掉 null、丢掉空对象，只保留 schema 声明过的字段；用于与 fixture 对比。"""
    if isinstance(value, dict):
        return {k: normalize(v) for k, v in sorted(value.items()) if v is not None}
    if isinstance(value, list):
        return [normalize(v) for v in value]
    return value


def main() -> int:
    failures = 0
    schema = json.loads(SCHEMA_PATH.read_text())
    types = schema["types"]
    frames, http = schema["frames"], schema["http"]
    # 与 gen_protocol.py 的 RENAMES 保持一致：`error` 帧不叫 `Error`（会遮住 kotlin.Error）
    renames = {"error": "ErrorFrame", "message": "MessageFrame"}
    def cls(name: str) -> str:
        return renames.get(name, "".join(p[:1].upper() + p[1:]
                                         for p in name.replace(".", "_").split("_")))

    cls_of = {name: cls(name) for name in frames}
    cls_of.update({name: cls("http_" + name) for name in http})
    cls_of.update({"http_" + n: "Http" + "".join(p[:1].upper() + p[1:] for p in n.split("_")) for n in http})

    # 1) 生成物是否与契约同步
    gen = subprocess.run([sys.executable, str(ROOT / "tools/gen_protocol.py"), "--check"],
                         capture_output=True, text=True)
    print(gen.stdout.strip() or gen.stderr.strip())
    if gen.returncode != 0:
        failures += 1

    # 2) + 3) fixture 校验与往返
    seen = set()
    checked = 0
    # 同一端点可能有多种真实形状（android 与 macos 的 app-version 历史字段名不同），
    # fixture 用后缀区分，但都按同一份 schema 校验。
    aliases = {"app_version_macos": "app_version"}

    for path in sorted(FIXTURES.glob("*.json")):
        name = aliases.get(path.stem, path.stem)
        if name in frames:
            spec, cls_name, kind = frames[name], cls_of[name], "frame"
        elif name in http:
            spec, cls_name, kind = http[name], cls_of["http_" + name], "http"
        else:
            print(f"  ✗ {path.name}: 契约里没有对应的帧或 HTTP 端点")
            failures += 1
            continue
        seen.add(name)
        body = json.loads(path.read_text())
        errs: list[str] = []
        check_object(body, spec["fields"], types, path.name, errs)
        if errs:
            failures += 1
            print(f"  ✗ {path.name}: {len(errs)} 处不符合契约")
            for e in errs[:4]:
                print("      " + e)
            continue

        parser = getattr(P, cls_name, None)
        if parser is None:
            print(f"  ✗ {path.name}: 生成的 Python 里没有 {cls_name}")
            failures += 1
            continue
        try:
            round_trip = normalize(parser.from_dict(body).to_dict())
        except Exception as exc:  # noqa: BLE001 - 生成的解析器可能抛任何异常
            print(f"  ✗ {path.name}: Python 解析失败 {type(exc).__name__}: {exc}")
            failures += 1
            continue
        if round_trip != normalize(body):
            failures += 1
            diff = {k for k in set(round_trip) | set(normalize(body))
                    if round_trip.get(k) != normalize(body).get(k)}
            print(f"  ✗ {path.name}: Python 往返不一致，字段 {sorted(diff)}")
            continue
        checked += 1

    missing = sorted((set(frames) | set(http)) - seen)
    if missing:
        print(f"  ! 没有 fixture 覆盖：{', '.join(missing)}（不阻塞，但建议补）")

    print(f"协议门禁：fixture {checked}/{len(list(FIXTURES.glob('*.json')))} 往返一致，"
          f"{len(frames)} 帧 / {len(http)} HTTP 端点，失败 {failures} 项")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
