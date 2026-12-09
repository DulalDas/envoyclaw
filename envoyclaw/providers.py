"""Model providers: one chat() interface over many backends.

EnvoyClaw never bundles or sells model access. The owner configures
providers in config.json; each entry names an OpenAI-compatible chat
endpoint, a model, and the environment variable holding its key.
The chain tries providers in order and falls through on errors and
rate limits, so a free tier that hits its limit hands over to the
next one.

Known free-tier / local options (configure your own keys):
  - Groq:        https://api.groq.com/openai/v1        (free tier)
  - Gemini:      https://generativelanguage.googleapis.com/v1beta/openai/
  - OpenRouter:  https://openrouter.ai/api/v1          (some free models)
  - Ollama:      http://localhost:11434/v1             (local, no key)

Standard library only: HTTP via urllib.
"""

import json
import os
import socket
import time
import urllib.error
import urllib.request


class ProviderError(Exception):
    """One provider failed; the chain moves to the next."""


def _is_timeout_error(error):
    """Recognize urllib's direct and wrapped socket timeout forms."""
    if isinstance(error, (socket.timeout, TimeoutError)):
        return True
    reason = getattr(error, "reason", None)
    return isinstance(reason, (socket.timeout, TimeoutError))


class Provider:
    """One OpenAI-compatible chat endpoint."""

    def __init__(self, name, base_url, model, api_key_env=None, timeout=60,
                 tier=None, daily_limit=None):
        self.name = name
        self.tier = tier  # "smart" or None (normal chain)
        self.daily_limit = daily_limit
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key_env = api_key_env
        self.timeout = timeout

    @classmethod
    def from_config(cls, cfg):
        return cls(
            name=cfg.get("name", "provider"),
            base_url=cfg["base_url"],
            model=cfg["model"],
            api_key_env=cfg.get("api_key_env"),
            timeout=cfg.get("timeout", 60),
            tier="smart" if cfg.get("tier") == "smart" else None,
            daily_limit=cfg.get("daily_limit") or None,
        )

    def chat(self, messages, max_tokens=2048):
        """Return the assistant's reply text, or raise ProviderError.
        An empty reply is retried once, then counts as a failure so the
        chain falls through to the next provider."""
        for attempt in range(2):
            out = self._chat_once(messages, max_tokens)
            if isinstance(out, str) and out.strip():
                return out
            if attempt == 0:
                time.sleep(1)
        raise ProviderError("%s: empty reply" % self.name)

    def _chat_once(self, messages, max_tokens=2048):
        key = os.environ.get(self.api_key_env, "") if self.api_key_env else ""
        body = json.dumps({
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,
        }).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = "Bearer " + key
        req = urllib.request.Request(self.base_url + "/chat/completions",
                                     data=body, headers=headers)
        # Retry only transient server failures and connection timeouts. Four
        # attempts total with 2/4/8s delays cap the added wait at 14 seconds.
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                break
            except urllib.error.HTTPError as e:
                if 500 <= e.code <= 599 and attempt < 3:
                    if getattr(e, "fp", None) is not None:
                        # 3.9's HTTPError built without a body never
                        # initialised its file wrapper, so close() raises
                        # AttributeError there. Only close a real body.
                        e.close()
                    time.sleep(2 ** (attempt + 1))
                    continue
                raise ProviderError("%s: HTTP %s" % (self.name, e.code))
            except (urllib.error.URLError, OSError, ValueError) as e:
                if _is_timeout_error(e) and attempt < 3:
                    time.sleep(2 ** (attempt + 1))
                    continue
                raise ProviderError("%s: %s" % (self.name, e))
        try:
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ProviderError("%s: malformed response" % self.name)


# Task kinds that may use a "tier": "smart" provider. Everything else
# (router, answer, general, worker, ...) stays on the normal chain.
SMART_KINDS = frozenset(("build", "study", "plan", "analysis"))


