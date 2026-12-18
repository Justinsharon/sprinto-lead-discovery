"""Build the demo shown when there is no real run: examples/demo_leads.json, drafts.json, feedback.json.

Everything is FICTIONAL: companies on reserved .test domains, made-up people and emails.
The real pipeline, scoring, Hunter merge, review gate, disagreement score and learning store all run
for real. Three things are scripted, because the demo must work without an LLM or a Hunter key:
  - the page reader (canned facts per page),
  - the drafter (a template that applies whichever lessons it is given),
  - the Growth Lead's four edits, and the lessons drawn from them.

    python -m examples.make_demo
"""
import json
import re
from pathlib import Path

from sprinto_leads.feedback import Store
from sprinto_leads.pipeline import run
from sprinto_leads.review import Reviewer, draft_pending
from tests.fakes import FakeFetcher, FakeHunter, FakeLLM, html, q

HERE = Path(__file__).parent


def board(token, jobs):
    return {f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true":
            json.dumps({"jobs": [{"title": t, "content": c} for t, c in jobs]})}


SITES, FACTS = {}, {}


def strong_fit(domain, token, home_text, buyer, regulated, regulated_quote, jobs, intent_quote):
    SITES[f"https://{domain}"] = html(home_text, links=[("/trust", "Trust"), ("/careers", "Careers"), ("/pricing", "Pricing")])
    SITES[f"https://{domain}/trust"] = html(intent_quote)
    SITES[f"https://{domain}/careers"] = html("Open roles", links=[(f"https://boards.greenhouse.io/{token}", "See all jobs")])
    SITES.update(board(token, jobs))
    SITES[f"https://{domain}/pricing"] = html("Starter, Growth and Enterprise with SSO and audit logs.")
    FACTS[domain] = {
        "home": {"sells_to_business": q(True, buyer), "buyer": q(buyer, buyer),
                 "regulated_buyers": q(regulated, regulated_quote)},
        "trust": {"certifications": q([{"name": "SOC 2", "status": "in_progress"}], intent_quote)},
        "pricing": {"enterprise_tier": q(True, "Enterprise with SSO"),
                    "security_features": q(["SSO", "audit logs"], "SSO and audit logs")},
    }


strong_fit("ledgerly.test", "ledgerly", "Spend management for mid-market finance teams. Trusted by banks and insurers.",
           "Spend management for mid-market finance teams", ["banking", "insurance"], "Trusted by banks and insurers",
           [("GRC Manager", "Own our SOC 2 program on AWS"), ("Senior Backend Engineer", "Kubernetes on AWS"),
            ("Account Executive", ""), ("Solutions Engineer", ""), ("Product Designer", ""), ("Data Engineer", "")],
           "Our SOC 2 Type II audit is in progress, expected Q2.")
strong_fit("northwind.test", "northwind", "Payroll and benefits software for multi-country HR teams. Used by hospitals.",
           "Payroll and benefits software for multi-country HR teams", ["healthcare"], "Used by hospitals",
           [("Security Engineer", "GCP and Terraform"), ("Backend Engineer", "GCP"), ("Payroll Specialist", ""),
            ("Account Executive", ""), ("Customer Success Manager", "")],
           "We are working towards ISO 27001 certification this year.")
strong_fit("kitepay.test", "kitepay", "Invoicing and payments API for B2B marketplaces. Built for fintech platforms.",
           "Invoicing and payments API for B2B marketplaces", ["fintech"], "Built for fintech platforms",
           [("Compliance Lead", "SOC 2 and PCI DSS on AWS"), ("Platform Engineer", "AWS, Kubernetes"),
            ("Sales Engineer", ""), ("Product Manager", ""), ("Support Engineer", "")],
           "SOC 2 Type II audit underway; report expected in spring.")
strong_fit("medisync.test", "medisync", "Scheduling software for clinic networks. Trusted by healthcare groups.",
           "Scheduling software for clinic networks", ["healthcare"], "Trusted by healthcare groups",
           [("Information Security Manager", "HIPAA and SOC 2 on Azure"), ("Backend Engineer", "Azure"),
            ("Account Executive", ""), ("Implementation Manager", ""), ("Designer", "")],
           "We are preparing for our first SOC 2 audit.")
strong_fit("cobalthr.test", "cobalthr", "Background checks for enterprise hiring teams. Used by government agencies.",
           "Background checks for enterprise hiring teams", ["government"], "Used by government agencies",
           [("GRC Analyst", "ISO 27001 on AWS"), ("Backend Engineer", "AWS"), ("Account Executive", ""),
            ("Sales Development Rep", ""), ("Operations Lead", "")],
           "ISO 27001 certification is in progress.")

