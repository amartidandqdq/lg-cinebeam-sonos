import time

import lgctl

ws = lgctl.session()


def shot(name):
    lgctl.screenshot(ws, f"/tmp/{name}.jpg")  # capture jetable d'outil de dépannage, machine à un seul utilisateur # nosec B108


lgctl.luna(ws, "com.webos.service.bluetooth2/a2dp/disconnect", {"address": "aa:bb:cc:00:00:a9"})
time.sleep(8)
print("after disconnect:", lgctl.output(ws))
shot("p0")
lgctl.luna(ws, "com.webos.service.bluetooth2/a2dp/connect", {"address": "aa:bb:cc:00:00:a9"})
for i in range(1, 5):
    time.sleep(1.5)
    shot(f"p{i}")
time.sleep(1)
lgctl.call(ws, "ssap://com.webos.service.apiadapter/audio/changeSoundOutput", {"output": "bt_soundbar"})
for i in range(5, 8):
    time.sleep(1.5)
    shot(f"p{i}")
print("final:", lgctl.output(ws))
