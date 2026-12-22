"""The Evidence Map as data. Each row answers one question about a company: which fact settles it,
which page it lives on, when it counts as answered (checked in code, never by asking the model),
how many fetches it is worth, what happens if it stays unanswered, and whether it ends the assessment.

Rows 1-3 are the gates from the Session 2 map. Rows 4-9 are the six Rubric 2 signals, which the
original map had no rows for; without them the score would be a guess."""
from dataclasses import dataclass

# Named fields the model fills from a page. Each comes back as {"value": ..., "quote": "..."};
# the quote must appear verbatim on the page or the field is thrown away.
FIELDS = {
    "certifications": "list of {name, status} for compliance certifications the COMPANY ITSELF holds or is pursuing "
                      "(SOC 2, ISO 27001, ISO 27701, HIPAA, PCI DSS, GDPR, FedRAMP). status is 'certified' or "
                      "'in_progress'. Ignore certifications the product helps customers get.",
    "buyer": "who buys the product, in a few words, e.g. 'finance teams at mid-market companies'",
    "sells_to_business": "true if the product is software sold to businesses, false if sold to consumers or not software",
    "funding_stage": "latest funding round named on the page, e.g. 'Series B'",
    "open_roles": "integer: number of distinct open job listings shown on the page",
    "headcount": "integer: company size if the page states it, e.g. 'team of 40' -> 40",
    "enterprise_tier": "true if pricing shows an Enterprise plan or 'contact sales' tier for large customers",
    "enterprise_customers": "list of large, well-known enterprise customers named or shown as logos",
    "security_features": "list of enterprise security features offered: SSO, SAML, SCIM, audit logs, data residency, "
                         "security review / questionnaire support",
    "compliance_roles": "list of open job titles (or job text) mentioning compliance, GRC, SOC 2, ISO 27001, "
                        "security engineering, or audit",
    "regulated_buyers": "list of regulated industries or customers served: fintech, banking, insurance, healthcare, "
                        "government, public sector",
    "cloud_stack": "list of cloud or infrastructure technologies used: AWS, GCP, Azure, Kubernetes, Terraform, Docker",
}

# Page types the loop can fetch, the fields each one usually answers, and how to find it.
PAGES = {
    "home":      {"fields": list(FIELDS), "paths": ["/"], "words": []},
    "trust":     {"fields": ["certifications", "security_features"],
                  "paths": ["/trust", "/security", "/trust-center", "/compliance"],
                  "words": ["trust", "security", "compliance", "soc 2", "soc2"]},
    "product":   {"fields": ["buyer", "sells_to_business", "headcount"],
                  "paths": ["/about", "/product", "/about-us", "/company"],
                  "words": ["about", "product", "platform", "company"]},
    "careers":   {"fields": ["open_roles", "compliance_roles", "cloud_stack", "headcount", "funding_stage"],
                  "paths": ["/careers", "/jobs", "/join-us", "/careers/"],
                  "words": ["careers", "jobs", "hiring", "join us", "work with us", "open roles"]},
    "pricing":   {"fields": ["enterprise_tier", "security_features"],
                  "paths": ["/pricing", "/plans"],
                  "words": ["pricing", "plans"]},
    "customers": {"fields": ["enterprise_customers", "regulated_buyers"],
                  "paths": ["/customers", "/case-studies", "/customer-stories"],
                  "words": ["customers", "case studies", "customer stories", "success stories"]},
}

# The order the loop climbs when it needs more. Careers is rung one for stage: one request answers
# open roles, compliance hiring, stack and often headcount.
RUNGS = ["trust", "product", "careers", "pricing", "customers"]


@dataclass(frozen=True)
class Row:
    key: str
    question: str
    kind: str            # "gate" or "signal"
    fact: str
    pages: tuple
    sufficient_when: str
    limit: int
    if_unanswered: str
    short_circuit: str
    points: int = 0


ROWS = [
    Row("certified", "Already certified?", "gate", "a named certification, or a trust page",
        ("home", "trust"), "any certification with status 'certified' is quoted from the site", 1,
        "treat as not certified, flag it", "YES: disqualify and stop"),
    Row("b2b", "B2B SaaS?", "gate", "a product description naming a business buyer",
        ("home", "product"), "sells_to_business is filled", 1, "manual_review", "NO: disqualify and stop"),
    Row("stage", "Right stage?", "gate", "funding stage, open-role count, enterprise tier",
        ("news", "careers", "pricing"), "funding stage named, or 5+ open roles, or an enterprise tier", 2,
        "qualify at lower rank, flagged", "none"),
    Row("enterprise_pressure", "Enterprise buyer pressure", "signal",
        "enterprise plan, enterprise logos, or SSO/SAML/audit-log features",
        ("home", "pricing", "customers"), "enterprise_tier, enterprise_customers or security_features is filled",
        2, "0 points", "none", 25),
    Row("compliance_intent", "Active compliance intent", "signal",
        "compliance / security hiring, or a certification in progress",
        ("careers", "trust"), "compliance_roles filled, or a certification with status 'in_progress'",
        1, "0 points", "none", 25),
    Row("growth", "Growth momentum", "signal", "funding in the last 18 months, or 5+ open roles",
        ("news", "careers"), "funding date within 18 months, or open_roles >= 5", 1, "0 points", "none", 15),
    Row("cert_gap", "Certification gap", "signal", "no certification held",
        ("home", "trust"), "the trust/security page or homepage was read and no certification held, or SOC 2 / ISO 27001 cited",
        1, "award, flagged as unverified", "none", 15),
    Row("regulated", "Security-sensitive buyers", "signal", "customers in fintech, health, government",
        ("home", "customers"), "regulated_buyers is filled", 1, "0 points", "none", 10),
    Row("cloud", "Cloud-native stack", "signal", "AWS / GCP / Azure / Kubernetes named",
        ("home", "careers"), "cloud_stack is filled", 1, "0 points", "none", 10),
]

ROW_BY_KEY = {r.key: r for r in ROWS}
assert sum(r.points for r in ROWS) == 100
