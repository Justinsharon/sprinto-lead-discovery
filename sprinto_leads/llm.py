"""Claude client that returns parsed JSON and keeps a running cost.

Two routes, chosen in config.PROVIDER: the Claude API through the Anthropic SDK (when
ANTHROPIC_API_KEY is set) or OpenRouter's OpenAI-compatible endpoint.
"""
import json
import re
import time

import requests

from . import config


class LLMError(RuntimeError):
    pass


class LLM:
    def __init__(self, provider: str | None = None):
        self.provider = provider or config.PROVIDER
        self.cost_usd = 0.0
        self.calls = 0
        self._client = None
        if self.provider == "anthropic":
            import anthropic
            self._anthropic = anthropic
            self._client = anthropic.Anthropic(api_key=config.ANTHROPIC_KEY or None, max_retries=3)

    def json(self, prompt: str, system: str, model: str | None = None, max_tokens: int = 2000) -> dict | list:
        model = model or config.MODEL_SMART
        if self.provider == "anthropic":
            return parse_json(self._claude(prompt, system, model, max_tokens))
        return self._openrouter(prompt, system, model, max_tokens)

    # --- Claude API ------------------------------------------------------------
    def _claude(self, prompt, system, model, max_tokens) -> str:
        a = self._anthropic
        # These models think adaptively by default; thinking tokens count against max_tokens,
        # so leave room above what the JSON answer itself needs.
        kwargs = dict(model=model, max_tokens=max(max_tokens, 1000) + 4000, system=system,
                      messages=[{"role": "user", "content": prompt}],
                      output_config={"effort": "low" if model == config.MODEL_FAST else "medium"})
        try:
            if model.startswith(("claude-sonnet-5-5", "claude-opus-5-5")):
                # On a safety decline the API retries the request on a fallback model itself.
                r = self._client.beta.messages.create(betas=["server-side-fallback-2026-07-01"],
                                                      fallbacks="default", **kwargs)
            else:
                r = self._client.messages.create(**kwargs)
        except a.AuthenticationError as e:
            raise LLMError(f"Claude API rejected the key: {e.message}") from e
        except a.RateLimitError as e:
            raise LLMError("Claude API rate limit reached after retries") from e
        except a.APIStatusError as e:
            raise LLMError(f"Claude API error {e.status_code}: {e.message}") from e
        except a.APIConnectionError as e:
            raise LLMError(f"cannot reach the Claude API: {e}") from e
        self.calls += 1
        inp, out = config.PRICES.get(r.model, config.PRICES.get(model, (0, 0)))
        self.cost_usd += (r.usage.input_tokens * inp + r.usage.output_tokens * out) / 1e6
        if r.stop_reason == "refusal":
            raise LLMError("model declined the request")
        if r.stop_reason == "max_tokens":
            raise LLMError("model reply cut off at max_tokens")
        text = "".join(b.text for b in r.content if b.type == "text")
        if not text.strip():
            raise LLMError("empty model reply")
        return text

    # --- OpenRouter --------------------------------------------------------------
    def _openrouter(self, prompt, system, model, max_tokens):
        body = {
            "model": model,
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
