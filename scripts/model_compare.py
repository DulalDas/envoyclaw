#!/usr/bin/env python3
"""Compare models on the owner's real questions.

Same system prompt as the live chat path (site facts, honesty rules,
Bengali-only), one question per request, no tools. Any OpenAI-compatible
endpoint drops in with --base-url/--model/--api-key-env.

    python3 scripts/model_compare.py --label deepseek \\
        --base-url https://api.deepseek.com --model deepseek-flash \\
        --api-key-env DEEPSEEK_API_KEY \\
        --questions /root/model-compare/questions.json \\
        --out /root/model-compare/out-deepseek.json
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request


def system_prompt(home, question):
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for cand in (os.path.join(here, "app"), here, "/opt/envoyclaw/app"):
        if cand not in sys.path:
            sys.path.insert(0, cand)
    from envoyclaw.assistant import brain, converse, guard, sitefacts

    block = sitefacts.block(question, home)
    return (brain.SYSTEM_PROMPT + brain.SELF_KNOWLEDGE
            + converse.language_hint(question)
            + guard.TRUTH_RULES % guard.clock_line({})
            + guard.CHAT_NO_TOOLS + brain.FORMAT_RULES
            + (("\n\n" + block) if block else ""))


def call(base_url, model, key, system, question, max_tokens, temperature, timeout):
    body = json.dumps({
        "model": model,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": question}],
        "max_tokens": max_tokens,
        "temperature": temperature,
    }).encode("utf-8")
    req = urllib.request.Request(
        base_url.rstrip("/") + "/chat/completions", data=body,
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + key})
    started = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    took = round(time.time() - started, 2)
    choice = (data.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    text = msg.get("content") or ""
    usage = data.get("usage") or {}
    return text, took, usage


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", required=True)
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--api-key-env", default="DEEPSEEK_API_KEY")
    ap.add_argument("--questions", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--home", default="/opt/envoyclaw/home")
    ap.add_argument("--max-tokens", type=int, default=900)
    ap.add_argument("--temperature", type=float, default=0.3)
    ap.add_argument("--timeout", type=int, default=180)
    args = ap.parse_args()

    key = os.environ.get(args.api_key_env, "")
    if not key:
        print("missing key in env var %s" % args.api_key_env, file=sys.stderr)
        return 2
    with open(args.questions, encoding="utf-8") as f:
        questions = json.load(f)

    rows = []
    for item in questions:
        q = item["q"] if isinstance(item, dict) else str(item)
        row = {"id": item.get("id") if isinstance(item, dict) else None,
               "q": q, "expect": item.get("expect") if isinstance(item, dict) else None,
               "model": args.model, "label": args.label}
        try:
            system = system_prompt(args.home, q)
            text, took, usage = call(args.base_url, args.model, key, system, q,
                                     args.max_tokens, args.temperature,
                                     args.timeout)
            row.update(answer=text, seconds=took, usage=usage)
        except (urllib.error.URLError, urllib.error.HTTPError, OSError,
                ValueError) as e:
            row.update(answer="", error="%s: %s" % (type(e).__name__, e))
        rows.append(row)
        print("%-4s %-6s %s" % (row.get("id") or "-",
                                ("%.1fs" % row["seconds"]) if "seconds" in row else "ERR",
                                (row["answer"] or row.get("error") or "")[:90]
                                .replace("\n", " ")))
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(rows, f, ensure_ascii=False, indent=1)
    ok = sum(1 for r in rows if r.get("answer"))
    print("\n%s: %d/%d answered, saved %s" % (args.label, ok, len(rows), args.out))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
