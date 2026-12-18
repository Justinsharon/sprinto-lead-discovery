"""Turn raw HTML into what the model needs: main text, the footer kept apart (certification
badges live there), and the site's own links so the loop can find /careers, /trust, etc."""
import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

NOISE = ["script", "style", "noscript", "svg", "iframe", "form", "template"]
COOKIE = re.compile(r"cookie|consent|gdpr-banner|onetrust", re.I)


@dataclass
class Clean:
    title: str
    text: str          # main content, nav removed
    footer: str
    links: list        # [(absolute_url, anchor_text)]
    js_shell: bool     # page needs JavaScript to show anything


def clean_html(html: str, base_url: str) -> Clean:
    soup = BeautifulSoup(html, "html.parser")
    title = (soup.title.get_text(" ", strip=True) if soup.title else "")[:200]
    links = []
    for a in soup.find_all("a", href=True):
        href = urljoin(base_url, a["href"].strip())
        if href.startswith("http"):
            links.append((href.split("#")[0], a.get_text(" ", strip=True)[:80]))
    # image alt text often carries certification badges ("SOC 2 Type II badge") and customer logos
    alts = [img.get("alt", "") for img in soup.find_all("img") if img.get("alt")]
    for tag in soup(NOISE):
        tag.decompose()
    for tag in soup.find_all(attrs={"class": COOKIE}) + soup.find_all(attrs={"id": COOKIE}):
        tag.decompose()
    footer = " ".join(f.get_text(" ", strip=True) for f in soup.find_all("footer"))
    for tag in soup.find_all(["nav", "footer", "header"]):
        if tag.name == "header" and tag.find(["h1", "h2"]):
            continue  # some heroes sit inside <header>
        tag.decompose()
    text = squash(soup.get_text(" ", strip=True))
    if alts:
        text += "\n[image alt text] " + " | ".join(dict.fromkeys(alts))[:2000]
    js_shell = len(text) < 200 and html.count("<script") > 3
    return Clean(title, text, squash(footer), links, js_shell)


def squash(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def same_site(url: str, domain: str) -> bool:
    host = urlparse(url).netloc.lower().removeprefix("www.")
    return host == domain or host.endswith("." + domain)


def norm(s: str) -> str:
    """Lowercase, fold accents, keep letters/digits and the dots/@ inside email addresses."""
    s = re.sub(r"[^a-z0-9@.]+", " ", ascii_fold(s).lower())
    s = re.sub(r"(?<![a-z0-9])\.|\.(?![a-z0-9])", " ", s)
    return " ".join(s.split())


def ascii_fold(s: str) -> str:
    """'José Núñez' -> 'Jose Nunez'."""
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c))


def quote_in(quote: str, *texts: str) -> bool:
    """Anti-hallucination check: the model's quote must actually appear on the page."""
    q = norm(quote)
    return bool(q) and len(q) >= 3 and any(f" {q} " in f" {norm(t)} " for t in texts)
