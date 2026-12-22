import pytest

from sprinto_leads import config


@pytest.fixture(autouse=True)
def _no_demo_inbox(monkeypatch):
    """Most tests email made-up prospects directly. The build always sends to config.RECIPIENT
    (see test_demo_day.py); tests that check the rule set DEMO_RECIPIENT themselves."""
    monkeypatch.setattr(config, "DEMO_RECIPIENT", "")
