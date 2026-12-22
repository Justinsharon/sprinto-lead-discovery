from sprinto_leads.discovery import confirm_domain, from_article
from sprinto_leads.fetch import Page
from sprinto_leads.scoring import keep_previous


class F:
    def __init__(self, html):
        self.html = html

    def get(self, url):
        return Page(url, True, 200, "", self.html, url)


ROW = {"company": "Prozo", "url": "https://inc42.com/buzz/prozo-raises/"}
OWN = '<article><a href="https://inc42.com/company/prozo/">Prozo</a> raised money. {}</article>'


def test_the_news_site_is_never_the_companys_website():
    assert from_article(ROW, F(OWN.format("")))[0] is None
    assert from_article(ROW, F(OWN.format('<a href="https://www.prozo.com/">Prozo</a>')))[0] == "prozo.com"
    assert confirm_domain("inc42.com", "Prozo", F("<p>Prozo</p>")) is False


def test_companies_saved_with_a_news_site_as_website_stay_apart():
    prev = {"generated_at": "t0", "leads": [{"company": c, "domain": "inc42.com", "verdict": "drop"} for c in ("TBX", "FarMart", "Prozo")]}
    out = keep_previous({"leads": [{"company": "Prozo", "domain": "inc42.com", "verdict": "drop"}]}, prev)
    assert sorted(l["company"] for l in out["leads"]) == ["FarMart", "Prozo", "TBX"]
