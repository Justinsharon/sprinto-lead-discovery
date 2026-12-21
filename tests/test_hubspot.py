import json

from sprinto_leads.hubspot import HubSpot, status_of


class R:
    def __init__(self, code, body):
        self.status_code, self._b = code, body
        self.content = json.dumps(body).encode()
        self.text = json.dumps(body)

    def json(self):
        return self._b


class FakeHub:
    """Just enough of HubSpot's API to watch what the sync writes."""
    def __init__(self, own_pipeline=False):
        self.calls, self.objects, self.assoc, self.n = [], {}, [], 0
        self.own_pipeline = own_pipeline

    def request(self, method, url, timeout=None, json=None, params=None, headers=None):
        path = url.replace("https://api.hubapi.com", "")
        self.calls.append((method, path, json))
        assert headers["Authorization"] == "Bearer pat-test"
        if path == "/account-info/v3/details":
            return R(200, {"portalId": 42})
        if path == "/crm/v3/pipelines/deals" and method == "GET":
            return R(200, {"results": [{"id": "default", "label": "Sales Pipeline", "stages": [
                {"id": s} for s in ("appointmentscheduled", "qualifiedtobuy", "presentationscheduled", "closedwon", "closedlost")]}]})
        if path == "/crm/v3/pipelines/deals":
            if not self.own_pipeline:
                return R(400, {"message": "pipeline limit reached"})
            return R(201, {"id": "p1", "label": json["label"],
                           "stages": [{"id": f"s{i}", "label": st["label"]} for i, st in enumerate(json["stages"])]})
        if path == "/crm/v3/properties/deals":
            return R(201, {})
        if path == "/crm/v3/objects/companies/search":
            hits = [{"id": k} for k, v in self.objects.items() if v.get("domain") == json["filterGroups"][0]["filters"][0]["value"]]
            return R(200, {"results": hits})
        if path == "/crm/v3/objects/contacts/batch/upsert":
            email = json["inputs"][0]["id"]
            cid = next((k for k, v in self.objects.items() if v.get("email") == email), None) or self._new({})
            self.objects[cid].update(json["inputs"][0]["properties"])
            return R(200, {"results": [{"id": cid}]})
        if method == "POST" and path.startswith("/crm/v3/objects/"):
            kind = path.split("/")[4]
            return R(201, {"id": self._new({"_kind": kind, **json["properties"]})})
        if method == "PATCH":
            self.objects[path.split("/")[-1]].update(json["properties"])
            return R(200, {})
        if method == "PUT" and "/associations/" in path:
            self.assoc.append(path)
            return R(200, {})
        return R(404, {"message": "unknown " + path})

    def _new(self, props):
        self.n += 1
        self.objects[str(self.n)] = props
        return str(self.n)

    def kind(self, k):
        return [v for v in self.objects.values() if v.get("_kind") == k]


LEAD = {"company": "Ledgerly", "domain": "ledgerly.test", "contact": {"name": "Mira Shah", "title": "CTO"}}
DRAFT = {"status": "sent", "final": {"subject": "Hi", "body": "First email"},
         "sent": {"to": "mira@ledgerly.test", "at": "2026-12-21T10:00:00+00:00"}}


def booked_view():
    return {"outcome": "booked", "reply_note": "picked Tuesday", "times_proposed": [{"start": "x"}],
            "slot": {"start": "2026-12-22T05:30:00Z", "label": "Tue 22 Dec, 11:00 AM IST"},
            "booking": {"event_id": "ev1", "link": "https://cal/ev1", "meet": "https://meet/abc"},
            "history": [{"who": "us", "at": "2026-12-21T10:00:00+00:00", "text": "First email"},
                        {"who": "them", "at": "2026-12-21T11:00:00+00:00", "text": "Tuesday works"},
                        {"who": "us", "at": "2026-12-21T11:00:30+00:00", "text": "Booked, invite sent"}]}


def test_sent_lead_becomes_company_and_contact_but_no_deal_yet(tmp_path):
    f = FakeHub()
    rec = HubSpot(tmp_path, "pat-test", f).sync("ledgerly.test", LEAD, DRAFT, None)
    assert rec["status"] == "email_sent" and not rec.get("deal") and rec["error"] is None
    contact = next(v for v in f.objects.values() if v.get("email") == "mira@ledgerly.test")
    assert contact["firstname"] == "Mira" and contact["hs_lead_status"] == "ATTEMPTED_TO_CONTACT"
    assert len(f.kind("notes")) == 1 and f.kind("deals") == []


