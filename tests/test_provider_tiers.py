import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from envoyclaw.providers import (Provider, ProviderChain, ProviderError,
                                 chat_kind)
from envoyclaw import routing


class Fake(Provider):
    def __init__(self, name, tier=None, fail=False, daily_limit=None):
        Provider.__init__(self, name, "https://x.test", "m", tier=tier,
                          daily_limit=daily_limit)
        self.fail = fail
        self.calls = 0

    def chat(self, messages, max_tokens=2048):
        self.calls += 1
        if self.fail:
            raise ProviderError("%s: HTTP 500" % self.name)
        return "from " + self.name


def chain(*ps, home=None):
    c = ProviderChain(ps)
    if home:
        routing.attach(c, home, [{"name": p.name, "daily_limit":
                                  p.daily_limit} for p in ps
                                 if p.daily_limit])
    return c


M = [{"role": "user", "content": "hi"}]


class TierTest(unittest.TestCase):
    def test_from_config(self):
        c = ProviderChain.from_config([
            {"name": "g", "base_url": "https://a", "model": "m"},
            {"name": "d", "base_url": "https://a", "model": "m",
             "tier": "smart", "daily_limit": 5},
            {"name": "x", "base_url": "https://a", "model": "m",
             "tier": "bogus"}])
        self.assertEqual([p.name for p in c.providers], ["g", "x"])
        self.assertEqual([p.name for p in c.smart], ["d"])
        self.assertEqual(c.smart[0].daily_limit, 5)

    def test_smart_only_for_smart_kinds(self):
        n, s = Fake("n"), Fake("s", tier="smart")
        c = chain(n, s)
        for kind in ("router", "answer", "general", "worker", None):
            self.assertEqual(chat_kind(c, kind, M) if kind else
                             c.chat(M), "from n")
        self.assertEqual(s.calls, 0)
        for kind in ("build", "study", "plan"):
            self.assertEqual(chat_kind(c, kind, M), "from s")
        self.assertEqual(s.calls, 3)

    def test_fallback_when_smart_fails(self):
        n, s = Fake("n"), Fake("s", tier="smart", fail=True)
        c = chain(n, s)
        self.assertEqual(chat_kind(c, "build", M), "from n")
        self.assertEqual((s.calls, n.calls), (1, 1))

    def test_all_fail_raises(self):
        c = chain(Fake("n", fail=True), Fake("s", tier="smart", fail=True))
        with self.assertRaises(ProviderError):
            chat_kind(c, "build", M)

    def test_normal_chain_unchanged_by_smart(self):
        a, b = Fake("a", fail=True), Fake("b")
        c = chain(a, Fake("s", tier="smart"), b)
        self.assertEqual(chat_kind(c, "router", M), "from b")

    def test_only_smart_configured_serves_everything(self):
        s = Fake("s", tier="smart")
        c = chain(s)
        self.assertEqual(chat_kind(c, "router", M), "from s")
        self.assertTrue(c.providers)

    def test_daily_limit_without_stats(self):
        n, s = Fake("n"), Fake("s", tier="smart", daily_limit=2)
        c = chain(n, s)
        out = [chat_kind(c, "build", M) for _ in range(4)]
        self.assertEqual(out, ["from s", "from s", "from n", "from n"])
        self.assertEqual(s.calls, 2)

    def test_daily_limit_with_stats_store(self):
        home = tempfile.mkdtemp()
        n, s = Fake("n"), Fake("s", tier="smart", daily_limit=2)
        c = chain(n, s, home=home)
        out = [chat_kind(c, "study", M) for _ in range(3)]
        self.assertEqual(out, ["from s", "from s", "from n"])
        self.assertEqual(c.stats.used_today("s"), 2)
        # a new chain (restart) still sees today's usage
        c2 = chain(Fake("n"), Fake("s", tier="smart", daily_limit=2),
                   home=home)
        self.assertEqual(chat_kind(c2, "build", M), "from n")

    def test_limit_does_not_block_normal_kinds_or_other_providers(self):
        n, s = Fake("n"), Fake("s", tier="smart", daily_limit=1)
        c = chain(n, s)
        chat_kind(c, "build", M)
        self.assertEqual(chat_kind(c, "router", M), "from n")

    def test_cooldown_after_429_skips_smart(self):
        home = tempfile.mkdtemp()
        n, s = Fake("n"), Fake("s", tier="smart")
        c = chain(n, s, home=home)
        c.stats.record("s", "build", False, 10, 429)
        self.assertEqual(chat_kind(c, "build", M), "from n")
        self.assertEqual(s.calls, 0)

    def test_callers_use_smart_kinds(self):
        import inspect
        from envoyclaw.assistant import selfbuild, study
        from envoyclaw import master
        for mod, kind in ((selfbuild, "build"), (study, "study"),
                          (master, "plan")):
            self.assertIn('"%s"' % kind, inspect.getsource(mod))


if __name__ == "__main__":
    unittest.main()
