import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from envoyclaw.master import Master
from envoyclaw.providers import ProviderChain, ProviderError, parse_json_reply


class FakeProvider:
    """Scripted provider for offline tests."""

    def __init__(self, name, replies=None, fail=False):
        self.name = name
        self.replies = list(replies or [])
        self.fail = fail

    def chat(self, messages, max_tokens=2048):
        if self.fail:
            raise ProviderError("%s: scripted failure" % self.name)
        if not self.replies:
            raise ProviderError("%s: no scripted reply left" % self.name)
        return self.replies.pop(0)


class ProviderChainTest(unittest.TestCase):
    def test_falls_through_on_failure(self):
        chain = ProviderChain([
            FakeProvider("down", fail=True),
            FakeProvider("up", replies=["hello"]),
        ])
        self.assertEqual(chain.chat([{"role": "user", "content": "hi"}]),
                         "hello")
        self.assertEqual(chain.last_used, "up")

    def test_all_fail_raises(self):
        chain = ProviderChain([FakeProvider("a", fail=True),
                               FakeProvider("b", fail=True)])
        with self.assertRaises(ProviderError):
            chain.chat([])

    def test_empty_chain_raises(self):
        with self.assertRaises(ProviderError):
            ProviderChain([]).chat([])

    def test_parse_json_tolerates_fences(self):
        obj = parse_json_reply('```json\n{"a": 1}\n```')
        self.assertEqual(obj, {"a": 1})
        obj = parse_json_reply('here you go: {"b": 2} done')
        self.assertEqual(obj, {"b": 2})
        with self.assertRaises(ValueError):
            parse_json_reply("no json here")


class MasterPlanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_plan_decomposes_with_model(self):
        reply = ('[{"title": "write code", "instructions": "a",'
                 ' "depends_on": []},'
                 ' {"title": "test code", "instructions": "b",'
                 ' "depends_on": [0]}]')
        master = Master(self.home, chain=ProviderChain(
            [FakeProvider("fake", replies=[reply])]))
        ids = master.plan("build a thing")
        master.close()
        self.assertEqual(len(ids), 2)
        ledger = Master(self.home).ledger
        second = ledger.get(ids[1])
        import json as _json
        self.assertEqual(_json.loads(second["depends_on"]), [ids[0]])

    def test_plan_falls_back_without_model(self):
        # No providers at all: goal becomes one verbatim task.
        master = Master(self.home, chain=ProviderChain([]))
        ids = master.plan("just do this one thing")
        master.close()
        self.assertEqual(len(ids), 1)
        ledger = Master(self.home).ledger
        self.assertEqual(ledger.get(ids[0])["instructions"],
                         "just do this one thing")

    def test_reverify_accepts_real_proof(self):
        from envoyclaw.verify import run_proof  # noqa: F401 (smoke)
        master = Master(self.home, chain=ProviderChain([]))
        task_id = master.ledger.add_task("make a file")
        master.ledger.claim_id(task_id, "w")
        workspace = os.path.join(self.home, "workspace", task_id)
        os.makedirs(workspace)
        with open(os.path.join(workspace, "out.txt"), "w") as f:
            f.write("hello\n")
        master.ledger.submit_result(
            task_id, "file written",
            {"commands": ["grep -q hello out.txt"]})
        outcomes = master.reverify()
        master.close()
        self.assertEqual(outcomes, [(task_id, True)])
        ledger = Master(self.home).ledger
        self.assertEqual(ledger.get(task_id)["status"], "done")

    def test_reverify_rejects_fake_proof(self):
        master = Master(self.home, chain=ProviderChain([]))
        task_id = master.ledger.add_task("claim with no work")
        master.ledger.claim_id(task_id, "w")
        master.ledger.submit_result(task_id, "trust me", {"commands": []})
        outcomes = master.reverify()
        master.close()
        self.assertEqual(outcomes, [(task_id, False)])


if __name__ == "__main__":
    unittest.main()
