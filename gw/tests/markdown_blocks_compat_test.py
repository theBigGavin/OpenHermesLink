"""块树兼容判据（M-429·阶段一）：缺字段＝老客户端行为，未知字段不影响渲染。

Run: .venv/bin/python gw/tests/markdown_blocks_compat_test.py

三条都要有读数：
  ① 老客户端不崩：老客户端解析 meta 只读它认识的键（subkind/card_id/resolved_*/session_key），
     多出来的 blocks 被当未知键忽略 —— 模拟老读取器，断言读数不变；
  ② 未知字段不影响渲染：分享页既有渲染器 markdown.render(text) 看到 blocks 也不受影响（它只吃
     文本），且网关附加块树不改 text、不改任何既有字段；
  ③ 回退路径成立：meta 缺失 / 没有 blocks / blocks 为空时，客户端按"没有块树"回退本地解析（M-430）。
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "gw"))

from hermeslink_gateway import markdown_blocks as mb  # noqa: E402
from hermeslink_gateway import markdown  # noqa: E402

APP_PY = ROOT / "gw/hermeslink_gateway/app.py"

FAILS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"{'PASS' if cond else 'FAIL'}  {name}{(' — ' + detail) if detail else ''}")
    if not cond:
        FAILS.append(name)


def old_client_meta_read(meta):
    """老客户端读 meta 的方式：只取它认识的键（源码：ApprovalCards.kt / CardView.swift /
    DecisionPanel.swift 里的 optString/下标）。多出来的键它看不见。"""
    if not meta:
        return None
    return {
        "subkind": meta.get("subkind"),
        "card_id": meta.get("card_id"),
        "session_key": meta.get("session_key"),
        "resolved_value": meta.get("resolved_value"),
        "resolved_choice": meta.get("resolved_choice"),
    }


def client_blocks(frame):
    """客户端取块树：没有就从 None 回退本地解析（M-430）。"""
    meta = frame.get("meta") or {}
    blocks = meta.get("blocks")
    return blocks if blocks else None


def main() -> int:
    text = "## 标题\n\n| a | b |\n| --- | --- |\n| 1 | 2 |"

    print("[1] 网关附加块树：不改 text、不改既有字段（纯新增）")
    frame_without = {"op": "message", "direction": "node", "kind": "message", "text": text}
    meta = mb.with_blocks(None, text)
    frame_with = dict(frame_without, meta=meta)
    check("text 原样", frame_with["text"] == text)
    check("既有字段一个不动", all(frame_with[k] == v for k, v in frame_without.items()))
    check("meta.blocks 是块树", isinstance(frame_with["meta"]["blocks"], list)
          and frame_with["meta"]["blocks"][0]["type"] == "heading")
    check("可 JSON 序列化", json.dumps(frame_with, ensure_ascii=False).count("heading") >= 1)

    print("[2] 卡片/审批既有 meta 键不被块树覆盖")
    card_meta = {"card_id": "c1", "session_key": "s1", "subkind": "model"}
    merged = mb.with_blocks(card_meta, text)
    check("card_id 保留", merged["card_id"] == "c1")
    check("session_key 保留", merged["session_key"] == "s1")
    check("subkind 保留", merged["subkind"] == "model")
    check("并进 blocks", "blocks" in merged)
    check("不原地改入参", "blocks" not in card_meta)

    print("[3] 老客户端不崩：读 meta 结果与有没有 blocks 无关")
    check("有 blocks == 无 blocks（老读取器）",
          old_client_meta_read(card_meta) == old_client_meta_read(merged),
          json.dumps(old_client_meta_read(merged), ensure_ascii=False))
    check("无 meta 不崩", old_client_meta_read(None) is None)

    print("[4] 未知字段不影响渲染：既有渲染器只吃文本")
    check("分享页渲染不受 blocks 影响",
          markdown.render(text) == markdown.render(frame_with["text"]),
          markdown.render(text)[:60])

    print("[5] 回退路径：缺字段 / 空块树 → 按老行为（回退本地解析）")
    check("无 meta → 无块树", client_blocks(frame_without) is None)
    check("meta 无 blocks → 无块树", client_blocks({"meta": {"card_id": "c"}}) is None)
    check("blocks 为空 → 无块树", client_blocks({"meta": {"blocks": []}}) is None)
    check("空文本不产生块树", mb.with_blocks(None, "") is None)
    check("None 文本不产生块树", mb.with_blocks(None, None) is None)
    check("空文本 meta 原样", mb.with_blocks(card_meta, "") == card_meta)

    print("[6] 附加点确实在网关消息下发处（防静默断链）")
    src = APP_PY.read_text()
    check("app.py 调用了 markdown_blocks.with_blocks", "markdown_blocks.with_blocks" in src)
    check("块树进了 message 帧 meta", '"meta": message_meta' in src)

    print(f"\n{'✅ ALL PASS' if not FAILS else '❌ FAILURES: ' + ', '.join(FAILS)}")
    return 0 if not FAILS else 1


if __name__ == "__main__":
    raise SystemExit(main())
