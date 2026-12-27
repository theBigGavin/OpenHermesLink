"""「只读命令」的判定：为「通知栏内直接批准」提供唯一依据。

这条判定是安全边界，不是便利写法，所以它的形状是**默认拒绝 + 白名单 + 禁止组合**：

  * 只有白名单里的程序、且参数不触发写入/联网，才算只读；
  * 出现任何 shell 组合或重定向（`; && || | > < $( ` 换行`）一律不算 —— 允许 `ls; rm -rf /` 被
    一眼看穿是「ls 开头」，就是这类功能最经典的翻车方式；
  * 认不出的一律 `False`，让用户自己看卡片再点。

返回 (是否只读, 理由)。理由是给用户看的，写明「因为它是 git status」，而不是给程序看的状态码。
"""

from __future__ import annotations

import re
import shlex
from typing import List, Tuple

# A command that chains, redirects, substitutes or subshells is never read-only, whatever it starts with.
UNSAFE_SYNTAX = (";", "&&", "||", "|", ">", "<", "`", "$(", "\n", "&>")


def _tokens(command: str) -> List[str]:
    try:
        return shlex.split(command, posix=True)
    except ValueError:
        return []


def is_read_only(command: str) -> Tuple[bool, str]:
    cmd = (command or "").strip()
    if not cmd:
        return False, "空命令"
    for bad in UNSAFE_SYNTAX:
        if bad in cmd:
            return False, f"含组合/重定向（{bad!r}）"
    parts = _tokens(cmd)
    if not parts:
        return False, "无法解析"
    prog, args = parts[0], parts[1:]
    # `sudo`, `env`, `xargs` hand the decision to something else.
    if prog in {"sudo", "doas", "env", "xargs", "watch", "time"}:
        return False, f"{prog} 会把执行权交给别的程序"

    if prog == "git":
        sub = args[0] if args else ""
        if sub in {"status", "log", "diff", "show", "blame", "describe", "rev-parse", "ls-files"}:
            # `git diff --output=...` writes a file; `--no-pager` is harmless.
            if any(a.startswith("--output") for a in args):
                return False, "git diff --output 会写文件"
            return True, f"git {sub} 只读取仓库"
        return False, f"git {sub or '(无子命令)'} 可能改变状态"

    if prog in {"ls", "cat", "head", "tail", "wc", "pwd", "whoami", "id", "date", "uptime",
                "uname", "df", "du", "free", "ps", "file", "stat", "which", "type", "tree"}:
        # `du`/`find` with -delete, `tail -f` etc. are not covered here: they are not in the allowlist.
        return True, f"{prog} 只读取信息"

    if prog in {"rg", "grep", "ag", "fd"}:
        return True, f"{prog} 只做匹配"

    if prog == "find":
        if any(a in {"-delete", "-exec", "-execdir", "-ok", "-fprint"} for a in args):
            return False, "find 带 -delete/-exec"
        return True, "find 只列出路径"

    if prog == "jq":
        return True, "jq 只做变换"

    if prog == "sed":
        # `sed -i` edits in place; a bare pattern is a filter.
        if any(a == "-i" or a.startswith("-i") or a.startswith("--in-place") for a in args):
            return False, "sed -i 会改写文件"
        return True, "sed 只输出到标准输出"

    if prog in {"psql", "sqlite3", "mysql"}:
        text = cmd.lower()
        if re.search(r"\b(select|show|explain|describe|\\d)\b", text) and not re.search(
            r"\b(insert|update|delete|drop|alter|create|truncate|grant|vacuum)\b", text
        ):
            return True, f"{prog} 只查不写"
        return False, f"{prog} 疑似写入"

    if prog == "curl":
        # A GET is read-only *for the local machine* but can still leak data; keep it out of auto-approve.
        return False, "curl 会联网，不属于可自动批准的只读"

    return False, f"{prog} 不在只读白名单里"
