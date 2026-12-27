#!/usr/bin/env python3
"""Unit tests for `plugin/hermeslink/runtime.py` — the `runtime` op's data source (issue #21).

Runs WITHOUT the Hermes core: `runtime.py` is stdlib-only on purpose, so the one question the App
actually cares about — "when the config default and the session's own model disagree, which wins?"
— is answerable in isolation.

    python3 plugin/tests/runtime_test.py
"""

from __future__ import annotations

import sqlite3
import importlib.util
import sys
import tempfile
from pathlib import Path

# Load runtime.py directly: the package `__init__.py` imports the adapter, which pulls in the
# Hermes core (`gateway.*`) at module scope — exactly what this stdlib-only test must not need.
_ROOT = Path(__file__).resolve().parents[2]
_RUNTIME_PATH = _ROOT / "plugin" / "hermeslink" / "runtime.py"
_spec = importlib.util.spec_from_file_location("hermeslink_runtime", _RUNTIME_PATH)
runtime = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(runtime)


def _make_db(path: Path, rows: list[tuple[str, str]]) -> None:
    con = sqlite3.connect(path)
    try:
        con.execute("CREATE TABLE IF NOT EXISTS sessions "
                    "(session_key TEXT PRIMARY KEY, id TEXT, model TEXT)")
        con.executemany("INSERT OR REPLACE INTO sessions (session_key, id, model) VALUES (?, ?, ?)",
                        rows)
        con.commit()
    finally:
        con.close()


def main() -> int:
    results = []

    def check(label, ok, detail=""):
        results.append(ok)
        print(f"{'PASS' if ok else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}", flush=True)

    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "state.db"

        # --- the case the story calls out: config default != session model -------------------
        _make_db(db, [("hermeslink:default", "sess-1", "deepseek-v4.1-flash")])
        config = {"model": {"default": "smart-auto", "provider": "q_lqai_cn",
                            "base_url": "https://q.lqai.cn/v1"}}
        got = runtime.resolve_runtime("hermeslink:default", db, config)
        check("session model wins over config default",
              got["model"] == "deepseek-v4.1-flash",
              f"config.default=smart-auto session.model={got['model']}")
        check("provider comes from config", got["provider"] == "q_lqai_cn", got["provider"])
        check("base_url passes through unredacted when clean",
              got["base_url"] == "https://q.lqai.cn/v1", got["base_url"])

        # --- fallback when the session row is missing ---------------------------------------
        _make_db(db, [("hermeslink:other", "sess-2", "other-model")])
        check("config default is the fallback when no session row",
              runtime.resolve_runtime("hermeslink:none", db, config)["model"] == "smart-auto",
              runtime.resolve_runtime("hermeslink:none", db, config)["model"])

        # --- base_url redaction -------------------------------------------------------------
        dirty = {"model": {"default": "m", "provider": "p",
                           "base_url": "https://user:pass@host/v1?api_key=secret&foo=bar"}}
        red = runtime.resolve_runtime("hermeslink:default", db, dirty)["base_url"]
        check("userinfo is stripped from base_url", "user:pass@" not in red, red)
        check("sensitive query value is masked", "api_key=***" in red, red)
        check("harmless query value survives", "foo=bar" in red, red)

        # --- a read that cannot be answered still returns a shape, never raises -------------
        check("missing DB answers with the config default, no raise",
              runtime.resolve_runtime("k", Path(tmp) / "absent.db", config)["model"] == "smart-auto")

        # --- a routed profile's row lives in its OWN home, not the default one --------------
        prof = Path(tmp) / "profiles" / "ada"
        prof.mkdir(parents=True)
        _make_db(prof / "state.db", [("hermeslink:ada", "sess-ada", "ada-model")])
        got_ada = runtime.resolve_runtime(
            "hermeslink:ada", [Path(tmp) / "state.db", prof / "state.db"], config)
        check("routed profile's own home is searched, not just the default",
              got_ada["model"] == "ada-model", got_ada["model"])

    ok = all(results)
    print(f"\n{len([r for r in results if r])}/{len(results)} passed")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