# a moderate fit, a weak fit, a consumer app, an already-certified company, and one with no website
SITES.update({
    "https://brightdesk.test": html("Helpdesk software for B2B support teams. A team of 35 people.",
                                    links=[("/careers", "Careers"), ("/about", "About")]),
    "https://brightdesk.test/careers": html("We're hiring: Frontend Engineer (React, AWS). Support Lead. Sales Manager."),
    "https://brightdesk.test/about": html("Founded by Jon Park (CEO) and Lea Brandt (CTO)."),
    "https://pawpal.test": html("The app that keeps your dog happy. Download on iOS and Android."),
    "https://vaultline.test": html("Data rooms for dealmakers.", "SOC 2 Type II certified · ISO 27001 certified"),
    "https://shipyard.test": html("Route planning for local delivery companies.", links=[("/careers", "Careers")]),
    "https://shipyard.test/careers": html("No open roles right now."),
})
FACTS.update({
    "brightdesk.test": {
        "home": {"sells_to_business": q(True, "Helpdesk software for B2B support teams"),
                 "buyer": q("B2B support teams", "B2B support teams"), "headcount": q(35, "A team of 35 people")},
        "careers": {"open_roles": q(3, "Frontend Engineer"), "cloud_stack": q(["AWS"], "React, AWS")}},
    "pawpal.test": {"home": {"sells_to_business": q(False, "The app that keeps your dog happy"),
                             "buyer": q("dog owners", "keeps your dog happy")}},
    "vaultline.test": {"home": {"certifications": q([{"name": "SOC 2", "status": "certified"},
                                                     {"name": "ISO 27001", "status": "certified"}], "SOC 2 Type II certified"),
                                "sells_to_business": q(True, "Data rooms for dealmakers")}},
    "shipyard.test": {"home": {"sells_to_business": q(True, "Route planning for local delivery companies")}},
})
PEOPLE = {"https://brightdesk.test/about": [{"name": "Jon Park", "title": "CEO", "quote": "Jon Park (CEO)"},
                                            {"name": "Lea Brandt", "title": "CTO", "quote": "Lea Brandt (CTO)"}]}
HUNTER = FakeHunter({
    "ledgerly.test": [{"name": "Mira Shah", "position": "Head of Security", "email": "mira.shah@ledgerly.test"},
                      {"name": "Ravi Kumar", "position": "Co-founder & CEO", "email": "ravi.kumar@ledgerly.test"},
                      {"name": "Tom Lee", "position": "Software Engineer", "email": "tom.lee@ledgerly.test"}],
    "northwind.test": [{"name": "Ana Rao", "position": "VP Engineering", "email": "ana@northwind.test", "confidence": 88,
                        "status": "accept_all"},
                       {"name": "Sam Ortiz", "position": "Director of Infrastructure", "email": "sam@northwind.test"}],
    "kitepay.test": [{"name": "Priya Nair", "position": "Head of Compliance", "email": "priya.nair@kitepay.test"}],
    "medisync.test": [{"name": "Dan Cole", "position": "CISO", "email": "dan.cole@medisync.test"}],
    "cobalthr.test": [{"name": "Ines Vidal", "position": "CTO", "email": "ines@cobalthr.test", "confidence": 91}],
    "brightdesk.test": [{"name": "Lea Brandt", "position": "CTO", "email": "lea@brightdesk.test", "confidence": 78,
                         "status": "accept_all"}],
})


# --- scripted drafter: a template that gets better with each lesson it is given -------------
LESSON_SCRIPT = [
    {"new": [{"rule": "Open with one specific fact about the company, never a pleasantry", "part": "opening"}]},
    {"new": [{"rule": "Name Sprinto only after the compliance consequence, in one sentence", "part": "pitch"}]},
    {"new": [{"rule": "Keep the ask to one short question, under 10 words", "part": "ask"}]},
    {"new": [], "reinforced": "first"},
]
HOOKS = {
    "ledgerly.test": ("you're hiring a GRC Manager to own the SOC 2 program", "banks and insurers"),
    "northwind.test": ("you're working towards ISO 27001 this year", "hospitals"),
    "kitepay.test": ("your SOC 2 Type II audit is underway", "fintech platforms"),
    "medisync.test": ("you're preparing for your first SOC 2 audit", "healthcare groups"),
    "cobalthr.test": ("ISO 27001 is in progress and you're hiring a GRC Analyst", "government agencies"),
    "brightdesk.test": ("you're hiring engineers to build on AWS", "B2B support teams"),
}


def scripted_email(domain, company, first, level, ideal=False):
    hook, buyers = HOOKS[domain]
    opener = (f"Hi {first}, I hope this finds you well. I lead growth at Sprinto and wanted to reach out about {company}."
              if level < 1 else f"Hi {first}, I noticed {hook}.")
    pitch = "Sprinto automates SOC 2, ISO 27001 and GDPR compliance for SaaS companies."
    consequence = (f"Selling to {buyers} usually means security questionnaires on every deal, and an audit report "
                   "is what gets those signed.")
    ask = ("Would you be open to a 30-minute call sometime next week or the week after to explore whether Sprinto "
           "could help your team get audit-ready faster?" if level < 3 else "Worth a 30-minute call next week?")
    body = [opener, pitch, consequence] if level < 2 else [opener, consequence, pitch]
    body.append(ask)
    sign = "Growth Lead, Sprinto"
    if ideal:   # the Growth Lead's own touch on top of the rules
        sign = "Best,\nGrowth Lead, Sprinto"
    subject = f"Sprinto for {company}" if level < 1 else f"{company} and the audit"
    return {"subject": subject, "body": " ".join(body) + f"\n\n{sign}"}


