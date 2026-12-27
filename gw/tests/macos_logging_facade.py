#!/usr/bin/env python3
"""macos_logging_facade —— 治理仓门禁壳期望的本体路径（gw/tests/macos_logging_facade.py）。

ops/checks/macos_logging_facade.sh（治理仓，M-702 批量壳）把本体定在 $WT/gw/tests/macos_logging_facade.py。
判据逻辑只有一份，在产品侧 `macos/tools/check_logging_facade.py`（① 门面唯一出口 / ② 散落 print 计数=0 /
③ release 编译开关 / ④ 诊断可导出，--selftest 能红能绿）。本文件只做**定位**：把扫描根钉到被测树的
`macos/Sources`（判据本体默认按自身位置推 src，挪到 gw/tests 会扫错），再转发到那份唯一判据。
不重写断言、不放宽阈值（幂等：同一被测树每次读数一致）。
"""
import os
import pathlib
import runpy

here = pathlib.Path(__file__).resolve()          # <repo>/gw/tests/macos_logging_facade.py
repo = here.parents[2]                            # <repo>
os.environ.setdefault("HL_LOG_SRC", str(repo / "macos" / "Sources"))
runpy.run_path(str(repo / "macos" / "tools" / "check_logging_facade.py"), run_name="__main__")
