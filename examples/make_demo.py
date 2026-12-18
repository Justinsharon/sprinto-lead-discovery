"""Build examples/demo_leads.json by running the REAL loop, scoring and contact ladder on
fictional pages with a scripted model. Every company and person is made up (.test domains).

    python -m examples.make_demo
"""
import json
from pathlib import Path

from sprinto_leads.pipeline import run
from tests.fakes import FakeFetcher, FakeLLM, html, q

gh = "https://boards.greenhouse.io/ledgerly"
SITES = {
    # 1. Ledgerly: strong fit
    "https://ledgerly.test": html("Spend management for mid-market finance teams. Trusted by banks and insurers.",
                                  links=[("/trust", "Trust"), ("/careers", "Careers"), ("/pricing", "Pricing"), ("/team", "Team")]),
    "https://ledgerly.test/trust": html("Our SOC 2 Type II audit is in progress, expected Q2. Questions: security@ledgerly.test"),
    "https://ledgerly.test/careers": html("Open roles", links=[(gh, "See all jobs")]),
    "https://boards-api.greenhouse.io/v1/boards/ledgerly/jobs?content=true": json.dumps({"jobs": [
        {"title": "GRC Manager", "content": "Own our SOC 2 program on AWS"},
        {"title": "Senior Backend Engineer", "content": "Kubernetes on AWS"},
        {"title": "Account Executive", "content": ""}, {"title": "Solutions Engineer", "content": ""},
        {"title": "Product Designer", "content": ""}, {"title": "Data Engineer", "content": "Terraform"}]}),
    "https://ledgerly.test/pricing": html("Starter, Growth, and Enterprise with SSO and audit logs."),
    "https://ledgerly.test/team": html("Mira Shah, Head of Security. Ravi Kumar, Co-founder and CEO. "
                                       "Press: ravi.kumar@ledgerly.test"),
    # 2. Brightdesk: moderate fit, small team
    "https://brightdesk.test": html("Helpdesk software for B2B support teams. A team of 35 people.",
                                    links=[("/careers", "Careers"), ("/about", "About")]),
    "https://brightdesk.test/careers": html("We're hiring: Frontend Engineer (React, AWS). Support Lead. Sales Manager."),
    "https://brightdesk.test/about": html("Founded by Jon Park (CEO) and Lea Brandt (CTO)."),
    # 3. Pawpal: consumer app
    "https://pawpal.test": html("The app that keeps your dog happy. Download on iOS and Android."),
    # 4. Vaultline: already certified
    "https://vaultline.test": html("Data rooms for dealmakers.", "SOC 2 Type II certified · ISO 27001 certified"),
    # 5. Shipyard: B2B but weak signals
    "https://shipyard.test": html("Route planning for local delivery companies.", links=[("/careers", "Careers")]),
    "https://shipyard.test/careers": html("No open roles right now."),
}

FACTS = {
    "ledgerly.test": {
        "home": {"sells_to_business": q(True, "Spend management for mid-market finance teams"),
                 "buyer": q("mid-market finance teams", "mid-market finance teams"),
                 "regulated_buyers": q(["banking", "insurance"], "Trusted by banks and insurers")},
        "trust": {"certifications": q([{"name": "SOC 2", "status": "in_progress"}], "SOC 2 Type II audit is in progress")},
        "pricing": {"enterprise_tier": q(True, "Enterprise with SSO"), "security_features": q(["SSO", "audit logs"], "SSO and audit logs")},
    },
    "brightdesk.test": {
        "home": {"sells_to_business": q(True, "Helpdesk software for B2B support teams"),
                 "buyer": q("B2B support teams", "B2B support teams"), "headcount": q(35, "A team of 35 people")},
        "careers": {"open_roles": q(3, "Frontend Engineer"), "cloud_stack": q(["AWS"], "React, AWS")},
    },
    "pawpal.test": {"home": {"sells_to_business": q(False, "keeps your dog happy"), "buyer": q("dog owners", "keeps your dog happy")}},
    "vaultline.test": {"home": {"certifications": q([{"name": "SOC 2", "status": "certified"}, {"name": "ISO 27001", "status": "certified"}],
                                                    "SOC 2 Type II certified"),
                                "sells_to_business": q(True, "Data rooms for dealmakers")}},
    "shipyard.test": {"home": {"sells_to_business": q(True, "Route planning for local delivery companies")}},
}
PEOPLE = {
    "https://ledgerly.test/team": [{"name": "Mira Shah", "title": "Head of Security", "quote": "Mira Shah, Head of Security"},
                                   {"name": "Ravi Kumar", "title": "Co-founder and CEO", "quote": "Ravi Kumar, Co-founder and CEO"}],
    "https://brightdesk.test/about": [{"name": "Jon Park", "title": "CEO", "quote": "Jon Park (CEO)"},
                                      {"name": "Lea Brandt", "title": "CTO", "quote": "Lea Brandt (CTO)"}],
}


class DemoLLM(FakeLLM):
    def json(self, prompt, system, model=None, max_tokens=0):
        if "List people" not in prompt:
            dom = next((d for d in FACTS if d in prompt), None)
            self.facts = FACTS.get(dom, {})
        return super().json(prompt, system, model, max_tokens)


def news(company, rnd, amount, day):
    return {"headline": f"{company} raises {amount} {rnd.title()} (fictional)", "url": f"https://news.example/{company.lower()}",
            "source": "demo", "date": f"2026-12-{day:02d}T09:00:00+00:00", "round": rnd, "amount": amount,
            "what": "fictional company for the demo", "feed": "demo"}


TARGETS = [
    {"company": "Ledgerly", "domain": "ledgerly.test", "domain_source": "linked from the funding article",
     "news": news("Ledgerly", "series b", "$30M", 15), "article_text": ""},
    {"company": "Brightdesk", "domain": "brightdesk.test", "domain_source": "linked from the funding article",
     "news": news("Brightdesk", "series a", "$9M", 12), "article_text": ""},
    {"company": "Pawpal", "domain": "pawpal.test", "domain_source": "model guess, confirmed by the homepage naming the company",
     "news": news("Pawpal", "series a", "$6M", 11), "article_text": ""},
    {"company": "Vaultline", "domain": "vaultline.test", "domain_source": "linked from the funding article",
     "news": news("Vaultline", "series c", "$45M", 9), "article_text": ""},
    {"company": "Shipyard", "domain": "shipyard.test", "domain_source": "linked from the funding article",
     "news": {**news("Shipyard", "series a", "$5M", 3), "date": "2024-06-01T09:00:00+00:00"}, "article_text": ""},
    {"company": "Quietworks", "domain": None, "domain_source": None, "news": news("Quietworks", "series b", "$20M", 8),
     "article_text": ""},
]

if __name__ == "__main__":
    run(Path(__file__).parent, 15, 30, fetcher=FakeFetcher(SITES), llm=DemoLLM({}, PEOPLE), targets=TARGETS,
        extra={"demo": True, "headlines": 42, "passed_rubric1": 6})
