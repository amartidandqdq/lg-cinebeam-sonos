"""python luna.py <service/method> '<json params>' : appel luna:// via createAlert/closeAlert"""
import json
import sys

import lgctl

ws = lgctl.session()
params = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
created, closed = lgctl.luna(ws, sys.argv[1], params)
print("createAlert:", created)
if closed is not None:
    print("closeAlert:", closed)
