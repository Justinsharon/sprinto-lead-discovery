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
