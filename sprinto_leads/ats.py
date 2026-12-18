"""Scraping is a last resort. When a careers page links to Greenhouse, Lever or Ashby, read their
public job-board JSON instead: structured, stable, and counted by code rather than by the model."""
import re
from urllib.parse import parse_qs, urlparse

COMPLIANCE_RE = re.compile(
    r"complian|\bgrc\b|soc ?2|iso ?27001|information security|infosec|security (engineer|lead|manager|architect|analyst)|"
    r"(head|director|vp) of security|\bciso\b|it audit|security audit", re.I)
CLOUD_RE = re.compile(r"\b(AWS|Amazon Web Services|GCP|Google Cloud|Azure|Kubernetes|Terraform|Docker)\b", re.I)


def board_api(url: str) -> tuple[str, str] | None:
    u = urlparse(url)
    host, parts = u.netloc.lower(), [p for p in u.path.split("/") if p]
    if not parts:
        return None
    if host in ("boards.greenhouse.io", "job-boards.greenhouse.io"):
        token = parts[0]
        if token == "embed":   # boards.greenhouse.io/embed/job_board?for=<token>
            token = (parse_qs(u.query).get("for") or [""])[0]
            if not token:
                return None
        return "greenhouse", f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"
    if host == "jobs.lever.co":
        return "lever", f"https://api.lever.co/v0/postings/{parts[0]}?mode=json"
    if host == "jobs.ashbyhq.com":
        return "ashby", f"https://api.ashbyhq.com/posting-api/job-board/{parts[0]}"
    return None


def parse_board(kind: str, data) -> list[dict]:
    if kind == "greenhouse":
        return [{"title": j.get("title", ""), "text": j.get("content", "")} for j in (data or {}).get("jobs", [])]
    if kind == "lever":
        return [{"title": j.get("text", ""), "text": j.get("descriptionPlain", "")} for j in (data or [])]
    if kind == "ashby":
        return [{"title": j.get("title", ""), "text": j.get("descriptionPlain", "")} for j in (data or {}).get("jobs", [])]
    return []


def fields_from_jobs(jobs: list[dict], url: str) -> dict:
    out = {}
    if not jobs:
        return out
    out["open_roles"] = {"value": len(jobs), "quote": jobs[0]["title"], "url": url, "page": "careers"}
    comp = [j["title"] for j in jobs if COMPLIANCE_RE.search(j["title"])]
    if comp:
        out["compliance_roles"] = {"value": comp[:8], "quote": comp[0], "url": url, "page": "careers"}
    stack = sorted({m.group(1) for j in jobs for m in CLOUD_RE.finditer(j["text"] or "")}, key=str.lower)
    if stack:
        out["cloud_stack"] = {"value": stack, "quote": ", ".join(stack), "url": url, "page": "careers"}
    return out
