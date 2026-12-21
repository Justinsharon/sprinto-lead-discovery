from sprinto_leads.feedback import Store, band


def lead(stage, rung="cto", sectors=("fintech",), buyer="banks and insurers"):
    return {"fields": {"funding_stage": {"value": stage}, "regulated_buyers": {"value": list(sectors)},
                       "buyer": {"value": buyer}}, "contact": {"rung": rung}, "news": {"round": stage}}


def store(tmp_path):
    s = Store(tmp_path / "f.json", database_url="")
    s.data["records"] = [
        {"id": "r1", "action": "edit", "at": "2026-12-01", "rung": "cto", "round": "Seed", "segment": "seed", "sectors": ["fintech"]},
        {"id": "r2", "action": "edit", "at": "2026-12-02", "rung": "ceo", "round": "Series C", "segment": "series_c_plus", "sectors": []},
    ]
    mk = lambda i, rule, src, sup: {"id": i, "rule": rule, "part": "body", "support": sup, "updated": "2026-12-0" + i[-1], "from": src}
    s.data["lessons"] = [mk("l1", "Name the bank or insurer audit they face", ["r1"], 1),
                         mk("l2", "Mention board-level reporting for late-stage teams", ["r2"], 1),
                         mk("l3", "Keep the email under 90 words", ["r1", "r2"], 3)]
    return s


def test_band():
    assert [band(x) for x in ("Pre-seed", "Series A", "Series B", "Series D", None)] == \
        ["seed", "series_a", "series_b", "series_c_plus", "unknown"]


def test_filters_by_segment_and_keeps_general_rules(tmp_path):
    got = [l["id"] for l in store(tmp_path).lessons_for(lead("Seed"))]
    assert "l2" not in got and set(got) == {"l1", "l3"}         # another segment's one-off is filtered
    got = [l["id"] for l in store(tmp_path).lessons_for(lead("Series C", rung="ceo", sectors=()))]
    assert "l1" not in got and "l2" in got and "l3" in got


def test_top5_and_floor(tmp_path):
    s = store(tmp_path)
    s.data["lessons"] += [{"id": f"x{i}", "rule": f"Rule {i} about fintech audits", "part": "body", "support": 2,
                           "updated": "2026-12-09", "from": ["r1"]} for i in range(6)]
    got = s.lessons_for(lead("Seed"))
    assert len(got) == 5 and all(l["relevance"] >= 0.2 for l in got)
    assert got == sorted(got, key=lambda l: l["relevance"], reverse=True)
