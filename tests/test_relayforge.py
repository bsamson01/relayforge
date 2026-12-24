import json
import tempfile
import unittest
from pathlib import Path
from relayforge import Relay, RelayError, sign

class RelayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.now = 1000
        self.r = Relay(Path(self.tmp.name)/"test.sqlite3", "ephemeral", lambda:self.now)

    def ingest(self, event=None, offset=0, signature=None):
        raw = json.dumps(event or {"id":"evt_1","type":"invoice.paid","data":{"reference":"DEMO","amount_cents":100}}).encode()
        ts = str(self.now+offset)
        return self.r.ingest(raw, ts, signature if signature is not None else sign("ephemeral",ts,raw))

    def test_reject_bad_signature(self):
        with self.assertRaisesRegex(RelayError,"Signature"):
            self.ingest(signature="wrong")
        self.assertEqual(self.r.snapshot()["stats"]["rejected"],1)

    def test_reject_expired(self):
        with self.assertRaisesRegex(RelayError,"Signature"):
            self.ingest(offset=-301)

    def test_schema_error(self):
        with self.assertRaises(RelayError) as error:
            self.ingest({"id":"x","type":"invalid","data":{}})
        self.assertEqual(error.exception.status,422)

    def test_idempotent_delivery(self):
        self.assertFalse(self.ingest()["duplicate"])
        self.assertTrue(self.ingest()["duplicate"])
        self.assertTrue(self.r.tick())
        self.assertFalse(self.r.tick())
        self.assertEqual(self.r.snapshot()["counts"],{"delivered":1})
        self.assertEqual(self.r.snapshot()["stats"]["duplicates"],1)

    def test_id_conflict(self):
        self.ingest()
        with self.assertRaises(RelayError) as error:
            self.ingest({"id":"evt_1","type":"order.created","data":{"reference":"DEMO","amount_cents":101}})
        self.assertEqual(error.exception.status,409)

    def test_flaky_backoff(self):
        self.r.mode("flaky")
        self.ingest()
        self.r.tick()
        self.assertEqual(self.r.detail("evt_1")["event"]["status"],"retrying")
        self.assertFalse(self.r.tick())
        self.now+=1
        self.r.tick()
        self.assertEqual(self.r.detail("evt_1")["event"]["status"],"delivered")

    def test_dead_letter_replay(self):
        self.r.mode("offline")
        self.ingest()
        self.r.tick()
        self.now+=1
        self.r.tick()
        self.now+=2
        self.r.tick()
        self.assertEqual(self.r.detail("evt_1")["event"]["status"],"dead-letter")
        self.r.mode("healthy")
        self.r.replay("evt_1")
        self.r.tick()
        detail=self.r.detail("evt_1")
        self.assertEqual(detail["event"]["status"],"delivered")
        self.assertEqual(detail["event"]["replays"],1)
        self.assertEqual(len(detail["timeline"]),6)

    def test_durable_state(self):
        self.ingest()
        restarted=Relay(Path(self.tmp.name)/"test.sqlite3","ephemeral",lambda:self.now)
        restarted.tick()
        self.assertEqual(restarted.snapshot()["counts"],{"delivered":1})

    def test_replay_only_dead(self):
        self.ingest()
        with self.assertRaises(RelayError):
            self.r.replay("evt_1")

if __name__ == "__main__":
    unittest.main()
