"""Every limit and threshold the agent obeys, in one place, so it can be defended and changed."""
import os

# --- LLM ----------------------------------------------------------------------
# With ANTHROPIC_API_KEY set, Claude is called directly through the Claude API (Anthropic SDK);
# otherwise through OpenRouter. LEADS_LLM_PROVIDER=anthropic|openrouter overrides the choice.
ANTHROPIC_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
PROVIDER = os.environ.get("LEADS_LLM_PROVIDER") or ("anthropic" if ANTHROPIC_KEY else "openrouter")
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_KEY = os.environ.get("OPENROUTER_API_KEY", "set-by-proxy")
_DEFAULT_MODELS = {
    "anthropic": ("claude-haiku-5-5", "claude-sonnet-5-5"),
    "openrouter": ("anthropic/claude-haiku-5.5", "anthropic/claude-sonnet-5.5"),
}[PROVIDER]
MODEL_FAST = os.environ.get("LEADS_MODEL_FAST", _DEFAULT_MODELS[0])   # headline triage, domain guesses
MODEL_SMART = os.environ.get("LEADS_MODEL_SMART", _DEFAULT_MODELS[1])  # extraction, drafting, lessons
# Claude API list prices, USD per million tokens (input, output), for the run's cost estimate.
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2.00, 10.00), "claude-opus-5-5": (4.00, 20.00)}

# --- Discovery (Rubric 1) -----------------------------------------------------
# RSS feeds of funding news. Google News RSS search is NOT used: its robots.txt disallows /rss/search
# for all bots (and names Claude's crawlers), and this agent respects robots.txt. FinSMEs is not used
# either: it answers bots with a 403 challenge, and a challenge is a barrier to respect, not to bypass.
FEEDS = {
    "techcrunch": "https://techcrunch.com/category/fundraising/feed/",
    "crunchbase_news": "https://news.crunchbase.com/feed/",
}
NEWS_WINDOW_DAYS = int(os.environ.get("LEADS_NEWS_WINDOW_DAYS", "30"))   # how far back to read news
FUNDED_RECENT_MONTHS = 18                                                 # Rubric 1 tie-breaker
ALLOWED_ROUNDS = {"series a", "series b", "series c"}
MAX_COMPANIES = int(os.environ.get("LEADS_MAX_COMPANIES", "13"))          # shortlist: 12-13 a week

# --- Scraping loop (Evidence Map) ----------------------------------------------
MAX_RESEARCH_FETCHES = 4      # worst case: 4 fetches beyond the homepage
MAX_CONTACT_FETCHES = 3       # contact discovery gets its own, smaller budget
FETCH_TIMEOUT = 15
MAX_PAGE_BYTES = 2_000_000
PAGE_TEXT_CHARS = 14_000      # what the model sees per page, after cleaning
USER_AGENT = "Mozilla/5.0 (compatible; SprintoLeadResearch/0.1; public pages only)"

# --- Scoring (Rubric 2) ----------------------------------------------------------
QUALIFY_AT = 70
REVIEW_AT = 40

# --- Contact (Rubric 3) ----------------------------------------------------------
EARLY_STAGE_HEADCOUNT = 50

# --- Hunter.io (contact emails) -------------------------------------------------
HUNTER_MAX_CALLS = int(os.environ.get("LEADS_HUNTER_MAX_CALLS", "26"))   # 2 per shortlisted company at most

# --- Drafts and the feedback loop -------------------------------------------------
LESSONS_IN_PROMPT = 6       # top lessons applied to each new draft
EXAMPLES_IN_PROMPT = 2      # before/after examples applied to each new draft
MAX_LESSONS = 15            # memory cap; weakest lessons fall off
PERSONAL_FACTS_TARGET = 3   # a draft that uses 3+ verified facts about the company scores 100
