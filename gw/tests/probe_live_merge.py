
import asyncio, json, os, sys, time
sys.path.insert(0, "/home/user/hermes_space/hermeslink/gw")
sys.path.insert(0, "/home/user/hermes_space/hermeslink/gw/tests")
import aiohttp, devhost, device_ui
from hermeslink_gateway.store import Store
from pathlib import Path
cfg={}
for line in Path("/home/user/.hermes/hermeslink-gw-staging.env").read_text().splitlines():
    if "=" in line and not line.startswith("#"):
        k,_,v=line.partition("="); cfg[k.strip()]=v.strip()
RUN=str(int(time.time())); NODE=f"pb-node-{RUN}"; PROFILE=f"pb-{RUN}"
async def main():
    s=Store(cfg["HERMESLINK_DB_URL"]); await s.connect()
    await s.upsert_node(NODE,"test",[PROFILE])
    async with aiohttp.ClientSession() as c:
        n=await c.ws_connect("http://127.0.0.1:9890/node".replace("http","ws"),
            headers={"Authorization":"Bearer "+devhost.node_credential(NODE)})
        await n.send_str(json.dumps({"op":"hello","protocol":1,"node":NODE,"profiles":[PROFILE],"since_seq":0}))
        await asyncio.sleep(1)
        for i in range(8):
            await n.send_str(json.dumps({"op":"message","target":{"profile":PROFILE},"node":NODE,"text":f"P{i}","msg_id":f"p-{RUN}-{i}"}))
        await asyncio.sleep(1.5)
        device_ui.adb("shell","am","force-stop","cd.hermes.hermeslink"); time.sleep(1)
        device_ui.adb("shell","am","start","-n","cd.hermes.hermeslink/.MainActivity",
                      "--es","hl_open_profile",PROFILE,"--es","hl_open_node",NODE)
        await asyncio.sleep(8)
        def dump(tag):
            ns=device_ui.dump_nodes()
            rows=sorted((n["box"][1], n["text"]) for n in ns if n["text"].startswith("P") and len(n["text"])==2)
            print(tag, "->", [t for _,t in rows])
        dump("before")
        await n.send_str(json.dumps({"op":"message","target":{"profile":PROFILE},"node":NODE,"text":"P9","msg_id":f"p-{RUN}-9"}))
        await asyncio.sleep(4)
        dump("after ")
        # 判别：重开会话后 P9 是否出现 —— 出现=行进了库但 UI 没更新；不出现=帧根本没落库
        device_ui.adb("shell","am","force-stop","cd.hermes.hermeslink"); time.sleep(1)
        device_ui.adb("shell","am","start","-n","cd.hermes.hermeslink/.MainActivity",
                      "--es","hl_open_profile",PROFILE,"--es","hl_open_node",NODE)
        await asyncio.sleep(7)
        dump("reopen")
        await n.close()
asyncio.run(main())
