#!/usr/bin/env python3
"""真实读数采集：仪表盘的每一个数字都来自这里跑出来的命令，不来自文档。

为什么不用现成的监控：这个页面要回答的是「v0.2 到哪一步了、哪条门禁证明它」，答案分散在 git、Gradle
测试报告、门禁结果文件、网关数据库和计划文档里。把「计划里写着的状态」当作进度显示是最容易犯的错——
文档会滞后，命令不会。

所有采集都是只读的，带超时；任何一项失败都返回 error 字段而不是 0 顶替（上游失败与真实为零必须分得开）。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO = Path("/home/user/hermes_space/hermeslink")
PLAN = Path("/home/user/hermes_space/hermeslink-v0.2-执行计划-20261024.md")
LATEST_APP = Path("/home/user/.hermes/hermeslink-latest-app.json")
GW_ENV = Path("/home/user/.hermes/hermeslink-gw.env")
UNIT_RESULTS = REPO / "app/app/build/test-results/testDebugUnitTest"
HERE = Path(__file__).resolve().parent
GATE_RESULTS = REPO / "gw/tests/gate_results.jsonl"
ITERATION = REPO / "docs/iteration.json"
PLAN_V04 = REPO / "docs/plan-v0.4.json"
UX_BACKLOG = REPO / "docs/ux-backlog.json"
GW_BASE = os.environ.get("HERMESLINK_GW_BASE", "http://127.0.0.1:8890")


def run(cmd: List[str], cwd: Optional[Path] = None, timeout: int = 20) -> Dict[str, Any]:
    """A command whose failure is reported, never flattened into an empty result."""
    try:
        p = subprocess.run(cmd, cwd=str(cwd or REPO), capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"timeout after {timeout}s", "out": ""}
    except FileNotFoundError:
        return {"ok": False, "error": "command not found", "out": ""}
    return {"ok": p.returncode == 0, "out": p.stdout.strip(), "error": p.stderr.strip()[:400] if p.returncode else None}


def git_state() -> Dict[str, Any]:
    head = run(["git", "rev-parse", "--short", "HEAD"])
    branch = run(["git", "rev-parse", "--abbrev-ref", "HEAD"])
    log = run(["git", "log", "-25", "--date=format:%m-%d %H:%M", "--pretty=format:%h\x1f%ad\x1f%s"])
    dirty = run(["git", "status", "--porcelain"])
    commits = []
    for line in (log.get("out") or "").splitlines():
        parts = line.split("\x1f")
        if len(parts) == 3:
            commits.append({"sha": parts[0], "at": parts[1], "subject": parts[2]})
    return {
        "branch": branch.get("out") or "?",
        "head": head.get("out") or "?",
        "commits": commits,
        "dirty": len([l for l in (dirty.get("out") or "").splitlines() if l.strip()]),
        "error": head.get("error"),
    }


def version_state() -> Dict[str, Any]:
    try:
        d = json.loads(LATEST_APP.read_text())
    except Exception as e:  # noqa: BLE001 - report, do not invent
        return {"error": f"{type(e).__name__}: {e}"}
    published = d.get("published_at") or d.get("at")
    if isinstance(published, (int, float)):
        published = time.strftime("%Y-%m-%d %H:%M", time.localtime(published))
    out: Dict[str, Any] = {"published_at": published}
    out["release"] = {"version": d.get("version_name"), "code": d.get("version_code"), "url": d.get("url")}
    dbg = d.get("debug") or {}
    if isinstance(dbg, dict):
        out["debug"] = {"version": dbg.get("version_name"), "code": dbg.get("version_code"), "url": dbg.get("url")}
    return out


def unit_tests() -> Dict[str, Any]:
    files = sorted(UNIT_RESULTS.glob("TEST-*.xml"))
    if not files:
        return {"error": "no test results on disk (run ./gradlew testDebugUnitTest)", "total": None}
    total = failures = 0
    for p in files:
        text = p.read_text(errors="ignore")
        m = re.search(r'tests="(\d+)"', text)
        total += int(m.group(1)) if m else 0
        for attr in ("failures", "errors"):
            m = re.search(attr + r'="(\d+)"', text)
            failures += int(m.group(1)) if m else 0
    newest = max(p.stat().st_mtime for p in files)
    return {"total": total, "failures": failures, "at": time.strftime("%m-%d %H:%M", time.localtime(newest)),
            "age_minutes": int((time.time() - newest) / 60)}


def gate_results() -> Dict[str, Any]:
    """门禁结果只认 append-only 的结果文件；没有记录就说没有记录。"""
    if not GATE_RESULTS.exists():
        return {"rows": [], "error": "gw/tests/gate_results.jsonl missing — nothing recorded yet"}
    rows = []
    for line in GATE_RESULTS.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    latest: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        latest[r.get("name", "?")] = r
    return {"rows": sorted(latest.values(), key=lambda r: r.get("at", ""), reverse=True)}


def plan_doc() -> Dict[str, Any]:
    if not PLAN.exists():
        return {"error": "plan document missing"}
    text = PLAN.read_text()
    baseline, phases, items = [], [], []
    section = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("## "):
            section = line
            continue
        if not line.startswith("|") or set(line) <= set("|- "):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if section and section.startswith("## 1.") and len(cells) >= 3 and cells[0] not in ("项",):
            baseline.append({"item": cells[0], "reading": cells[1], "source": cells[2]})
        elif section and section.startswith("## 3.") and len(cells) >= 3 and cells[0] != "项":
            items.append({"id": cells[0], "done_when": cells[1], "gate": cells[2]})
    for line in text.splitlines():
        m = re.match(r"^(D\d+[–\-]D?\d*)\s+(R\d)\s+(.+)$", line.strip())
        if m:
            phases.append({"window": m.group(1), "id": m.group(2), "title": m.group(3).strip()})
    return {"baseline": baseline, "items": items, "phases": phases}


def _grep_count(pattern: str, path: str, file_glob: str = "*.kt") -> Optional[int]:
    args = ["grep", "-rn", "--include", file_glob, pattern, str(REPO / path)]
    r = run(args)
    if not r["ok"] and r["error"] and "command not found" in str(r["error"]):
        return None
    return len([l for l in (r["out"] or "").splitlines() if l.strip()])


def probes() -> List[Dict[str, Any]]:
    """进度探针：每条都对应计划 §7 里已经写好的核对命令，结果自带证据串。"""
    out: List[Dict[str, Any]] = []

    def add(id_: str, name: str, status: str, evidence: str) -> None:
        out.append({"id": id_, "name": name, "status": status, "evidence": evidence})

    kt = "app/app/src/main/java/cd/hermes/hermeslink"
    ui_dir = REPO / kt / "ui"

    # R4 承载重构：三步，缺一步就不算完成。组件存在只说明写了代码，界面没改用就等于没做。
    tokens = (ui_dir / "DesignTokens.kt").exists()
    comps = (ui_dir / "Components.kt").exists()
    decl = _grep_count("fun AppBubble(", kt) or 0           # the definition itself
    sites = (_grep_count("AppBubble(", kt) or 0) - decl    # call sites, i.e. screens that use it
    screens_single = (REPO / kt / "Screens.kt").exists()
    steps = [tokens, comps, sites > 0 and not screens_single]
    done_n = sum(1 for x in steps if x)
    if done_n == 3:
        add("R4", "承载重构", "done", f"令牌+组件+界面在用（{sites} 处调用），Screens.kt 已拆")
    elif done_n:
        add("R4", "承载重构", "doing",
            f"{done_n}/3 步：令牌={tokens} 组件={comps} 界面调用={sites} Screens.kt 单文件={screens_single}")
    else:
        add("R4", "承载重构", "todo", "无 ui/ 令牌、无组件")

    # R1 决议队列：以门禁结果为准
    gates = {r["name"]: r for r in gate_results().get("rows", [])}
    q1 = gates.get("queue_test")
    q2 = gates.get("device_queue_nav")
    r1_ok = bool(q1 and q1.get("ok")) and bool(q2 and q2.get("ok"))
    def _score(g: Optional[Dict[str, Any]]) -> str:
        if not g:
            return "未记录"
        total = int(g.get("passed") or 0) + int(g.get("failed") or 0)
        return f"{g.get('passed')}/{total}" + ("" if g.get("ok") else "（红）")

    add("R1", "决议队列", "done" if r1_ok else ("doing" if (q1 or q2) else "todo"),
        f"queue_test={_score(q1)} · device_queue_nav={_score(q2)}")

    # R5 产品化开门：三条门禁全绿才算完（私有默认值 / 手输令牌 / 配对码）
    pt, dp, fr = gates.get("pairing_test"), gates.get("device_pairing"), gates.get("device_first_run")
    trio = [pt, dp, fr]
    green = [g for g in trio if g and g.get("ok")]
    evidence = f"pairing_test={_score(pt)} · device_pairing={_score(dp)} · device_first_run={_score(fr)}"
    if len(green) == 3:
        add("R5", "产品化开门", "done", evidence + "；证书策略已成文（AGENTS.md）")
    elif green:
        add("R5", "产品化开门", "doing", evidence)
    else:
        add("R5", "产品化开门", "todo", evidence)

    # R2 剩余：三条已有设备门禁
    names = ("device_links", "device_typewriter", "device_remote_input")
    have = [n for n in names if (REPO / f"gw/tests/{n}.py").exists()]
    r2 = [gates.get(n) for n in names]
    r2_ok = [g for g in r2 if g and g.get("ok")]
    recorded = [g for g in r2 if g]
    # §13-③（审批通知内批只读类）的门禁叫 device_approval_shade：三格绿不等于 R2 完成。
    notif = gates.get("device_approval_shade")
    if len(r2_ok) == 3 and notif and notif.get("ok"):
        add("R2", "消息区收尾", "done", f"3/3 设备门禁绿 + 通知内批 {_score(notif)}")
    elif recorded:
        add("R2", "消息区收尾", "doing",
            f"{len(r2_ok)}/3 绿（links/typewriter/remote_input）；§13-③ 通知内批未做")
    else:
        add("R2", "消息区收尾", "unrecorded", f"门禁脚本 {len(have)}/3 存在，但结果文件里没有记录")

    # R3：截屏拍板 + 草稿封顶
    secure = _grep_count("FLAG_SECURE", kt)
    add("R3", "清账（截屏等）", "decided",
        f"FLAG_SECURE 命中 {secure} 处（已拍板不启用，可验证性优先）")

    # R6 IA：门禁绿才算完成（四 tab 可达、设置不在 tab、More 两个入口都不是死路）
    dn = gates.get("device_nav")
    if dn and dn.get("ok"):
        add("R6", "IA 换血（四 tab）", "done", f"device_nav={_score(dn)}（Chats/待决/Terminal/More，设置移入 More）")
    elif dn:
        add("R6", "IA 换血（四 tab）", "doing", f"device_nav={_score(dn)}（红）")
    else:
        add("R6", "IA 换血（四 tab）", "todo", "device_nav 无记录")

    # R7 工程件：备份 cron + 恢复演练记录（两条都绿才算，备份本身证明不了能恢复）
    cron = run(["bash", "-lc", "crontab -l 2>/dev/null | grep -c 'hermeslink/gw/tools/backup.sh' || true"])
    n_cron = (cron.get("out") or "0").strip() or "0"
    br = gates.get("backup_restore_test")
    perf_documented = "347 帧" in (REPO / "AGENTS.md").read_text(errors="ignore")
    if n_cron not in ("0", "") and br and br.get("ok") and perf_documented:
        add("R7", "工程件（备份/性能）", "done",
            f"备份 cron + 恢复演练 {_score(br)}；性能基线已入 AGENTS（冷启 738ms、滚动 347 帧 4.03% janky）")
    else:
        add("R7", "工程件（备份/性能）", "doing" if n_cron not in ("0", "") else "todo",
            f"备份 cron 条数 {n_cron}；恢复演练 {_score(br)}")

    # R8 打磨
    haptic = _grep_count("performHapticFeedback", kt)
    add("R8", "打磨（触觉/空态）", "doing" if (haptic or 0) > 0 else "todo",
        f"performHapticFeedback 命中 {haptic} 处")
    return out


def product_state() -> Dict[str, Any]:
    """产品侧的真读数：待决卡片数与会话数，直接问网关（用户看到的和这里看到的是同一个数）。"""
    try:
        token = None
        for line in GW_ENV.read_text().splitlines():
            if line.startswith("HERMESLINK_APP_TOKEN="):
                token = line.split("=", 1)[1].strip()
                break
        if not token:
            return {"error": "no app token in gw env"}
        # Mark ourselves as a read-only collector: the gateway then authenticates with the shared
        # token but does NOT mint a `legacy` device row for us (a dashboard poll is not a phone).
        headers = {"Authorization": f"Bearer {token}", "X-HermesLink-Collector": "dashboard"}
        req = urllib.request.Request(f"{GW_BASE}/api/v1/pending", headers=headers)
        with urllib.request.urlopen(req, timeout=8) as resp:
            pending = json.loads(resp.read())
        req2 = urllib.request.Request(f"{GW_BASE}/api/v1/contacts", headers=headers)
        with urllib.request.urlopen(req2, timeout=8) as resp:
            contacts = json.loads(resp.read()).get("contacts", [])
        return {
            "pending": pending.get("count"),
            "by_profile": pending.get("by_profile"),
            "chats": len(contacts),
            "online": sum(1 for c in contacts if c.get("online")),
        }
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {e}"[:200]}


def gateway_state() -> Dict[str, Any]:
    port = run(["bash", "-lc", "ss -ltn | grep -c ':8890 ' || true"])
    return {"listening": (port.get("out") or "0").strip() not in ("0", ""),
            "base": GW_BASE}


def build_state() -> Dict[str, Any]:
    """看板前端是否落后于源码。

    `dist/` 不入库（字体近 2 MB），所以「改了 App.vue 忘了 npm run build」的页面会一直显示旧读数，
    而这恰恰是最难发现的一类错：数字看着正常，只是昨天的。这里把两边的时间比出来直接报。
    """
    dist = HERE / "dist/index.html"
    if not dist.exists():
        return {"built": False, "stale": True, "detail": "dist/ 不存在，需要 npm run build"}
    src_newest = 0.0
    src_file = None
    for f in list((HERE / "src").glob("**/*")) + [HERE / "index.html", HERE / "vite.config.ts",
                                                  HERE / "package.json"]:
        if f.is_file() and f.stat().st_mtime > src_newest:
            src_newest, src_file = f.stat().st_mtime, f
    built = dist.stat().st_mtime
    stale = src_newest > built + 1
    return {
        "built": not stale,
        "stale": stale,
        "dist_at": time.strftime("%m-%d %H:%M", time.localtime(built)),
        "src_at": time.strftime("%m-%d %H:%M", time.localtime(src_newest)) if src_newest else None,
        "src_file": str(src_file.relative_to(HERE)) if src_file else None,
    }


def iteration_state() -> Dict[str, Any]:
    """The current iteration, and the last sweep as its evidence.

    The plan is read from `docs/iteration.json`, not from the markdown: the MD explains, the JSON is
    the thing the page and the next session read, and neither has to parse prose. The sweep is read
    from the append-only gate file, grouped by the `sweep` id the runner stamps on every row — a
    filtered rerun has its own id and is never reported as "the suite".

    A sweep counts as the suite only if it covered (~70) gates. Anything smaller is labelled as a
    partial pass in `scope`, because "9/9 green" from a targeted rerun says nothing about the suite
    and is exactly the kind of reading that makes a board lie.
    """
    plan: Dict[str, Any]
    try:
        plan = json.loads(ITERATION.read_text())
    except FileNotFoundError:
        plan = {"error": "docs/iteration.json missing — 迭代规划还没落盘"}
    except Exception as e:  # noqa: BLE001
        plan = {"error": f"{type(e).__name__}: {e}"}

    if not GATE_RESULTS.exists():
        return {"plan": plan, "sweep": {"error": "gw/tests/gate_results.jsonl missing"}}
    rows: List[Dict[str, Any]] = []
    for line in GATE_RESULTS.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        row["_at"] = _parse_at(row.get("at"))
        if row["_at"] is not None:
            rows.append(row)
    if not rows:
        return {"plan": plan, "sweep": {"error": "no gate results recorded yet"}}

    # A pass = rows that ran back to back. The runner stamps a sweep id; rows written before that
    # existed (or by a targeted single run) are clustered by time instead: gates inside one pass are
    # never more than a few minutes apart, while the gap between two passes is minutes to hours.
    rows.sort(key=lambda r: r["_at"])
    passes: List[List[Dict[str, Any]]] = []
    for row in rows:
        if passes and (row["_at"] - passes[-1][-1]["_at"]).total_seconds() <= 300:
            passes[-1].append(row)
        else:
            passes.append([row])

    def summarise(pass_rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        last: Dict[str, Dict[str, Any]] = {}
        for r in pass_rows:
            last[r.get("name", "?")] = r
        reds = sorted(n for n, r in last.items() if not r.get("ok"))
        tagged = {r.get("sweep") for r in pass_rows if r.get("sweep")}
        return {
            "id": sorted(tagged)[-1] if tagged else time.strftime("%Y%m%d-%H%M%S", pass_rows[0]["_at"].timetuple()),
            "at": pass_rows[-1].get("at"),
            "gates": len(last),
            "green": len(last) - len(reds),
            "red": len(reds),
            "red_names": reds,
            "seconds": round(sum(float(r.get("seconds") or 0) for r in last.values())),
            "scope": "suite" if len(last) >= 60 else "partial",
            "sweeps": len({r.get("sweep") for r in pass_rows if r.get("sweep")}) or None,
        }

    # The suite reading is the newest pass that actually covered the suite; fall back to the newest
    # pass of any size, labelled "partial" so nobody reads it as the suite.
    suite = [p for p in passes if len({r.get("name") for r in p}) >= 60]
    chosen = suite[-1] if suite else passes[-1]
    return {"plan": plan, "sweep": summarise(chosen), "passes": len(passes)}


def _parse_at(value: Any):
    from datetime import datetime
    if not isinstance(value, str):
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    return None


def roadmap() -> Dict[str, Any]:
    """v0.4 的路线图：迭代顺序、关键路径、以及 backlog 的完成度。

    Both files are the source of truth for the plan (`docs/plan-v0.4.json` — order, dependencies,
    per-story acceptance) and for the measurable backlog (`docs/ux-backlog.json` — probe, current
    value, status). Nothing here is typed in by hand: the page shows what those two files say, and
    "unmeasured" is kept separate from "done" because a plan that counts unmeasured items as finished
    is the same lie as a red gate reported green.
    """
    try:
        plan = json.loads(PLAN_V04.read_text())
    except FileNotFoundError:
        return {"error": "docs/plan-v0.4.json missing"}
    except Exception as e:  # noqa: BLE001
        return {"error": f"{type(e).__name__}: {e}"}
    try:
        backlog = json.loads(UX_BACKLOG.read_text())
    except FileNotFoundError:
        backlog = {"items": [], "error": "docs/ux-backlog.json missing"}
    except Exception as e:  # noqa: BLE001
        backlog = {"items": [], "error": f"{type(e).__name__}: {e}"}

    items = {i.get("id"): i for i in backlog.get("items", [])}
    iterations = []
    for it in plan.get("iterations", []):
        refs = [r for st in it.get("stories", []) for r in st.get("refs", [])]
        open_refs = [r for r in refs if items.get(r, {}).get("status") != "done"]
        iterations.append({
            "id": it.get("id"), "name": it.get("name"), "days": it.get("days"),
            "depends_on": it.get("depends_on", []),
            "stories": len(it.get("stories", [])),
            "open_refs": open_refs,
        })
    status_counts: Dict[str, int] = {}
    pri_counts: Dict[str, int] = {}
    for item in items.values():
        status_counts[item.get("status", "?")] = status_counts.get(item.get("status", "?"), 0) + 1
        pri_counts[item.get("pri", "?")] = pri_counts.get(item.get("pri", "?"), 0) + 1
    return {
        "version": plan.get("version"),
        "decided_at": plan.get("decided_at"),
        "critical_path_days": plan.get("critical_path_days"),
        "iterations": iterations,
        "backlog": {
            "total": len(items),
            "status": status_counts,
            "pri": pri_counts,
            "error": backlog.get("error"),
        },
        "prototype": plan.get("prototype", {}).get("path"),
    }


def collect() -> Dict[str, Any]:
    return {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "repo": git_state(),
        "version": version_state(),
        "tests": {"unit": unit_tests(), "gates": gate_results()},
        "plan": plan_doc(),
        "progress": probes(),
        "product": product_state(),
        "iteration": iteration_state(),
        "roadmap": roadmap(),
        "build": build_state(),
        "gateway": gateway_state(),
    }


if __name__ == "__main__":
    print(json.dumps(collect(), ensure_ascii=False, indent=2))
