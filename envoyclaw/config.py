"""Configuration: one JSON file in the EnvoyClaw home directory.

config.json example:
{
  "providers": [
    {"name": "groq", "base_url": "https://api.groq.com/openai/v1",
     "model": "llama-3.3-70b-versatile", "api_key_env": "GROQ_API_KEY"},
    {"name": "ollama", "base_url": "http://localhost:11434/v1",
     "model": "qwen2.5:7b"}
  ],
  "max_workers": 3,
  "owner_numbers": ["+91XXXXXXXXXX"],
  "whatsapp": {"route": "cloud_api", "...": "see docs/whatsapp-setup.md"}
}

API keys live in environment variables, never in this file.
Standard library only.
"""

import json
import os

DEFAULTS = {
    "providers": [],
    "max_workers": 3,
    "owner_numbers": [],
    "owner_telegram_ids": [],
    "default_mode": "goal",  # "goal": plan tasks; "chat": answer directly
    "whatsapp": {"route": "cloud_api"},
}


def config_path(home):
    return os.path.join(home, "config.json")


def load_config(home):
    path = config_path(home)
    cfg = dict(DEFAULTS)
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    return cfg


def save_config(home, cfg):
    os.makedirs(home, exist_ok=True)
    with open(config_path(home), "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
        f.write("\n")