def test_booked_conversation_moves_the_deal_and_logs_the_meeting_once(tmp_path):
    f = FakeHub()
    hub = HubSpot(tmp_path, "pat-test", f)
    hub.sync("ledgerly.test", LEAD, DRAFT, {"times_proposed": [{"start": "x"}], "history": booked_view()["history"][:2]})
    deal = f.kind("deals")[0]
    assert deal["dealstage"] == "qualifiedtobuy" and deal["sprinto_agent_status"] == "times_offered"
    rec = hub.sync("ledgerly.test", LEAD, DRAFT, booked_view(), test=True)
    assert len(f.kind("deals")) == 1 and deal["dealstage"] == "presentationscheduled"
    assert deal["sprinto_agent_status"] == "meeting_booked" and deal["closedate"] == "2026-12-22T05:30:00.000Z"
    assert len(f.kind("meetings")) == 1 and f.kind("meetings")[0]["hs_meeting_location"] == "https://meet/abc"
    assert len(f.kind("notes")) == 3                                   # first email + their reply + our confirmation
    assert rec["deal_url"] == f"https://app.hubspot.com/contacts/42/record/0-3/{rec['deal']}"
    n = len(f.calls)
    hub.sync("ledgerly.test", LEAD, DRAFT, booked_view(), test=True)  # nothing changed: no calls at all
    assert len(f.calls) == n
    hub2 = HubSpot(tmp_path, "pat-test", f)                            # after a restart: same records, no duplicates
    hub2.sync("ledgerly.test", LEAD, {**DRAFT}, {**booked_view(), "reply_note": "x", "history": booked_view()["history"] + [
        {"who": "them", "at": "2026-12-21T12:00:00+00:00", "text": "thanks!"}]}, test=True)
    assert len(f.kind("deals")) == 1 and len(f.kind("meetings")) == 1 and len(f.kind("notes")) == 4


def test_own_pipeline_used_when_the_account_allows_it(tmp_path):
    f = FakeHub(own_pipeline=True)
    HubSpot(tmp_path, "pat-test", f).sync("ledgerly.test", LEAD, DRAFT, {"outcome": "not_interested", "history": []})
    assert f.kind("deals")[0]["pipeline"] == "p1" and f.kind("deals")[0]["dealstage"] == "s3"   # Closed lost


def test_a_refused_scope_is_kept_as_the_error_and_retried_next_time(tmp_path):
    class NoScope(FakeHub):
        def request(self, method, url, **kw):
            if "contacts/batch/upsert" in url and not getattr(self, "ok", False):
                return R(403, {"category": "MISSING_SCOPES", "message": "missing crm.objects.contacts.write"})
            return super().request(method, url, **kw)
    f = NoScope()
    hub = HubSpot(tmp_path, "pat-test", f)
    rec = hub.sync("ledgerly.test", LEAD, DRAFT, None)
    assert "crm.objects.contacts.write" in rec["error"] and hub.status()["errors"] == 1
    f.ok = True
    assert hub.sync("ledgerly.test", LEAD, DRAFT, None)["error"] is None and hub.status()["synced"] == 1


def test_status_of_each_outcome():
    assert status_of(None) is None
    assert status_of({"outcome": "handed_off"}) == "needs_you"
    assert status_of({"reply_kind": "maybe", "follow_up_at": "2027-03-01"}) == "later"
    assert status_of({"outcome": "opted_out"}) == "opted_out"
    assert status_of({"times_proposed": []}) == "replied"


def test_moved_and_cancelled_meetings_follow_the_calendar(tmp_path):
    f = FakeHub()
    hub = HubSpot(tmp_path, "pat-test", f)
    v = booked_view()
    hub.sync("ledgerly.test", LEAD, DRAFT, v)
    m = f.kind("meetings")[0]
    moved = {**v, "slot": {"start": "2026-12-24T09:30:00Z", "label": "Thu"}, "history": v["history"] + [
        {"who": "them", "at": "2026-12-21T13:00:00+00:00", "text": "can we move it?"}]}
    hub.sync("ledgerly.test", LEAD, DRAFT, moved)
    assert len(f.kind("meetings")) == 1 and m["hs_meeting_start_time"] == "2026-12-24T09:30:00Z"
    gone = {**moved, "outcome": "not_interested", "booking": {}, "slot": {}}
    hub.sync("ledgerly.test", LEAD, DRAFT, gone)
    assert m["hs_meeting_outcome"] == "CANCELED" and f.kind("deals")[0]["sprinto_agent_status"] == "not_interested"


def test_records_are_assigned_to_the_owner_when_the_key_can_read_owners(tmp_path):
    class WithOwner(FakeHub):
        def request(self, method, url, **kw):
            if url.endswith("/crm/v3/owners"):
                return R(200, {"results": [{"id": "77", "email": "me@example.org"}]})
            return super().request(method, url, **kw)
    f = WithOwner()
    HubSpot(tmp_path, "pat-test", f).sync("ledgerly.test", LEAD, DRAFT, booked_view())
    assert f.kind("deals")[0]["hubspot_owner_id"] == "77" and f.kind("meetings")[0]["hubspot_owner_id"] == "77"
