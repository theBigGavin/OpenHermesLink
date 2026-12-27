#!/usr/bin/env python3
"""交接的模型重钉命令必须按分隔符解析（story GW-260 / #105 #87）。

为什么有它（实测 2026-11-15 02:25，本机 agent.log）：`_run_handoff` 用
``str.partition("|")`` 解析交接配置里的模型值。无分隔符时 partition 返回
``(整串, "", "")``，于是 ``provider`` 恒真、``model`` 恒空，裸 model id
``deepseek-flash-cloudai`` 生成的是 ``/model  --provider deepseek-flash-cloudai``
（两个连续空格是空槽的指纹），被 Hermes 当未知 provider 拒掉。新会话因此留在
config.yaml 的默认模型上，首轮报
`404 Model 'claude-opus-5-5' is not served by any enabled engine or registered provider`
—— 交接显示「完成」，新会话却是死的。配置里的值就是裸 model id，所以这条路径对每个节点都会踩。

判据只有一条：把配置值喂给**真函数** ``handoff_model_command``（不是复制实现），看它吐什么串。
c 条把改前的 partition 写法内联算一遍，证明本判据真的能识别那条坏串（能红），不是走过场。

    .venv/bin/python gw/tests/handoff_model_switch_test.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

FAILED = []


def check(label, ok, detail=""):
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""))
    if not ok:
        FAILED.append(label)


try:
    from hermeslink_gateway.app import handoff_model_command  # noqa: E402
except Exception as exc:  # noqa: BLE001
    print(f"FAIL  import — 无法导入 handoff_model_command：{exc!r}")
    print("fails=1")
    sys.exit(1)


def partition_version(spec):
    """改前的写法（内联，仅用于反向证明判据能识别坏串）。"""
    provider, _, model = spec.partition("|")
    return f"/model {model} --provider {provider}" if provider else f"/model {model}"


# a. 裸 model → 只有 /model <model>，不得出现 --provider
a = handoff_model_command("deepseek-flash-cloudai")
check("a 裸 model → /model <model>（不含 --provider）",
      a == "/model deepseek-flash-cloudai", repr(a))

# b. provider|model → 两部分各归其位
b = handoff_model_command("q_lqai_cn|deepseek-flash-cloudai")
check("b provider|model → /model <model> --provider <provider>",
      b == "/model deepseek-flash-cloudai --provider q_lqai_cn", repr(b))

# c. 反向证明：改前的 partition 写法产出坏串（两个空格），说明本判据能红
c = partition_version("deepseek-flash-cloudai")
check("c 改前 partition 写法产出坏串（判据能红）",
      c == "/model  --provider deepseek-flash-cloudai", repr(c))

# d. 空/纯空白 → ""；且 a/b 的输出里都不含连续两个空格
d1 = handoff_model_command("") == ""
d2 = handoff_model_command("   ") == ""
d3 = "  " not in a and "  " not in b
check("d 空/纯空白 → 空串，且 a/b 无连续空格", d1 and d2 and d3,
      f"empty={handoff_model_command('')!r} blank={handoff_model_command('   ')!r}")

print(f"\nfails={len(FAILED)}")
sys.exit(1 if FAILED else 0)
