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

    def __init__(self, name, base_url, model, api_key_env=None, timeout=60):
        self.name = name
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
        )

    def chat(self, messages, max_tokens=2048):
        """Return the assistant's reply text, or raise ProviderError."""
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


class ProviderChain:
    """Try providers in order; fall through on failure."""

    def __init__(self, providers):
        self.providers = list(providers)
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

    def chat(self, messages, max_tokens=2048, kind=None):
        if not self.providers:
            raise ProviderError("no providers configured")
        errors = []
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
