from sprinto_leads.scoring import recheck_certs, score


def certs(*pairs):
    return {"certifications": {"value": [{"name": n, "status": s} for n, s in pairs], "quote": "q"}}


def gap(s):
    return next(x for x in s["signals"] if x["key"] == "cert_gap")


def saved(name, total, verdict, fields):
    s = {"total": total, "min": total, "max": total,
         "signals": [{"key": "cert_gap", "max": 15, "points": 15, "earned": True, "settled": True}]}
    return {"company": name, "verdict": verdict, "score": s, "fields": fields, "flags": []}


def test_a_cited_soc2_or_iso27001_earns_no_gap_points():
    assert gap(score(certs(("SOC 2 Type II", "mentioned")), {"home"}, {}))["points"] == 0
    assert gap(score(certs(("ISO/IEC 27001", "mentioned")), {"home"}, {}))["settled"]
    assert gap(score(certs(("SOC 2", "in_progress")), {"home"}, {}))["points"] == 15
    assert gap(score(certs(("GDPR", "mentioned")), {"home"}, {}))["points"] == 15
    assert gap(score({}, {"home"}, {}))["points"] == 15


def test_recheck_rescores_flags_and_reranks_a_saved_run_once():
    cited = certs(("SOC 2", "mentioned"))
    leads = [saved("A", 90, "qualify", cited), saved("B", 80, "qualify", {}), saved("C", 75, "qualify", cited),
             saved("D", 90, "review", cited)]          # D was held back: B2B fit not confirmed
    for _ in range(2):                                  # loading twice must not take the points twice
        recheck_certs(leads)
        assert [(l["company"], l["score"]["total"], l["verdict"]) for l in leads] == [
            ("B", 80, "qualify"), ("A", 75, "qualify"), ("D", 75, "review"), ("C", 60, "review")]
    assert leads[1]["flags"] == ["confirm certification: the site cites SOC 2"] and leads[0]["flags"] == []


def test_a_new_run_adds_to_the_list_and_replaces_only_companies_found_again():
    from sprinto_leads.scoring import keep_previous
    prev = {"generated_at": "t0", "leads": [
        {"company": "Old", "domain": "old.test", "verdict": "qualify", "score": {"total": 90}},
        {"company": "Both", "domain": "both.test", "verdict": "review", "score": {"total": 40}}]}
    new = {"generated_at": "t1", "leads": [
        {"company": "Both", "domain": "both.test", "verdict": "qualify", "score": {"total": 80}},
        {"company": "New", "domain": "new.test", "verdict": "review", "score": {"total": 60}}]}
    out = keep_previous(new, prev)
    assert [l["company"] for l in out["leads"]] == ["Old", "Both", "New"] and out["kept_previous"] == 1
    assert out["leads"][0]["carried_from"] == "t0" and "carried_from" not in out["leads"][1]
    assert out["leads"][1]["score"]["total"] == 80                       # the new research wins
    again = keep_previous({"generated_at": "t2", "leads": []}, out)
    assert {l["carried_from"] for l in again["leads"]} == {"t0", "t1"}   # each keeps the run it came from


def test_text_read_with_the_wrong_encoding_is_repaired_and_good_text_is_left_alone():
    from sprinto_leads.scoring import repair_text
    broken = "Crédit €80M".encode().decode("latin-1")
    assert repair_text({"q": [broken, "déjà Crédit", 5, None]}) == {"q": ["Crédit €80M", "déjà Crédit", 5, None]}


def lead(total=90, verdict="review", flags=(), fields=None, url="https://trust.acme.test"):
    return {"company": "Acme", "verdict": verdict, "flags": list(flags), "fields": fields or {},
            "pages": [{"type": "trust", "url": url, "ok": True}], "score": {"total": total, "min": total, "max": total, "signals": []}}


def test_an_unread_trust_center_is_a_note_and_the_score_decides():
    ls = [lead(), lead(55), lead(flags=["B2B fit not confirmed on site: manual review"]),
          lead(url="https://acme.test/security", flags=["Hunter.io not used: spent"])]
    recheck_certs(ls)
    by = [(l["score"]["total"], l["verdict"], len(l["flags"])) for l in ls]
    assert (90, "qualify", 1) in by and (55, "review", 1) in by      # flagged, banded by score
    assert (90, "review", 2) in by                                    # another open question still holds it
    assert not any("Hunter" in f for l in ls for f in l["flags"])


def test_a_new_run_flags_the_trust_center_and_still_qualifies():
    from sprinto_leads.research import finish
    v = lambda x: {"value": x, "quote": "q"}
    fields = {"sells_to_business": v(True), "enterprise_tier": v(True), "compliance_roles": v(["GRC"]), "open_roles": v(9),
              "regulated_buyers": v(["banks"])}
    out = finish({"company": "Acme", "domain": "acme.test"}, fields, [], [{"type": "trust", "url": "https://trust.acme.test", "ok": True}],
                 [], {"home", "trust", "careers"}, None)
    assert out["verdict"] == "qualify" and any("trust center" in f for f in out["flags"])
