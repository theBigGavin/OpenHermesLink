#!/usr/bin/env python3
"""mac_attachment_download_lifecycle_test —— 设备扫跑器按 `*_test.py` 选门禁时的入口。

`ops/hlops run --kind gates --gates mac_attachment_download_lifecycle` 把过滤词交给产品仓的
`run_device_gates.sh`，它只认 `device_*.py` / `*_test.py`。本判据不驱动设备（纯静态扫 macos 源码 +
单测，秒级），但要在同一批 `--kind gates` 里被跑到，故用一个同名 + `_test.py` 的薄壳转发到唯一的
判据本体 `gw/tests/mac_attachment_download_lifecycle.py`（幂等：同一被测树读数一致；不改断言）。
"""
import pathlib
import runpy

here = pathlib.Path(__file__).resolve()
runpy.run_path(str(here.with_name("mac_attachment_download_lifecycle.py")), run_name="__main__")