class DemoLLM(FakeLLM):
    def __init__(self):
        super().__init__({}, PEOPLE)
        self.learned = 0

    def json(self, prompt, system, model=None, max_tokens=0):
        if "Work out what she consistently wants" in prompt:
            step = LESSON_SCRIPT[min(self.learned, len(LESSON_SCRIPT) - 1)]
            self.learned += 1
            ids = re.findall(r'"id": "([0-9a-f]{8})"', prompt)
            return {"new": step["new"], "reinforced": ids[:1] if step.get("reinforced") else []}
        if "FIXED_RULES" in prompt or "Fixed rules" in prompt:
            dom = re.search(r"COMPANY: (.+?) \((\S+)\)", prompt)
            first = re.search(r"RECIPIENT: (\S+)", prompt).group(1)
            level = prompt.count("\n- ", prompt.find("Learned from"), prompt.find("COMPANY:")) if "Learned from" in prompt else 0
            return scripted_email(dom.group(2), dom.group(1), first, level)
        if "List people" not in prompt:
            dom = next((d for d in FACTS if d in prompt), None)
            self.facts = FACTS.get(dom, {})
        return super().json(prompt, system, model, max_tokens)


def news(company, rnd, amount, day, what):
    return {"headline": f"{company} raises {amount} {rnd.title()} (fictional)", "url": f"https://news.example/{company.lower()}",
            "source": "demo", "date": f"2026-12-{day:02d}T09:00:00+00:00", "round": rnd, "amount": amount,
            "what": what, "feed": "demo"}


def target(company, domain, rnd, amount, day, what, how="linked from the funding article", date=None):
    n = news(company, rnd, amount, day, what)
    if date:
        n["date"] = date
    return {"company": company, "domain": domain, "domain_source": how if domain else None, "news": n, "article_text": ""}


TARGETS = [
    target("Ledgerly", "ledgerly.test", "series b", "$30M", 15, "spend management for finance teams"),
    target("Northwind Payroll", "northwind.test", "series b", "$24M", 14, "multi-country payroll"),
    target("Kitepay", "kitepay.test", "series a", "$12M", 13, "B2B invoicing and payments API"),
    target("Medisync", "medisync.test", "series a", "$8M", 12, "clinic scheduling software"),
    target("Cobalt HR", "cobalthr.test", "series b", "$18M", 11, "background checks for hiring teams"),
    target("Brightdesk", "brightdesk.test", "series a", "$9M", 10, "helpdesk software"),
    target("Pawpal", "pawpal.test", "series a", "$6M", 9, "pet care app", "model guess, confirmed by the homepage naming the company"),
    target("Vaultline", "vaultline.test", "series c", "$45M", 8, "virtual data rooms"),
    target("Shipyard", "shipyard.test", "series a", "$5M", 3, "delivery route planning", date="2024-06-01T09:00:00+00:00"),
    target("Quietworks", None, "series b", "$20M", 2, "workplace acoustics software"),
]

REVIEW_ORDER = ["ledgerly.test", "northwind.test", "kitepay.test", "medisync.test"]

if __name__ == "__main__":
    for f in ("drafts.json", "feedback.json"):
        (HERE / f).unlink(missing_ok=True)
    llm = DemoLLM()
    run(HERE, 13, 30, fetcher=FakeFetcher(SITES), llm=llm, hunter=HUNTER, targets=TARGETS,
        extra={"demo": True, "headlines": 42, "passed_rubric1": len(TARGETS)})
    leads = json.loads((HERE / "demo_leads.json").read_text())["leads"]
    r = Reviewer(HERE, leads, llm, read_only=True)
    r.read_only = False
    for dom in REVIEW_ORDER:          # the Growth Lead reviews four leads in a row
        lead = r.lead(dom)
        first = lead["contact"]["name"].split()[0]
        mine = scripted_email(dom, lead["company"], first, level=3, ideal=True)
        rec = r.review(dom, "edit", mine["subject"], mine["body"])
        r.store.learn(rec, llm)
        draft_pending(r.leads, r.book, r.store, llm, log=lambda *_: None)
        print(f"reviewed {lead['company']}: disagreement {rec['disagreement']}, "
              f"draft personalization {rec['personalization_before']}, lessons now {len(r.store.data['lessons'])}")
    data = json.loads((HERE / "demo_leads.json").read_text())
    data["demo_note"] = ("Fictional companies and people. The page reader, the drafter and the Growth Lead's four edits "
                         "are scripted; scoring, the review gate, the disagreement score and the learning store are the real code.")
    (HERE / "demo_leads.json").write_text(json.dumps(data, indent=1))
