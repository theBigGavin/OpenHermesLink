#!/usr/bin/env python3
"""凭据桥：stdin 收一份 credentials JSON → 设 HERMESLINK_* 环境 → exec run_link_selftest.sh。

为什么要这层而不是把 secret 写进命令行/文件：
  · 把 secret 当 argv 传会漏进靶机的 `ps`（别人可见）；写临时凭据文件则等于把密钥落到
    靶机磁盘（违背「不复制密钥文件」）。
  · mini1 上**没有** macOS 端 credentials.json（M-855 复核已记），所以门禁把已有的 mac
    端凭据经 stdin 流进来——只在内存里、不打印、不落盘。

输入：stdin = `{"deviceId": "...", "secret": "...", "server": "..."}`（server 可缺省）。
环境覆盖：
  HERMESLINK_GATEWAY_BASE  网关基址（缺省 = mini 反向隧道 loopback 的 http://127.0.0.1:18890）
  SIM_DEVICE / SKIP_BUILD  透传给 run_link_selftest.sh
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SELFTEST = os.path.join(HERE, "run_link_selftest.sh")

creds = json.load(sys.stdin)
os.environ.setdefault("HERMESLINK_GATEWAY_BASE", "http://127.0.0.1:18890")
os.environ["HERMESLINK_DEVICE_ID"] = creds["deviceId"]
os.environ["HERMESLINK_DEVICE_SECRET"] = creds["secret"]
os.execvp("bash", ["bash", SELFTEST, *sys.argv[1:]])
