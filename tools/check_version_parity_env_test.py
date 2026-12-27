#!/usr/bin/env python3
"""`check_version_parity.py` 发版链 [S1] 环境面（#194）的红/绿/SKIP 自证。

为什么要有：门禁 (d) 的三态（缺依赖 → SKIP、存在但不合规 → FAIL、合规 → 绿）是它存在的全部
理由；只跑产品仓默认环境只能看到其中一态（沙箱里是 SKIP，宿主上是绿），证明不了另两态。这里在
临时目录里造三种环境、用临时 HOME 隔离，直接跑门禁本体拿 rc 与输出行：

  1. 缺依赖（无备份目录、无 gw.env）           → rc=0，两条 `SKIP [S1] …`，无 FAIL
  2. 依赖存在但空（备份目录在、没 dump）       → rc=1，`FAIL [S1] backup-drill-fresh`
  3. dump 存在但 0644（对他人可读）            → rc=1（不是只判「在不在」）
  4. 合规（0600 dump + manifest + 新鲜演练）   → rc=0，`backup-drill-fresh ok` + `gw env present`
  5. gw.env 存在（0600）但备份目录缺            → rc=0，备份那条 SKIP，gw 那条是读数

用法：python3 tools/check_version_parity_env_test.py
"""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
SCRIPT = HERE / "check_version_parity.py"

passed = 0
failed = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global passed, failed
    if cond:
        passed += 1
        print(f"  PASS {name}")
    else:
        failed += 1
        print(f"  FAIL {name}{(' — ' + detail) if detail else ''}")


def run_gate(home: pathlib.Path, backup_dir: str | None) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["HOME"] = str(home)
    if backup_dir is None:
        env.pop("HERMESLINK_BACKUP_DIR", None)
        # 指向一个确定不存在的目录（临时 HOME 下）——沙箱里 $HOME 就是空 tmpfs。
        env["HERMESLINK_BACKUP_DIR"] = str(home / "nowhere" / "hermeslink-backups")
    else:
        env["HERMESLINK_BACKUP_DIR"] = backup_dir
    return subprocess.run([sys.executable, str(SCRIPT), "--phase", "post"],
                          capture_output=True, text=True, env=env)


def make_dump(d: pathlib.Path, mode: int, manifest: bool = True, drill: bool = True) -> None:
    d.mkdir(parents=True, exist_ok=True)
    dump = d / "hermeslink-20261116-000000.dump.gpg"
    dump.write_bytes(b"\x00")
    dump.chmod(mode)
    if manifest:
        (d / (dump.name + ".manifest")).write_text("messages=1 sessions=1\n", encoding="utf-8")
    if drill:
        log = d / "restore-drill.log"
        log.write_text("restore drill passed\n", encoding="utf-8")
        os.utime(log, None)  # 现在 = 新鲜


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        base = pathlib.Path(td)

        # 1. 缺依赖（沙箱口径）：SKIP，不判红。
        r = run_gate(base / "home_nodeps", None)
        check("缺依赖 rc=0（不判红）", r.returncode == 0, r.stdout + r.stderr)
        check("缺依赖 打印 SKIP [S1] backup-drill-fresh",
              "SKIP [S1] backup-drill-fresh" in r.stdout, r.stdout)
        check("缺依赖 打印 SKIP [S1] gw-env-present",
              "SKIP [S1] gw-env-present" in r.stdout, r.stdout)
        check("缺依赖 没有 FAIL 行", "✗ FAIL" not in r.stdout, r.stdout)

        # 2. 假依赖：目录存在但没有 dump → FAIL（证明 SKIP 只在真缺依赖时出现）。
        empty = base / "empty_backups"
        empty.mkdir(parents=True)
        r = run_gate(base / "home_empty", str(empty))
        check("假依赖（空目录）rc=1", r.returncode == 1, r.stdout + r.stderr)
        check("假依赖 打印 FAIL [S1] backup-drill-fresh",
              "✗ FAIL [S1] backup-drill-fresh" in r.stdout, r.stdout)

        # 3. 假依赖：dump 在但 0644 → FAIL（不是只判「在不在」）。
        loose = base / "loose_backups"
        make_dump(loose, mode=0o644)
        r = run_gate(base / "home_loose", str(loose))
        check("dump 0644 rc=1", r.returncode == 1, r.stdout + r.stderr)
        check("dump 0644 判「对他人可读」",
              "对他人可读" in r.stdout and "✗ FAIL [S1] backup-drill-fresh" in r.stdout, r.stdout)

        # 4. 合规：0600 dump + manifest + 新鲜通过的演练 + 0600 gw.env → 绿。
        good = base / "good_backups"
        make_dump(good, mode=0o600)
        home_ok = base / "home_ok"
        (home_ok / ".hermes").mkdir(parents=True)
        envf = home_ok / ".hermes/hermeslink-gw.env"
        envf.write_text("HERMESLINK_APP_TOKEN=placeholder\n", encoding="utf-8")
        envf.chmod(0o600)
        r = run_gate(home_ok, str(good))
        check("合规 rc=0", r.returncode == 0, r.stdout + r.stderr)
        check("合规 打印 backup-drill-fresh ok",
              "backup-drill-fresh ok" in r.stdout, r.stdout)
        check("合规 打印 gw env present（只露权限位）",
              "gw env present" in r.stdout and "placeholder" not in r.stdout, r.stdout)

        # 5. gw.env 在、备份目录缺 → 备份 SKIP，gw 是读数；rc=0。
        r = run_gate(home_ok, None)
        check("仅 gw.env 在 rc=0", r.returncode == 0, r.stdout + r.stderr)
        check("仅 gw.env 在：备份 SKIP + gw 读数",
              "SKIP [S1] backup-drill-fresh" in r.stdout
              and "SKIP [S1] gw-env-present" not in r.stdout
              and "gw env present" in r.stdout, r.stdout)

        # 6. 演练太旧 → FAIL（证明读取的是演练时间，不是只有文件存在）。
        stale = base / "stale_backups"
        make_dump(stale, mode=0o600)
        old = time.time() - 20 * 86400
        os.utime(stale / "restore-drill.log", (old, old))
        r = run_gate(base / "home_stale", str(stale))
        check("演练 >8 天 rc=1", r.returncode == 1, r.stdout + r.stderr)
        check("演练 >8 天 点名天数",
              "天前" in r.stdout and "✗ FAIL [S1] backup-drill-fresh" in r.stdout, r.stdout)

    print(f"{passed}/{passed + failed} passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
