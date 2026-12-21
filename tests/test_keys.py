import importlib

import requests

from sprinto_leads import config, llm


def test_keys_are_stripped_and_never_echoed(monkeypatch):
    fake = "sk-or-v1-" + "0" * 40
    monkeypatch.setenv("OPENROUTER_API_KEY", fake + "\n")          # as pasted into a host's settings
    cfg = importlib.reload(config)
    try:
        assert cfg.OPENROUTER_KEY == fake
        assert fake not in cfg.redact(f"Invalid header value: 'Bearer {fake}\\n'")

        def boom(*a, headers=None, **k):                             # requests echoes bad header values
            raise requests.exceptions.InvalidHeader(f"Invalid header value: {headers['Authorization']!r}")
        monkeypatch.setattr(llm.requests, "post", boom)
        monkeypatch.setattr(llm.time, "sleep", lambda s: None)
        try:
            llm.LLM("openrouter").json("hi", "sys", model="m")
            assert False, "expected LLMError"
        except llm.LLMError as e:
            assert fake not in str(e) and "[key redacted]" in str(e)
    finally:
        monkeypatch.delenv("OPENROUTER_API_KEY")
        importlib.reload(config)
