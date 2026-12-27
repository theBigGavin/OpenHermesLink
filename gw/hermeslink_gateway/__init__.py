"""HermesLink gateway package (protocol v1).

Importing this package must stay cheap: ``hermeslink_gateway`` is a **namespace**
for many submodules (``handoff_signal``、``markdown``、``markdown_blocks`` …) that are
pure stdlib code, and the pure-function judges (e.g. ``gw/tests/handoff_signal_test.py``)
import them with no gateway runtime deps installed.

以前这里在包级 ``from .app import …``：任何 ``import hermeslink_gateway.handoff_signal``
都会连带执行 ``app.py`` → ``import aiohttp``。于是「跑纯函数的判据」在**没有安装网关依赖**
的解释器下（工位 worktree 没有 ``.venv``，退回系统 python）直接 ``ModuleNotFoundError``，
看起来像产品坏了（2026-12-03 M-828，run 20261203-143318-c76d fails=1）。

这里改成 PEP 562 懒加载：只有真正访问 ``Gateway``/``Settings``/… 时才拉对应的重模块，
纯子模块的 import 不再被牵连。``from hermeslink_gateway import markdown`` 这类子模块 import
照旧由 import 系统处理（``__getattr__`` 对未登记名字抛 ``AttributeError``）。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # 只给类型检查器看，运行时不导入重模块
    from .app import PROTOCOL_VERSION, Gateway, create_app
    from .config import Settings
    from .hub import Hub, NodeLink
    from .store import Store

__all__ = ["PROTOCOL_VERSION", "Gateway", "create_app", "Settings", "Hub", "NodeLink", "Store"]

#: 公开名字 → 它所在的重模块。访问时才 import。
_LAZY_ATTRS = {
    "PROTOCOL_VERSION": ".app",
    "Gateway": ".app",
    "create_app": ".app",
    "Settings": ".config",
    "Hub": ".hub",
    "NodeLink": ".hub",
    "Store": ".store",
}


def __getattr__(name: str) -> Any:
    module_name = _LAZY_ATTRS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    value = getattr(importlib.import_module(module_name, __name__), name)
    globals()[name] = value  # 缓存，后续访问不再走这里
    return value


def __dir__() -> list[str]:
    return sorted(__all__)
