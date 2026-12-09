# Provider tiers

Add `"tier": "smart"` to a provider in `config.json`. Smart providers are
used only for build/self-build, study mode and goal planning. Router,
answers, chat and workers stay on the normal chain. If the smart provider
fails, is rate limited, or has used its `daily_limit`, the call falls
through to the normal chain. `daily_limit` counts all of that provider's
calls today. If every provider is smart, they serve all calls.

```
"providers": [
  {"name": "gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
   "model": "gemini-2.5-flash", "api_key_env": "GEMINI_API_KEY"},
  {"name": "deepseek-flash", "base_url": "https://api.deepseek.com",
   "model": "deepseek-flash", "api_key_env": "DEEPSEEK_API_KEY"},
  {"name": "deepseek-pro", "base_url": "https://api.deepseek.com",
   "model": "deepseek-v4-pro", "api_key_env": "DEEPSEEK_API_KEY",
   "tier": "smart", "daily_limit": 50}
]
```
