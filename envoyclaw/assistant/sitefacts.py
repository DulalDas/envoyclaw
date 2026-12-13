"""What each of his sites is, and what must not break on it.

Generic advice is what he complained about. This is the small, concrete
knowledge that makes an answer about *his* site useful: what the site
does, the rule he set for it, and the thing that must not be broken.
<home>/site_facts.json can add or override any entry without a deploy.
"""

import json
import os
import re

FACTS = {
    "captions.site": {
        "what": "এআই ক্যাপশন জেনারেটর (ছবি বা বিবরণ দিলে ক্যাপশন, হ্যাশট্যাগ, ইমোজি)",
        "must_not_break": [
            "হোমপেজ এক স্ক্রিনেই থাকতে হবে, স্ক্রল ছাড়া; হোমপেজে বাড়তি FAQ বা লম্বা কনটেন্ট যোগ করা যাবে না",
            "বাংলা ও হিন্দি ক্যাপশন আগে Gemini-তে যায়, পরে অন্য মডেল",
            "রেজাল্ট একবারে একটা কার্ড, নিচে 'In Bengali / In Hindi' বাটন",
            "কোনো অ্যানালিটিক্স বা ট্র্যাকিং স্ক্রিপ্ট নেই, সেটাই থাকবে",
            "ইমোজি শুধু ক্লাসিক (ফেসবুক/ইনস্টাগ্রামে যেগুলো রেন্ডার হয়)",
        ],
        "rules": ["ক্যাপশন ৯০ দিন পর মুছে যায়", "থিম রঙ #7 ইন্ডিগো-টিল"],
    },
    "calculatr.in": {
        "what": "ভারতের জন্য ফ্রি ক্যালকুলেটর (EMI, GST, SIP, BMI, ট্যাক্স)",
        "must_not_break": [
            "প্রতিটি ক্যালকুলেটরের ফল Google-এর ফলাফলের সঙ্গে মিলতে হবে; সূত্র বদলালে যাচাই করে নিতে হবে",
            "পেজগুলো এক লাইনে মিনিফাইড; ছোট বদলেও পুরো লাইন বদলায়, তাই diff দেখে যাচাই করা লাগে",
            "টাইটেল ৬০ অক্ষরের মধ্যে, মেটা ডেসক্রিপশন পূর্ণ রাখতে হবে",
        ],
        "rules": ["স্ট্যাটিক PHP, cPanel-এ memewala অ্যাকাউন্ট, ডকরুট /home/memewala/calculatr.in"],
    },
    "pixeladjust.com": {
        "what": "ছবি/PDF টুল (ZIP ডাউনলোড)",
        "must_not_break": [
            ".htaccess আর security.txt থাকতেই হবে, নাহলে ডাউনলোড আর নিরাপত্তা ফাইল ভাঙে",
        ],
        "rules": [],
    },
    "loadbro.net": {
        "what": "LoadBro সাইট আর অ্যাপ ডাউনলোড",
        "must_not_break": [
            "loadbro.net আর loadbro.xyz ইনডেক্সযোগ্য থাকবে, dl.loadbro.net noindex",
            "অ্যাপ ট্রাফিক LoadBroApp/1.0, ওই ইউজার-এজেন্ট ভাঙা যাবে না",
        ],
        "rules": ["পুরোনো Azure সার্ভার এখনো চলছে, ওটা ছোঁয়া যাবে না"],
    },
    "gotrek.world": {
        "what": "ট্রেকিং ও হাইকিং গাইড",
        "must_not_break": [],
        "rules": [],
    },
    "bharsha.online": {
        "what": "পশ্চিমবঙ্গ ভরসা প্রকল্পের তথ্য সাইট",
        "must_not_break": [],
        "rules": [],
    },
    "memewala.online": {
        "what": "মূল ডোমেইন, ক্যাপশন সাইট এখান থেকেই captions.site-এ গেছে",
        "must_not_break": [],
        "rules": [],
    },
    "pnrsathi.in": {
        "what": "PNR স্ট্যাটাস আর রেলযাত্রীর টুল",
        "must_not_break": [],
        "rules": [],
    },
    "netspeedlite.com": {
        "what": "স্পিড টেস্ট সাইট",
        "must_not_break": [],
        "rules": [],
    },
}


def load(home=None):
    """Built-in facts, plus anything <home>/site_facts.json overrides."""
    facts = {k: dict(v) for k, v in FACTS.items()}
    if home:
        path = os.path.join(home, "site_facts.json")
        try:
            with open(path, "r", encoding="utf-8") as f:
                extra = json.load(f)
            for name, body in (extra or {}).items():
                facts[name.lower()] = body
        except (OSError, ValueError):
            pass
    return facts


def named(text, home=None):
    """The sites a message names, with their facts."""
    low = (text or "").lower()
    out = []
    for name, body in load(home).items():
        short = name.split(".")[0]
        if name in low or re.search(r"\b" + re.escape(short) + r"\b", low):
            out.append((name, body))
    return out


def block(text, home=None):
    """Prompt text: what he must not break on the site he is asking about."""
    picked = named(text, home)
    if not picked:
        return ""
    lines = ["\u09b8\u09be\u0987\u099f \u09b8\u09ae\u09cd\u09aa\u09b0\u09cd\u0995\u09c7 "
             "\u09af\u09be \u099c\u09be\u09a8\u09bf (\u098f\u0987\u099f\u09be "
             "\u09ae\u09be\u09a8\u09cb, \u09b8\u09be\u09a7\u09be\u09b0\u09a3 "
             "\u09aa\u09b0\u09be\u09ae\u09b0\u09cd\u09b6 \u09a6\u09bf\u09df\u09cb "
             "\u09a8\u09be):"]
    for name, body in picked[:2]:
        lines.append("- %s: %s" % (name, body.get("what", "")))
        for item in body.get("must_not_break", [])[:4]:
            lines.append("  \u2022 \u09ad\u09be\u0999\u09be \u09af\u09be\u09ac\u09c7 "
                         "\u09a8\u09be: " + item)
        for item in body.get("rules", [])[:3]:
            lines.append("  \u2022 \u09a8\u09bf\u09df\u09ae: " + item)
    return "\\n".join(lines)
