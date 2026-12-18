"""Thin OpenRouter client that returns parsed JSON and keeps a running cost."""
import json
import re
import time

import requests

from . import config


class LLMError(RuntimeError):
    pass


class LLM:
    def __init__(self):
        self.cost_usd = 0.0
        self.calls = 0

    def json(self, prompt: str, system: str, model: str | None = None, max_tokens: int = 2000) -> dict | list:
        body = {
            "model": model or config.MODEL_SMART,
            "max_tokens": max_tokens,
            "temperature": 0,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        }
        last = None
        for attempt in range(3):
            try:
                r = requests.post(
                    config.OPENROUTER_URL,
                    headers={"Authorization": f"Bearer {config.OPENROUTER_KEY}", "Content-Type": "application/json"},
                    json=body,
                    timeout=120,
                )
                data = r.json()
                if "error" in data:
                    raise LLMError(str(data["error"]))
                self.calls += 1
                self.cost_usd += float((data.get("usage") or {}).get("cost") or 0)
                content = data["choices"][0]["message"].get("content")
                if not isinstance(content, str) or not content.strip():
                    raise LLMError("empty model reply")
                return parse_json(content)
            except (requests.RequestException, LLMError, ValueError, KeyError) as e:
                last = e
                time.sleep(2 * (attempt + 1))
        raise LLMError(f"LLM call failed after retries: {last}")


def parse_json(text: str):
    """Accept bare JSON or JSON inside a ```json fence."""
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1)
    text = text.strip()
    start = min([i for i in (text.find("{"), text.find("[")) if i >= 0], default=-1)
    if start < 0:
        raise ValueError("no JSON in model reply")
    obj, _ = json.JSONDecoder().raw_decode(text[start:])
    return obj
