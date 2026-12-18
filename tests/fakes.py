"""Fictional sites and a scripted model, so the loop's logic is tested without the network.
Every company here is made up and uses the reserved .test domain."""
import json
import re

from sprinto_leads.fetch import Page


class FakeFetcher:
    def __init__(self, pages: dict):
        self.pages, self.log = pages, []

    def get(self, url):
        self.log.append(url)
        body = self.pages.get(url.rstrip("/") or url) or self.pages.get(url)
        if body is None:
            return Page(url, False, 404, "http_404")
        return Page(url, True, 200, "", body, url)


class FakeLLM:
    """Answers by page type, using canned facts. Quotes are taken from the page text."""
    def __init__(self, facts: dict, people: dict | None = None):
        self.facts, self.people, self.calls, self.cost_usd = facts, people or {}, 0, 0.0

    def json(self, prompt, system, model=None, max_tokens=0):
        self.calls += 1
        if "List people" in prompt:
            src = re.search(r"Source: (\S+)", prompt).group(1)
            return {"people": self.people.get(src, [])}
        ptype = re.search(r"Page type: (\w+)", prompt).group(1)
        return self.facts.get(ptype, {})


def html(body: str, footer: str = "", links: list = ()) -> str:
    a = "".join(f'<a href="{h}">{t}</a>' for h, t in links)
    return f"<html><head><title>T</title></head><body><nav>{a}</nav><main>{body}</main><footer>{footer}</footer></body></html>"


def q(value, quote):
    return {"value": value, "quote": quote}


class FakeHunter:
    """Scripted Hunter.io: {domain: [people]} with emails, positions and verification."""
    def __init__(self, people: dict):
        self.people, self.calls, self.max_calls, self.disabled_reason = people, 0, 26, ""

    def domain_people(self, domain):
        from sprinto_leads.contacts import rung_of
        self.calls += 1
        out = []
        for p in self.people.get(domain, []):
            r = rung_of(p["position"])
            out.append({"name": p["name"], "title": p["position"], "rung": r[0] if r else None,
                        "rung_label": r[1] if r else "below the ladder", "quote": p["position"],
                        "source_url": f"https://hunter.io (domain search: {domain})", "source": "hunter",
                        "hunter_email": p["email"], "hunter_confidence": p.get("confidence", 95),
                        "hunter_status": p.get("status", "valid")})
        return out

    def find(self, domain, first, last):
        self.calls += 1
        return {"email": f"{first.lower()}@{domain}", "score": 72, "status": "accept_all", "position": None}
