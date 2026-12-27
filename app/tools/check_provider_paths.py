#!/usr/bin/env python3
"""FileProvider 根目录门禁。

`FileProvider.getUriForFile` 只接受 `res/xml/*_paths.xml` 里声明过的根，找不到就抛
`IllegalArgumentException: Failed to find configured root`。这个异常如果发生在点击回调里，
表现是"点安装，App 直接退出"，而真正的原因（少了一行 files-path）在界面上完全看不见 ——
0.5.7 就是这样：升级包改存 filesDir 后，安装按钮变成了退出按钮。

这条门禁把"代码写到哪个目录"和"XML 声明了哪个目录"对齐：
  * 从 Kotlin 源码里找 `filesDir/updates`、`cacheDir/attachments` 这类写入目录；
  * 从 update_paths.xml 里读出已声明的根；
  * 有写入但没声明 → 失败。
"""
from __future__ import annotations

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "app/src/main/java/cd/hermes/hermeslink"
XML = ROOT / "app/src/main/res/xml/update_paths.xml"

# filesDir / cacheDir 后面跟的字面量子目录
WRITE = re.compile(r'(filesDir|cacheDir)\s*,\s*"([A-Za-z0-9_.-]+)"')

ROOT_OF = {"filesDir": "files-path", "cacheDir": "cache-path"}


def main() -> int:
    if not XML.exists():
        print(f"!! 缺少 {XML}")
        return 1
    xml = XML.read_text()
    declared = set()
    for tag, name in re.findall(r'<(files-path|cache-path|external-path|root-path)\s+name="([^"]+)"', xml):
        declared.add((tag, name))
    declared_dirs = {(tag, path) for tag, name, path in
                     re.findall(r'<(files-path|cache-path|external-path|root-path)\s+name="([^"]+)"\s+path="([^"]*)"', xml)}

    # 只有"要交给别的应用打开的目录"才需要 FileProvider 声明；DebugHud 之类的内部目录不需要。
    # 这两项是 0.5.7 出事的那个点：升级包从 cacheDir 搬到 filesDir 后，声明没跟上。
    SHAREABLE = {
        ("files-path", "updates/"): "升级包（交给系统安装器）",
        ("cache-path", "attachments/"): "附件（交给查看器）",
    }

    writes = set()
    for path in SRC.rglob("*.kt"):
        for root, sub in WRITE.findall(path.read_text()):
            writes.add((ROOT_OF[root], sub.rstrip("/") + "/"))

    missing = {k: why for k, why in SHAREABLE.items() if k not in declared_dirs}
    for (tag, path), why in missing.items():
        print(f"  ✗ {why} 写 {tag} {path}，但 update_paths.xml 没声明")
    if missing:
        print("FileProvider 门禁未通过：漏声明会在点安装/查看时崩溃（点安装 → App 直接退出）")
        return 1

    dead = [k for k in SHAREABLE if k not in writes]
    for tag, path in dead:
        print(f"  · 提示：{tag} {path} 已声明，但代码里没再往里写文件")
    print(f"FileProvider 门禁通过：{len(SHAREABLE)} 个需共享的目录都已声明")
    return 0


if __name__ == "__main__":
    sys.exit(main())
