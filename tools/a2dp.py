import sys
import time

import lgctl

ws = lgctl.session()

print("start:", lgctl.output(ws))
for addr in sys.argv[1:]:
    lgctl.luna(ws, "com.webos.service.bluetooth2/a2dp/connect", {"address": addr.lower()})
    time.sleep(6)
    lgctl.call(ws, "ssap://com.webos.service.apiadapter/audio/changeSoundOutput", {"output": "bt_soundbar"})
    outs = []
    for _ in range(6):
        time.sleep(2)
        outs.append(lgctl.output(ws))
    print(addr, outs, flush=True)
    if outs[-1].startswith("bt_"):
        print("CONNECTED with", addr)
        break
