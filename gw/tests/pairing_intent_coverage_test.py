#!/usr/bin/env python3
"""pairing_intent_coverage_test — device_pairing_intent 的「远端靶 = 显式未覆盖」口径自检（G-301）。

为什么要有它：远端靶下 `device_pairing_intent` 以前打一行 `SKIP`(77)，在受保护扫里它与「设计上
允许跳过的门禁」（device_gw_restart 未 opt-in）长得一样 —— 覆盖就**静默**少一条
（run 20261116-171317-520e）。本判据把两条口径钉成可复跑的读数：

  ① 远端靶必须打出**确定的 UNCOVERED 读数**（靶 + 原因 + coverage=LOST）并返回 78（不是 77）；
  ② 「设备拨的是指定网关」这条断言在**意图字段被破坏**（设备拨了别的网关）时必须判 False ——
     2026-11-04 实测的假绿形状（redeem 200，设备却拨了生产直连）。

本判据不碰设备、不读网关 env：① 在门禁 import 前就返回，② 是纯函数比较。
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
GATE = HERE / "device_pairing_intent.py"
RUNNER = HERE / "run_device_gates.sh"
fails = 0

# 跑器夹具的传输层替身：不碰真设备/真 adb，只回答跑器需要的那几条读数。
DEVHOST_STUB = '''\
def device_present():
    return True


def shell(cmd, timeout=120):
    if "health.xml" in cmd:
        return "health.xml\\n"
    if "boot_completed" in cmd:
        return "1\\n"
    if "logcat" in cmd:
        return "linked (hello.ack)\\n"
    if "devices" in cmd:
        return "emulator-5554\\tdevice\\n"
    return ""


def run(cmd, timeout=120):
    import types
    return types.SimpleNamespace(stdout=shell(cmd), stderr="", returncode=0)
'''
UNCOVERED_GATE = '''\
import sys
print("UNCOVERED  device_fake_uncovered — coverage LOST: fixture")
print("  target=HERMESLINK_DEV_HOST=fake@host HERMESLINK_DEV_SERIAL=x")
print("  reason=remote_device_host: fixture")
sys.exit(78)
'''


def check(label: str, ok: bool, detail: str = "") -> None:
    global fails
    print(f"{'PASS' if ok else 'FAIL'}  {label}" + (f" — {detail}" if detail else ""), flush=True)
    if not ok:
        fails += 1


def load_gate():
    spec = importlib.util.spec_from_file_location("dpi_under_test", GATE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check_runner_counts_uncovered() -> None:
    """③ 受保护扫（run_device_gates.sh）必须把 rc=78 单独报成 UNCOVERED，并让它离开覆盖集合
    （不写 gate_results.jsonl）—— 账本据此判 incomplete（覆盖不足），而不是绿。

    跑器在临时目录里跑，目的是能确定地复现「一道未覆盖 + 一道通过」。**唯一**的改动是把
    硬编码的被测树 venv 解释器换成本测试能调用的 python3（沙箱/工位里那份 venv 不一定在）；
    rc 分类（77 / 78 / 红）与 summary/exit 逻辑原样保留 —— 那正是被测的东西。
    """
    marker = "PY=/home/user/hermes_space/hermeslink/.venv/bin/python\n"
    text = RUNNER.read_text()
    if marker not in text:
        check("runner interpreter line is where this test expects it", False,
              "run_device_gates.sh 的 PY= 行变了；这个夹具要跟着改（否则测的不是跑器）")
        return
    tmp = Path(tempfile.mkdtemp(prefix="pairing_intent_cov."))
    try:
        (tmp / "run_device_gates.sh").write_text(text.replace(marker, 'PY="$(command -v python3)"\n', 1))
        (tmp / "devhost.py").write_text(DEVHOST_STUB)
        (tmp / "device_ui.py").write_text("def screen():\n    return ''\n\n\ndef ui(*a, **k):\n    return ''\n")
        (tmp / "device_gate_apk_provenance.py").write_text("import sys\nsys.exit(0)\n")
        # A-376（f591819）起跑器在**进循环之前**还有一道 app_not_prod_guard 前置校验，它调
        # device_app_not_prod.py；夹具缺这个文件时跑器在起跑前 exit 2（不是它被测的 rc 分类），
        # 读数与「78 单独计成 UNCOVERED」无关（2026-11-30 实测 1.6s 红，非超时）。补一个 rc=0 的
        # 替身，让跑器走到被测的循环。
        (tmp / "device_app_not_prod.py").write_text("import sys\nprint('PASS  app not prod')\nsys.exit(0)\n")
        (tmp / "device_fake_uncovered.py").write_text(UNCOVERED_GATE)
        (tmp / "device_fake_ok.py").write_text("import sys\nprint('PASS  fake ok')\nsys.exit(0)\n")
        env = dict(os.environ)
        # 清掉跑器的「自我 pin 标记」（M-914）。受保护扫 run_device_gates.sh:20-30 在 re-exec 时把
        # GATE_RUNNER_PINNED=1 / GATE_SELF_DIR=<真实 gw/tests> 导出给子进程。本测试被**外层完整扫**
        # 拉起（nightly-20261212-030204）时继承这两个变量 → 内层跑器见 GATE_RUNNER_PINNED 已设，
        # **跳过自己的 pin**、直接 `cd "$GATE_SELF_DIR"`（外层那棵树的 gw/tests）→ 跑起**真的整套
        # 设备门禁**而不是本 tmp 夹具，180s 上限必然超时（读数 rc=1 393s，issue #1072）。清掉后内层
        # 跑器在 tmp 里自我 pin，复现/验证见 gw/tests/M-914-android-9-20261212.md。
        for _k in ("GATE_RUNNER_PINNED", "GATE_SELF_DIR"):
            env.pop(_k, None)
        env.update({"CHUNK_SIZE": "0", "GATE_RETRY": "0"})
        proc = subprocess.run(["bash", "run_device_gates.sh"], cwd=str(tmp), capture_output=True,
                              text=True, timeout=180, env=env)
        out = proc.stdout + proc.stderr
        check("runner reports the rc=78 gate as UNCOVERED", "UNCOVERED" in out)
        check("runner counts uncovered separately from failed",
              "uncovered gates: 1" in out and "failed gates: 0" in out)
        # 覆盖丢失去向：**不写** gate_results.jsonl —— 账本按它数「执行了几道」，少一条 → covered_n
        # 比 expect_n 少一 → 受保护扫判 incomplete（覆盖不足），不是绿。
        records = [json.loads(ln) for ln in (tmp / "gate_results.jsonl").read_text().splitlines() if ln.strip()]
        recorded = {r.get("name") for r in records}
        check("uncovered gate is NOT counted as a covered gate (absent from gate_results.jsonl)",
              "device_fake_uncovered" not in recorded, f"recorded={sorted(recorded)}")
        check("the passing gate is still counted (coverage is short by exactly one)",
              "device_fake_ok" in recorded, f"recorded={sorted(recorded)}")
        check("runner exit stays 0 (not red: red would open a misleading product P1)", proc.returncode == 0,
              f"rc={proc.returncode}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    # ① 远端靶：从子进程跑真门禁，断言的是它对外暴露的读数与退出码（不是内部实现）。
    env = dict(os.environ)
    env["HERMESLINK_DEV_HOST"] = "gavin@devbox"
    env["HERMESLINK_DEV_SERIAL"] = "emulator-5554"
    proc = subprocess.run([sys.executable, str(GATE)], capture_output=True, text=True, timeout=60, env=env)
    out = proc.stdout + proc.stderr
    check("remote target returns 78 (UNCOVERED), not 77 (SKIP)", proc.returncode == 78,
          f"rc={proc.returncode}")
    check("remote target prints an explicit UNCOVERED line", "UNCOVERED" in proc.stdout)
    check("UNCOVERED reading names the target host", "HERMESLINK_DEV_HOST=gavin@devbox" in out)
    check("UNCOVERED reading marks the coverage as lost", "coverage LOST" in out)
    first = proc.stdout.strip().splitlines()[0] if proc.stdout.strip() else ""
    check("remote target no longer emits a bare SKIP verdict", not first.startswith("SKIP"),
          f"first line: {first or '<empty>'}")

    # ② 端点断言：破坏意图字段（设备拨了别的网关）必须能红。
    mod = load_gate()
    named = mod.dialled_named_gateway("https://staging.example.com", "https://staging.example.com/ direct=false")
    tampered = mod.dialled_named_gateway("https://staging.example.com", "https://203.0.113.10:50191 direct=true")
    empty = mod.dialled_named_gateway("https://staging.example.com", "")
    check("endpoint assertion passes for the named gateway", named is True, f"named={named}")
    check("endpoint assertion goes RED when the device dials another gateway", tampered is False,
          f"tampered={tampered}")
    check("endpoint assertion goes RED when the device chose no endpoint", empty is False, f"empty={empty}")

    # ③ 受保护扫的记账：rc=78 必须单独计成 UNCOVERED，并把这一轮判成非绿。
    check_runner_counts_uncovered()

    print(f"fails={fails}", flush=True)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
