# sprinto-lead-discovery

Lead discovery for Sprinto's outbound: find SaaS companies that just raised a Series A–C round,
decide from their public website whether they fit Sprinto's ICP, and surface the right
decision-maker with an email, all in one dashboard you can defend row by row.

```
funding feeds ──► Rubric 1 (qualify) ──► scraping loop (evidence map) ──► Rubric 2 (score) ──► Rubric 3 (contact) ──► dashboard
```

![dashboard](docs/dashboard.png)

## Run it

```bash
pip install -r requirements.txt
python -m sprinto_leads run            # discover from funding feeds, research, find contacts
python -m sprinto_leads serve          # open http://localhost:8000/dashboard/
```

Other commands:

```bash
python -m sprinto_leads discover                 # daily: bank today's funding headlines (RSS keeps only the newest)
python -m sprinto_leads run --domains acme.com,foo.io   # skip discovery: research a given list of websites
python -m sprinto_leads run --max 10 --days 14
python -m examples.make_demo                     # rebuild the fictional demo data
python -m pytest -q
```

The model is Claude, called through OpenRouter. The key goes in `OPENROUTER_API_KEY` (or is
injected by your network proxy). `LEADS_MODEL_FAST` and `LEADS_MODEL_SMART` change the models.

With no `data/leads.json`, the dashboard shows the **demo**: fictional companies on reserved
`.test` domains, produced by running the real loop on made-up pages.

## How a company gets onto the list

1. **Rubric 1, from the news.** Headlines from TechCrunch's fundraising feed and Crunchbase News are
   triaged by a small model (who raised, which round, is it B2B software); plain code keeps only
   Series A–C B2B software, one row per company, most recent first.
2. **Website.** Taken from the company's own link in the funding article. If there is none, the model
   suggests domains and one counts only if its homepage names the company.
3. **The scraping loop** (`sprinto_leads/research.py`). Read the homepage, fill named fields, check in
   code what is still missing, and fetch only the next page that can answer it:
   trust/security → about/product → careers (or its Greenhouse / Lever / Ashby job-board JSON) →
   pricing → customers. It stops when:
   - a gate settles it: **already certified** or **not B2B** → disqualified, no more fetches;
   - the score band can no longer change (the worst case already clears 70, or the best case can't reach 40);
   - the budget is spent: **4 fetches beyond the homepage**, then the company is flagged for a human.
4. **Rubric 2** scores six signals out of 100 in plain code: 70+ qualify, 40–69 review, under 40 drop.
5. **Rubric 3** runs only for qualify / review: the funding article and the site's team/about pages,
   at most 3 fetches. Titles map to the ladder in code: Security/Compliance owner → IT/Infra → CTO /
   VP Eng → Founder/CEO; under 50 people it goes straight to the CTO or founder. Nobody on the ladder →
   human triage, never a junior IC. No LinkedIn.
6. **Email.** Found verbatim on the site (high), built from a pattern learned from another address on the
   site (medium), or the most common startup pattern (low, clearly marked **unverified**, with
   alternatives). A published shared inbox (security@, compliance@) is kept as a fallback.

Every field the model fills carries a verbatim quote and its URL. Code checks the quote is really on the
page; if it isn't, the claim is thrown out and listed in the dashboard.

See [docs/DESIGN.md](docs/DESIGN.md) for the evidence map, the limits and why each decision was made.

## Data and privacy

`data/` holds names and work emails of real people, so it is git-ignored: this repo is public.
The agent reads public pages only, respects robots.txt and bot challenges, and identifies itself
with its own user agent. Check your outreach against GDPR / CAN-SPAM before sending.
