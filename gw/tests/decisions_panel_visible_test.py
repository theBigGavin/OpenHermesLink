#!/usr/bin/env python3
"""decisions_panel_visible_test —— 设备扫跑器按 `*_test.py` 选门禁时的入口。

`ops/hlops run --kind gates --gates decisions_panel_visible`（story M-1013 的 verify_cmd）把过滤词
交给产品仓的 `run_device_gates.sh`，它只认 `device_*.py` / `*_test.py`（见其选门循环与 hlopd 的
`expand_requested`）。本判据不驱动设备（在进程内驱动真网关 ingest 处理器 + 假 socket/DB，秒级），
但要在同一批 `--kind gates` 里被跑到，故用一个同名 + `_test.py` 的薄壳转发到唯一的判据本体
`gw/tests/decisions_panel_visible.py`（幂等：同一被测树读数一致；不改断言、不放宽阈值）。

`--kind check` 走治理仓壳 `ops/checks/decisions_panel_visible.sh` → 同一个本体。两条入口、一份逻辑。
"""
import pathlib
import runpy

here = pathlib.Path(__file__).resolve()
runpy.run_path(str(here.with_name("decisions_panel_visible.py")), run_name="__main__")
