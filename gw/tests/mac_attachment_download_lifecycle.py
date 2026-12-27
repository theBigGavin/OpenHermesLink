#!/usr/bin/env python3
"""mac_attachment_download_lifecycle —— 治理仓门禁壳期望的本体路径（gw/tests/mac_attachment_download_lifecycle.py）。

`ops/checks/mac_attachment_download_lifecycle.sh`（治理仓）把本体定在
$WT/gw/tests/mac_attachment_download_lifecycle.py。判据逻辑只有一份，在产品侧
`macos/tools/check_attachment_lifecycle.py`（① 进度可见 / ② 失败原因+可重试 / ③ 断点续传 Range /
④ 后台下载与视图解耦 / ⑤ 单测覆盖四态，`--selftest` 能红能绿）。本文件只做**定位**：把扫描根钉到
被测树的 `macos/`（判据本体默认按自身位置推 src，挪到 gw/tests 会扫错），再转发到那份唯一判据。
不重写断言、不放宽阈值（幂等：同一被测树每次读数一致）。
"""
import os
import pathlib
import runpy

here = pathlib.Path(__file__).resolve()          # <repo>/gw/tests/mac_attachment_download_lifecycle.py
repo = here.parents[2]                            # <repo>
os.environ.setdefault("HL_ATTACH_MACOS", str(repo / "macos"))
runpy.run_path(str(repo / "macos" / "tools" / "check_attachment_lifecycle.py"), run_name="__main__")