class ProviderChain:
    """Try providers in order; fall through on failure."""

    def __init__(self, providers):
        allp = list(providers)
        smart = [p for p in allp if getattr(p, "tier", None) == "smart"]
        normal = [p for p in allp if getattr(p, "tier", None) != "smart"]
        # Only smart providers configured: use them for everything, so
        # the assistant still works. Otherwise the normal chain is
        # untouched and smart providers are reserved for SMART_KINDS.
        self.providers = normal if normal else smart
        self.smart = smart if normal else []
        self._smart_calls = {}  # fallback day counter when no stats store
        self.last_used = None
        self.stats = None  # routing.ProviderStats when learning is attached

    @classmethod
    def from_config(cls, cfg_list, home=None):
        chain = cls([Provider.from_config(c) for c in cfg_list])
        if home:
            try:
                from . import routing
                routing.attach(chain, home, cfg_list)
            except Exception:
                chain.stats = None  # routing is a bonus, never a blocker
        return chain

    def _order(self, kind):
        if self.stats is None:
            return self.providers
        try:
            return self.stats.rank(self.providers, kind)
        except Exception:
            return self.providers

    def _record(self, name, kind, ok, started, err=None):
        if self.stats is None:
            return
        try:
            from .routing import code_of
            self.stats.record(name, kind, ok,
                              int((time.time() - started) * 1000),
                              code_of(err) if err else None)
        except Exception:
            pass

    def _smart_used_today(self, p):
        if self.stats is not None:
            try:
                return self.stats.used_today(p.name)
            except Exception:
                pass
        day = time.strftime("%Y-%m-%d")
        d, n = self._smart_calls.get(p.name, (day, 0))
        return n if d == day else 0

    def _smart_over_limit(self, p):
        limit = getattr(p, "daily_limit", None)
        return bool(limit) and self._smart_used_today(p) >= limit

    def _smart_order(self):
        """Smart providers in configured order, minus any that used up
        their daily_limit or are cooling down after a 429."""
        out = []
        for p in self.smart:
            if self._smart_over_limit(p):
                continue
            if self.stats is not None:
                try:
                    if self.stats.cooling(p.name):
                        continue
                except Exception:
                    pass
            out.append(p)
        return out

    def chat(self, messages, max_tokens=2048, kind=None):
        if not self.providers:
            raise ProviderError("no providers configured")
        errors = []
        if kind in SMART_KINDS:
            for p in self._smart_order():
                started = time.time()
                try:
                    out = p.chat(messages, max_tokens=max_tokens)
                except ProviderError as e:
                    errors.append(str(e))
                    self._record(p.name, kind, False, started, e)
                    continue
                self.last_used = p.name
                day = time.strftime("%Y-%m-%d")
                d, n = self._smart_calls.get(p.name, (day, 0))
                self._smart_calls[p.name] = (day, (n if d == day else 0) + 1)
                self._record(p.name, kind, True, started)
                return out
        for p in self._order(kind):
            started = time.time()
            try:
                out = p.chat(messages, max_tokens=max_tokens)
                self.last_used = p.name
                self._record(p.name, kind, True, started)
                return out
            except ProviderError as e:
                errors.append(str(e))
                self._record(p.name, kind, False, started, e)
        raise ProviderError("all providers failed: " + "; ".join(errors))


def parse_json_reply(text):
    """Extract a JSON object from a model reply, tolerating code fences."""
    text = text.strip()
    if text.startswith("```"):
        lines = text.split("\n")
        lines = [l for l in lines if not l.strip().startswith("```")]
        text = "\n".join(lines).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("no JSON object in reply")
    return json.loads(text[start:end + 1])


def chat_kind(chain, kind, messages, max_tokens=2048):
    """chain.chat tagged with a task kind for routing stats. Works with
    any chain-like object: the tag is only passed to a real ProviderChain."""
    if isinstance(chain, ProviderChain):
        return chain.chat(messages, max_tokens=max_tokens, kind=kind)
    return chain.chat(messages, max_tokens=max_tokens)
