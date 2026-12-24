import json
import tempfile
import time
import threading
import unittest
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from http.server import ThreadingHTTPServer
from relayforge import Relay, Handler, sign

class HTTPTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.relay=Relay(Path(tmp.name)/"http.sqlite3","integration-secret")
        self.server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.server.relay=self.relay
        self.url="http://127.0.0.1:"+str(self.server.server_port)
        self.t=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.t.start()
        self.addCleanup(self.close)
    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.t.join()
    def req(self,path,data=None,headers=None):
        h={"Content-Type":"application/json",**(headers or {})}
        raw=None if data is None else (data if isinstance(data,bytes) else json.dumps(data).encode())
        try:
            with urlopen(Request(self.url+path,data=raw,headers=h),timeout=3) as r:
                return r.status,r.read()
        except HTTPError as e:
            return e.code,e.read()
    def test_health_and_dashboard(self):
        self.assertEqual(self.req("/health")[0],200)
        self.assertIn(b"Event delivery",self.req("/")[1])
        self.assertEqual(self.req("/app.js")[0],200)
    def test_ingestion_and_delivery(self):
        raw=json.dumps({"id":"evt_http","type":"order.created","data":{"reference":"DEMO-HTTP","amount_cents":42}}).encode()
        ts=str(int(time.time()))
        h={"X-Relay-Timestamp":ts,"X-Relay-Signature":sign("integration-secret",ts,raw)}
        self.assertEqual(self.req("/api/webhooks",raw,h)[0],202)
        self.assertEqual(self.req("/api/webhooks",raw,h)[0],200)
        self.relay.tick()
        state=json.loads(self.req("/api/state")[1])
        self.assertEqual(state["counts"]["delivered"],1)
        self.assertEqual(state["stats"]["duplicates"],1)
        self.assertEqual(len(json.loads(self.req("/api/events/evt_http")[1])["timeline"]),3)
    def test_host_and_origin_checks(self):
        self.assertEqual(self.req("/api/demo",{},{"Host":"evil.invalid"})[0],403)
        self.assertEqual(self.req("/api/demo",{},{"Origin":"http://evil.invalid"})[0],403)
        self.assertEqual(self.req("/api/webhooks",{})[0],401)
        self.assertEqual(self.req("/api/demo",{"duplicate":{}})[0],422)

    def test_log_parameters(self):
        for _ in range(3):
            self.assertEqual(self.req("/api/demo",{"type":"invoice.paid"})[0],202)
        result=json.loads(self.req("/api/state?q=invoice&state=queued&size=2&page=2&sort=created&direction=asc")[1])
        self.assertEqual(result["page"],2)
        self.assertEqual(result["matching"],3)
        self.assertEqual(len(result["events"]),1)
        self.assertEqual(len(result["recent"]),3)
        for query in ("page=no", "size=101", "sort=bad", "q=a&q=b", "unknown=1"):
            self.assertEqual(self.req("/api/state?"+query)[0],422)
