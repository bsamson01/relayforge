"""Send a signed synthetic event to the RelayForge local demo."""
import json
import os
import time
import uuid
from urllib.request import Request, urlopen
from relayforge import sign

secret = os.environ.get("RELAY_SECRET")
if not secret:
    raise SystemExit("Set RELAY_SECRET to the same local test secret as the running server.")
raw = json.dumps({"id":"evt_"+uuid.uuid4().hex[:12],"type":"invoice.paid",
                  "data":{"reference":"DEMO-INVOICE","amount_cents":24900}}).encode()
ts = str(int(time.time()))
request = Request("http://127.0.0.1:8741/api/webhooks", data=raw, headers={
    "Content-Type":"application/json","X-Relay-Timestamp":ts,"X-Relay-Signature":sign(secret,ts,raw)})
with urlopen(request,timeout=3) as response:
    print(response.status,response.read().decode())
