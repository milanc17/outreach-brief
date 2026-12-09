#!/usr/bin/env python3
"""Turn a company domain into a draft outreach brief for a Framer GTM rep.

Nothing is ever sent. Every output is a draft for a person to review.
Usage: ./brief acme.com [--company NAME] [--contact "Full Name, Title"] [--peers a.com,b.com,c.com]
                        [--sender NAME] [--team NAME] [--no-search] [--out DIR]
       ./brief demo [--live]
"""
import argparse, base64, datetime as dt, email.utils, html, json, os, re, shutil, statistics
import subprocess, sys, threading, time, urllib.parse, urllib.request
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from checks import count_pages, localisation_check as loc, website_stack  # noqa: E402

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
MAX_SEARCHES = 8
DRAFT = "Draft — nothing sent"
NOEMAIL = "No email: find a verified work address before emailing."
GENERIC_PROOF = {"name": "", "claim": "Framer lets a team design, build and publish its own site.", "url": "https://www.framer.com/"}
DEMO = [("dilitrust", "dilitrust.com"), ("diabetes-uk", "diabetes.org.uk"), ("akzonobel", "akzonobel.com")]

# ---------- helpers ----------
DOMAIN = re.compile(r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")


def clean_domain(s):
    d = re.sub(r"^https?://", "", str(s).strip().lower()).rstrip("/").removeprefix("www.")
    if not DOMAIN.match(d):
        raise ValueError("not a valid domain: %r" % (s,))
    return d


def today():
    v = os.environ.get("BRIEF_TODAY")
    return dt.date.fromisoformat(v) if v else dt.date.today()


def pdate(s):
    try:
        return dt.date.fromisoformat(str(s)[:10])
    except ValueError:
        return None


def months_ago(t, n=6):
    m = t.month - n
    y, m = t.year + (m - 1) // 12, (m - 1) % 12 + 1
    for day in (t.day, 30, 29, 28):
        try:
            return dt.date(y, m, day)
        except ValueError:
            pass


def bday(start, n):
    """The date n business days after start (start rolled to a weekday first)."""
    d = start
    while d.weekday() >= 5:
        d += dt.timedelta(days=1)
    while n:
        d += dt.timedelta(days=1)
        n -= d.weekday() < 5
    return d


def short(d):
    return "%s %s %d" % (d.strftime("%a"), d.strftime("%b"), d.day)


def long(d):
    return "%s, %s %d" % (d.strftime("%A"), d.strftime("%B"), d.day)


def nice(d):
    return "%s %d" % (d.strftime("%b"), d.day)


def wc(text):
    return len(text.split())


def fetch(url, timeout=15, limit=2_000_000, raw=False):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/json,*/*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(limit)
        return r.geturl(), data if raw else data.decode("utf-8", "replace")


def get_json(url, timeout=15):
    return json.loads(fetch(url, timeout, 8_000_000)[1])


def capped(fn, secs, *a):
    """Run fn(*a) in a daemon thread. Returns (result, error). error is 'timed out' or the exception."""
    box = {}

    def go():
        try:
            box["r"] = fn(*a)
        except Exception as ex:  # noqa: BLE001 - each step degrades to a flag
            box["e"] = "%s: %s" % (type(ex).__name__, str(ex)[:120])

    th = threading.Thread(target=go, daemon=True)
    th.start()
    th.join(secs)
    if th.is_alive():
        return None, "timed out after %ds" % secs
    return box.get("r"), box.get("e")


def text_of(s):
    s = re.sub(r"(?i)<(?:br|/p|/li|/h\d|/div)[^>]*>", "\n", html.unescape(s or ""))
    s = html.unescape(re.sub(r"<[^>]+>", " ", s))
    return re.sub(r"[ \t\r\f\v]+", " ", re.sub(r"\n\s*\n+", "\n", s)).strip()


def safe_url(u):
    return u if re.match(r"^https?://", str(u or "")) else ""


# ---------- signal types and scoring ----------
FIT_WEB = "Framer lets a marketing team design, build and publish its own site, so page changes don't wait for developers."
FIT_LAUNCH = "Framer lets a communications team build and edit a launch site itself, so a new name can go live when it is needed."
FIT_TEAM = "Framer lets marketing teams launch pages themselves, without a new developer build each time."
TYPES = {
    "migration": dict(usually="when page changes still go through developers, the new CMS ends up as slow as the old one", label="CMS migration", strength="strong", doing="moving its website to a new CMS", subject="CMS move", fit=FIT_WEB, obj="cms",
                      q="Is the new CMS already chosen, or still open?", risk="The destination CMS may already be chosen. Ask before pitching."),
    "redesign": dict(usually="when every new page still needs a developer or agency, the new site falls behind the team’s plans within months", label="Website redesign", strength="strong", doing="planning a new website", subject="New website", fit=FIT_WEB, obj="agency",
                     q="Is the new site still being scoped, or already with an agency?", risk="An agency may already own the build and the platform choice."),
    "rebrand": dict(usually="when a launch site waits on the main platform’s release cycle, it goes live with less than the brand needs, and every later update joins the same queue", label="Rebrand", strength="strong", doing="preparing a rebrand", subject="Rebrand launch", fit=FIT_LAUNCH, obj="closing",
                    q="What do you want people to understand about the new brand when it launches?", risk="The new site may be planned inside the current platform or with an agency."),
    "bottleneck": dict(usually="when every page change waits for a developer, campaigns go live later than planned", label="Website bottleneck", strength="strong", doing="trying to publish without developers", subject="Publishing speed", fit=FIT_WEB, obj="agency",
                       q="Who builds new pages today?", risk="The bottleneck may be a process problem, not a platform problem."),
    "merger": dict(usually="when the combined company’s site waits on two platforms and two teams, it launches late or thin", label="Acquisition or merger", strength="medium", doing="going through a merger or acquisition", subject="Merger and site", fit=FIT_LAUNCH, obj="closing",
                   q="Is a site for the combined company planned for closing day?", risk="The team may not discuss the combined company before closing."),
    "merger_done": dict(usually="after a merger closes, the combined company’s site often stays on two platforms and two teams, so the new brand launches late or thin", label="Acquisition or merger", strength="medium", doing="completing a merger or acquisition", subject="Post-merger site", fit=FIT_LAUNCH, obj="agency",
                        q="Which platform will the combined company’s site run on, and who owns it?", risk="The combined team may already have chosen a platform and an agency."),
    "leader": dict(usually="new marketing leaders spend their first months waiting on developer tickets for page changes", label="New leader", strength="strong", doing="welcoming a new marketing, brand or digital leader", subject="New role", fit=FIT_TEAM, obj="generic",
                   q="What are your first priorities for the website?", risk="A new leader may keep the current platform and agency for the first months."),
    "hiring": dict(usually="when a new hire inherits a site only developers can change, their first months go into tickets instead of pages", label="Hiring for the website", strength="medium", doing="hiring for web, digital or brand roles", subject="Web hiring", fit=FIT_TEAM, obj="generic",
                   q="Who owns the website day to day once this role is filled?", risk="A hire alone says little about the platform. The team may be happy with its setup."),
    "event": dict(usually="when event pages need their own build, they go live late and leave less time to promote them", label="Timing hint (modifier, not scored)", strength="timing", doing="planning an event that needs pages", subject="Event pages", fit=FIT_TEAM, obj="generic",
                  q="How long does it take to get event pages live today?", risk="Event pages may already have a fixed process or vendor."),
    "partnership": dict(label="Partnership", strength="weak", doing="announced a partnership", subject="Partnership", fit=FIT_TEAM, obj="generic", q="", risk=""),
    "divestment": dict(label="Divestment", strength="weak", doing="completed a divestment", subject="Divestment", fit=FIT_TEAM, obj="generic", q="", risk=""),
    "relaunch": dict(label="Site relaunch", strength="weak", doing="relaunched its site", subject="Site relaunch", fit=FIT_TEAM, obj="generic", q="", risk=""),
}
OBJECTIONS = {
    "cms": ("“We’ve already chosen a CMS.”", "Makes sense. Is it signed, or still being evaluated? If it’s signed, I’ll step back. If it’s open, 20 minutes gives you a benchmark against your own criteria."),
    "agency": ("“Our agency handles the site.”", "Makes sense, and I’m not suggesting you change that. My question is about the pages your team launches between releases. If those already go live quickly, I’ll leave it there."),
    "closing": ("“We can’t discuss that before it closes.”", "Understood. I’m not asking about the deal, only how your team plans to publish the site. If it’s easier, we can talk after closing."),
    "generic": ("“We’re happy with our setup.”", "Good to hear. I’m only asking how a new page goes live today. If it’s quick and your team does it alone, I’ll leave it there."),
}


def tinfo(sig):
    """Type entry for a signal: a completed merger gets its own wording, not the 'closing day' questions."""
    return TYPES["merger_done" if sig["type"] == "merger" and sig.get("completed") else sig["type"]]


def lab(s):
    """Display label: a medium hiring signal is an adjacent role, not the website."""
    return "Hiring (adjacent role)" if s["type"] == "hiring" and s["strength"] == "medium" else TYPES.get(s["type"], {}).get("label", s["type"])


def points(s, t):
    d = pdate(s.get("date"))
    if not d or s.get("strength") not in ("strong", "medium") or d > t or d < months_ago(t):
        return 0
    age = (t - d).days
    return {"strong": 4 if age < 90 else 3, "medium": 2 if age < 90 else 1}[s["strength"]]


def score(signals, t):
    """Main signal points + 1 per extra independent type (max +2). One event (same "event" id) counts once, as its strongest signal."""
    best = {}
    for i, s in enumerate(signals):
        p, k = points(s, t), s.get("event") or ("#%d" % i)
        if p and p > best.get(k, (0, 0))[0]:
            best[k] = (p, i)
    scored = list(best.values())
    if not scored:
        return {"value": 0, "main": None, "explanation": "No strong or medium signal with a date inside the last 6 months (since %s)." % months_ago(t).isoformat()}
    p, mi = max(scored, key=lambda x: (x[0], signals[x[1]]["type"] != "leader", signals[x[1]]["date"]))
    main = signals[mi]
    extra = sorted({signals[i]["type"] for _, i in scored if signals[i]["type"] != main["type"]})[:2]
    age = (t - pdate(main["date"])).days
    why = "Main signal: %s, %s, %d days old = %d." % (lab(main), main["strength"], age, p)
    if extra:
        why += " +%d for independent events of a different type: %s." % (len(extra), ", ".join(lab(next(signals[i] for _, i in scored if signals[i]["type"] == x)) for x in extra))
    hint = next((s for s in signals if s.get("strength") == "timing"), None)
    if hint:
        why += " Timing hint: %s, %s (raises urgency, adds no points)." % (TYPES[hint["type"]]["subject"].lower(), nice(pdate(hint["date"])))
    return {"value": p + len(extra), "main": mi, "explanation": why + " Total %d (max 6). Window: since %s." % (p + len(extra), months_ago(t).isoformat())}


# ---------- style checks ----------
BANNED = ["hope this finds you well", "hope you're well", "hope you’re well", "i hope", "game-changer", "game changer", "revolutionary", "cutting-edge",
          "leverage", "synergy", "unlock", "supercharge", "best-in-class", "world-class", "amazing", "exciting opportunity", "touch base",
          "circle back", "you must be", "as a busy", "pick your brain"]


def banned(text):
    low = text.lower()
    return [b for b in BANNED if b in low]


def style_checks(b):
    out = []
    em = b.get("email")
    if em:
        body, first = em["body"], em["body"].strip().split("\n")[0]
        n, subj, pname = wc(body), em["subject"], b.get("angle", {}).get("proof", {}).get("name", "")
        out.append({"draft": "Email", "checks": [
            {"rule": "Body 80-140 words", "ok": 80 <= n <= 140, "detail": "%d words" % n},
            {"rule": "Subject 1-4 words, no “your”", "ok": 1 <= wc(subj) <= 4 and "your" not in subj.lower(), "detail": "“%s”" % subj},
            {"rule": "First line is an observation", "ok": not first.rstrip().endswith("?") and not re.match(r"(?i)(i’m|i'm|i am|my name|we are|framer is|it’s|it's)\b", first), "detail": first[:60]},
            {"rule": "Exactly one question", "ok": body.count("?") == 1, "detail": "%d question mark(s)" % body.count("?")},
            {"rule": "Says what we usually see at Framer", "ok": "What we usually see at Framer" in body, "detail": "found" if "What we usually see at Framer" in body else "missing"},
            {"rule": "Names a customer or flags missing proof", "ok": bool(pname and pname in body) or any(f["text"].startswith("No matching customer story") for f in b.get("flags", [])), "detail": pname or "no customer, flagged"},
            {"rule": "No banned phrases", "ok": not banned(body + " " + subj), "detail": ", ".join(banned(body + " " + subj)) or "none"}]})
    li = b.get("linkedin")
    if li:
        out.append({"draft": "LinkedIn note", "checks": [
            {"rule": "Under 300 characters", "ok": len(li) < 300, "detail": "%d characters" % len(li)},
            {"rule": "Exactly one question", "ok": li.count("?") == 1, "detail": "%d question mark(s)" % li.count("?")},
            {"rule": "No banned phrases", "ok": not banned(li), "detail": ", ".join(banned(li)) or "none"}]})
    ca = b.get("call")
    if ca:
        txt = " ".join([ca["opener"]] + ca["questions"] + [ca["ask"]])
        out.append({"draft": "Call prep", "checks": [
            {"rule": "Opener states what we saw, no compliment", "ok": not re.search(r"(?i)\b(love|impressive|congrat\w*|amazing)\b", ca["opener"]), "detail": ca["opener"][:60]},
            {"rule": "No assumed situation or banned phrases", "ok": not banned(txt), "detail": ", ".join(banned(txt)) or "none"}]})
    return out


BAR = re.compile(r"(?i)success|measur|kpi|faster|convert|conversion|raise more")


DUTY = re.compile(r"(?i)(lead|own|manage|design|drive|build|develop|run|partner|work|collaborate|create|support|deliver)\b")


def best_crit(crits):
    """Prefer sentences that state an outcome ("success", "faster", "convert") over context sentences."""
    return sorted(crits, key=lambda c: (not BAR.search(c), wc(c)))


# ---------- the run: counters and flags ----------
class Run:
    def __init__(self, no_search=False):
        self.searches, self.flags, self.notes = 0, [], []
        self.lock = threading.Lock()
        self.fc = (not no_search) and bool(shutil.which("firecrawl"))
        self.no_search = no_search
        if not self.fc:
            self.flag("check", "Firecrawl search was skipped (%s). News and contact search used keyless sources only, so coverage is thinner." %
                      ("--no-search" if no_search else "CLI not installed"))

    def flag(self, kind, text):
        with self.lock:
            if text not in [f["text"] for f in self.flags]:
                self.flags.append({"kind": kind, "text": text})

    def search(self, query, news=False):
        """One Firecrawl search. Returns a list of result dicts, or None when unavailable."""
        with self.lock:
            if not self.fc or self.searches >= MAX_SEARCHES:
                return None
            self.searches += 1
        cmd = ["firecrawl", "search", query, "--limit", "8", "--sources", "news" if news else "web", "--json", "--timeout", "30000"] + (["--tbs", "qdr:y"] if news else [])
        try:
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout
            if out.strip().startswith("No results"):
                return []
            data = json.loads(out)["data"]
            return data.get("news" if news else "web", [])
        except Exception as ex:  # noqa: BLE001
            self.fc = False
            self.flag("check", "Firecrawl search failed (%s). Fell back to keyless sources." % type(ex).__name__)
            return None


# ---------- step 1: company ----------
FRAMER = re.compile(r"framerusercontent\.com|content=\"Framer|framer\.website|data-framer-", re.I)


def brand_name(site, title):
    """Use the casing of the page title when it matches og:site_name case-insensitively ("DiliTrust", not "Dilitrust")."""
    m = re.search(r"(?<![\w])%s(?![\w])" % re.escape(site), title or "", re.I)
    return m.group(0) if m else site


def company_info(domain, run, name):
    page, final = "", "https://" + domain
    try:
        final, page = fetch("https://" + domain, 20)
    except Exception as ex:  # noqa: BLE001
        run.flag("check", "Could not open https://%s (%s). Company name, platform and Framer check are unknown." % (domain, type(ex).__name__))
    if not name:
        m = re.search(r'(?is)<meta[^>]+property=["\']og:site_name["\'][^>]+content=["\']([^"\']+)', page) or \
            re.search(r'(?is)<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:site_name', page)
        t = re.search(r"(?is)<title[^>]*>(.*?)</title>", page)
        parts = [x.strip() for x in re.split(r"\s[|\-–—:]\s", html.unescape(t.group(1)))] if t else []
        stem = domain.split(".")[0]
        og = re.search(r'(?is)<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)', page) or re.search(r'(?is)<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:title', page)
        name = brand_name(html.unescape(m.group(1)).strip(), html.unescape((t.group(1) if t else "") + " | " + (og.group(1) if og else ""))) if m else next((x for x in parts if stem in re.sub(r"[^a-z0-9]", "", x.lower())), parts[0] if parts else "")
        name = name or stem.capitalize()
    plat = website_stack.platform_of(website_stack.detect(page))[0] if page else "unknown"
    if FRAMER.search(page):
        run.flag("stop", "Already uses Framer: Framer markers were found on the homepage (framerusercontent.com or a Framer generator tag). Check before reaching out.")
    elif page:
        run.flag("check", "Framer check: no Framer markers found on the homepage on %s. No public evidence of Framer usage found." % nice(today()))
    return name[:80], plat, page, final


# ---------- step 2a: job boards ----------
ATS = {
    "lever": (r"jobs\.lever\.co/([a-z0-9_.-]+)", "https://api.lever.co/v0/postings/%s?mode=json", "https://jobs.lever.co/%s"),
    "greenhouse": (r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board\?for=)?([a-z0-9_.-]+)", "https://boards-api.greenhouse.io/v1/boards/%s/jobs?content=true", "https://boards.greenhouse.io/%s"),
    "ashby": (r"jobs\.ashbyhq\.com/([a-z0-9_.%-]+)", "https://api.ashbyhq.com/posting-api/job-board/%s?includeCompensation=false", "https://jobs.ashbyhq.com/%s"),
    "workable": (r"apply\.workable\.com/([a-z0-9_-]+)", "https://apply.workable.com/api/v1/widget/accounts/%s", "https://apply.workable.com/%s"),
    "recruitee": (r"([a-z0-9-]+)\.recruitee\.com", "https://%s.recruitee.com/api/offers/", "https://%s.recruitee.com"),
}
TITLE_OK = re.compile(r"(?i)\b(web|website|digital|cms|content|brand|marketing|design|seo|growth|communications?|campaign|locali[sz]ation)\b")
AD_KINDS = [
    ("migration", r"(?i)\b(?:migrat\w+|re-?platform\w*|new (?:[\w-]+ ){0,3}cms|cms (?:migration|replacement|selection|implementation)|(?:mov\w+|transition\w*|switch\w*)\b[^.\n]{0,80}\bcms\b|from (?:wordpress|drupal|sitecore|aem)\b[^.\n]{0,40}\bto\b)"),
    ("redesign", r"(?i)\b(?:re-?design\w*|website relaunch|new website|new site|site relaunch|re-?build\w* (?:our |the )?(?:web)?site|website overhaul)"),
    ("rebrand", r"(?i)\b(?:rebrand\w*|brand refresh|new brand identity)"),
    ("bottleneck", r"(?i)(?:without (?:needing |relying on )?(?:developers|engineers|engineering|developer support)|no[- ]code\b|(?:reduce|reducing)[^.\n]{0,30}(?:reliance|dependency|dependence) on (?:developers|engineering|agencies))"),
]
CRITERIA = re.compile(r"(?i)\b(faster|conversion|convert\w*|leads|raise more|reach|kpi\w*|success|measured)\b")
DEST = re.compile(r"\b(Webflow|Contentful|Sanity|Storyblok|Sitecore|AEM|Adobe Experience Manager|WordPress VIP|HubSpot CMS)\b")
PLATFORMS = re.compile(r"\b(Webflow|Contentful|Sanity|Storyblok|Sitecore|AEM|Adobe Experience Manager|WordPress VIP|HubSpot CMS|WordPress|Drupal|Squarespace|Wix|Shopify|TYPO3)\b")
WEB_ROLE = re.compile(r"(?i)\b(?:web|website|front-?end|cms)\b")  # in the title
WEB_DUTY = re.compile(r"(?i)\b(?:own|manage|maintain|run|update|publish|build)\w*\b[^.\n]{0,40}\b(?:website|web ?site|cms)\b")  # in the ad text
LANGS = re.compile(r"\b(English|French|German|Spanish|Italian|Dutch|Portuguese|Swedish|Danish|Norwegian|Finnish|Polish|Japanese|Chinese|Korean|Arabic)\b")


def parse_postings(kind, slug, data):
    out = []
    if kind == "lever":
        for j in data:
            ms = j.get("createdAt")
            body = "\n".join([j.get("openingPlain", ""), j.get("descriptionPlain", "")] + [l.get("text", "") + "\n" + text_of(l.get("content", "")) for l in j.get("lists", [])] + [j.get("additionalPlain", "")])
            out.append((j.get("text", ""), j.get("hostedUrl", ""), dt.date.fromtimestamp(ms / 1000) if ms else None, body))
    elif kind == "greenhouse":
        for j in data.get("jobs", []):
            out.append((j.get("title", ""), j.get("absolute_url", ""), pdate(j.get("first_published") or j.get("updated_at")), text_of(j.get("content", ""))))
    elif kind == "ashby":
        for j in data.get("jobs", []):
            out.append((j.get("title", ""), j.get("jobUrl", ""), pdate(j.get("publishedAt")), j.get("descriptionPlain") or text_of(j.get("descriptionHtml", ""))))
    elif kind == "workable":
        for j in data.get("jobs", []):
            out.append((j.get("title", ""), j.get("url", ""), pdate(j.get("published_on") or j.get("created_at")), text_of(j.get("description", ""))))
    else:
        for j in data.get("offers", []):
            out.append((j.get("title", ""), j.get("careers_url", ""), pdate(j.get("published_at") or j.get("created_at")), text_of(j.get("description", "") + "\n" + j.get("requirements", ""))))
    return [{"title": a, "url": u, "date": d, "text": t, "board": kind, "slug": slug} for a, u, d, t in out if a]


def find_boards(domain, name, page, run):
    """ATS boards linked from the homepage and careers pages, plus guesses from the domain name. Returns {(kind, slug): linked?}."""
    blob = page
    for p in ("/careers", "/jobs", "/careers/"):
        try:
            blob += fetch("https://" + domain + p, 10)[1]
        except Exception:  # noqa: BLE001
            pass
    boards = {}
    for kind, (rx, _, _) in ATS.items():
        for m in re.finditer(rx, blob, re.I):
            if m.group(1).lower() not in ("embed", "www", "api", "careers"):
                boards[(kind, m.group(1).lower())] = True
    stem = domain.split(".")[0]
    for g in {stem, re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-"), re.sub(r"[^a-z0-9]", "", name.lower())}:
        for kind in ATS:
            boards.setdefault((kind, g), False)
    return boards


def load_board(key):
    kind, slug = key
    return parse_postings(kind, slug, get_json(ATS[kind][1] % slug, 12))


def classify_ad(p):
    for kind, rx in AD_KINDS:
        m = re.search(rx, p["text"])
        if m:
            sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", p["text"]) if 20 <= len(s.strip()) <= 400]
            ev = next((s for s in sents if re.search(rx, s)), p["text"][max(0, m.start() - 80): m.end() + 120])
            return kind, ev, [s for s in sents if CRITERIA.search(s) and wc(s) >= 8][:2]
    return None, "", []


def job_signals(domain, name, page, run):
    t = today()
    boards = find_boards(domain, name, page, run)
    posts, found, results = [], [], []
    threads = []
    for key, linked in boards.items():
        def go(key=key, linked=linked):
            ps, err = capped(load_board, 20, key)
            if ps:
                results.append((key, linked, ps))
        th = threading.Thread(target=go, daemon=True)
        th.start()
        threads.append(th)
    for th in threads:
        th.join(25)
    token = re.sub(r"[^a-z0-9]", "", domain.split(".")[0])
    for key, linked, ps in results:
        if not linked and not any(token in re.sub(r"[^a-z0-9]", "", (p["text"] + p["title"]).lower()) for p in ps):
            continue  # a guessed board that may belong to another company
        found.append((key, linked, len(ps)))
        posts += ps
        if not linked:
            run.flag("check", "The %s job board %s was guessed from the company name, not linked from its site. Confirm it belongs to this company." % (key[0], ATS[key[0]][2] % key[1]))
    if not found:
        run.flag("check", "No job board found (checked Lever, Greenhouse, Ashby, Workable and Recruitee). Check the careers page by hand.")
        return []
    rel = [p for p in posts if TITLE_OK.search(p["title"]) and p["date"] and months_ago(t) <= p["date"] <= t]
    events = []
    for p in sorted(rel, key=lambda x: x["date"], reverse=True):
        kind, ev, crit = classify_ad(p)
        names = sorted(set(DEST.findall(p["text"])))
        if names:
            run.flag("stop" if kind else "check", "Destination may already be chosen: the %s ad names %s. Read the ad to see if it is the destination or only experience asked for." % (p["title"], ", ".join(names)))
        facts = []
        m = re.search(r"(?i)reports? to\s*:?\s*(?:the )?([^\n.;(]{3,80})", p["text"])
        if m:
            facts.append("Reports to: " + m.group(1).strip())
        lg = sorted(set(LANGS.findall(p["text"])))
        n = re.search(r"(?i)\b(\d+|two|three|four|five|six|seven|eight|nine|ten)\+? languages", p["text"])
        if n or len(lg) >= 2:
            facts.append("Languages: " + (n.group(0) if n else ", ".join(lg)))
        pl = sorted(set(PLATFORMS.findall(p["text"])))
        if pl:
            facts.append("Platforms named: " + ", ".join(pl))
        board = {"lever": "Lever", "greenhouse": "Greenhouse", "ashby": "Ashby", "workable": "Workable", "recruitee": "Recruitee"}[p["board"]]
        web = bool(WEB_ROLE.search(p["title"]) or WEB_DUTY.search(p["text"]))
        events.append({"type": kind or "hiring", "strength": "strong" if kind or web else "medium", "date": p["date"].isoformat(),
                       "evidence": ev if kind else "Open role: %s." % p["title"] if web else "Open role (adjacent): %s." % p["title"], "source": "%s job ad on %s" % (p["title"], board), "url": p["url"],
                       "title": p["title"], "notes": "; ".join(facts), "criteria": crit, "reports_to": m.group(1).strip() if m else ""})
    return events


# ---------- step 2b: news ----------
NEWS = [
    ("rebrand", r"(?i)rebrand|new name|renam(?:e|ed|ing)|will be called|to be called|new brand identity|new logo"),
    ("redesign", r"(?i)new (?:web)?site|website (?:redesign|relaunch|overhaul)|relaunch\w*|redesign\w*|revamp\w*"),
    ("merger", r"(?i)acqui(?:re|res|red|sition)\w*|merger|merge[sd]?\b|takeover|\bbuys\b|to buy"),
    ("leader", r"(?i)(?:appoint|names?|hires?|welcomes?|joins?)\b.*\b(?:chief marketing|cmo|chief digital|chief brand|head of (?:marketing|communications|digital|brand)|(?:marketing|communications) director|director of (?:marketing|communications|digital|brand))"),
]
FUTURE = re.compile(r"(?i)\b(will|to be|plans?|upcoming|set to|soon|to become|to launch|ahead of)\b")
DONE = re.compile(r"(?i)\b(launch(?:es|ed)|unveil\w*|goes live|now live|relaunched|debuts?)\b")


def rel_date(s, t):
    s = (s or "").strip()
    m = re.match(r"(?i)(\d+|an?)\s+(minute|hour|day|week|month|year)s?\s+ago", s)
    if m:
        n = 1 if m.group(1).lower().startswith("a") else int(m.group(1))
        return t - dt.timedelta(days={"minute": 0, "hour": 0, "day": 1, "week": 7, "month": 30, "year": 365}[m.group(2).lower()] * n), True
    for f in ("%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(s, f).date(), False
        except ValueError:
            pass
    try:
        return email.utils.parsedate_to_datetime(s).date(), False
    except (TypeError, ValueError, IndexError):
        return None, False


def classify_news(title):
    for kind, rx in NEWS:
        if re.search(rx, title):
            if kind == "redesign" and DONE.search(title):
                return "relaunch", "weak"
            if kind == "rebrand":
                return kind, "strong" if FUTURE.search(title) else "medium"
            return kind, TYPES[kind]["strength"]
    return None, None


COMPLETED = re.compile(r"(?i)\b(?:complet\w+|clos(?:es|ed|ing)|finali[sz]\w+)\b[^.]{0,40}\b(?:merger|acquisition|takeover|deal)\b|\b(?:merger|acquisition|takeover|deal)\b[^.]{0,20}\b(?:completed|closed|finali[sz]ed)\b")
NOT_YET = re.compile(r"(?i)\b(?:following|after|upon|once|until|before|when|expected|to|will|set to)\s+(?:be\s+)?(?:a\s+|the\s+)?(?:complet\w+|clos\w+|finali[sz]\w+)")
CAPS = re.compile(r"\b[A-Z][a-zA-Z]{3,}\b")
GENERIC = {"announce", "announces", "announced", "name", "names", "named", "company", "group", "rebrand", "brand", "news", "with", "over", "amid", "after"}


def _topic(title):
    return re.split(r"\s+[|–—-]\s+(?=[^|–—-]*$)", title)[0]  # drop the " - Publisher" tail


def tag_events(events, name):
    """Merger status and deal linking, on dated news events (mutates them).
    - completed: the newest 'completed' merger headline is not older than any merger headline (pending wins on a newer one).
    - same deal: a rebrand that names a party also named in a merger headline (or is itself about a merger) is one event with the merger, so it scores once.
    ponytail: proper-noun overlap, not entity resolution; swap in an LLM or a name list if it mislinks."""
    mer = [e for e in events if e["type"] == "merger"]
    if not mer:
        return
    done = [e["date"] for e in mer if COMPLETED.search(e["headline"]) and not NOT_YET.search(e["headline"])]
    last = max(e["date"] for e in mer)
    closed = bool(done) and max(done) >= last
    if closed:
        for e in mer:
            e["completed"] = True
    own = {w.lower() for w in re.findall(r"[A-Za-z]{3,}", name)}
    known = set().union(*({w.lower() for w in CAPS.findall(_topic(e["headline"]))} for e in mer)) - own - GENERIC
    for e in events:
        if e["type"] == "merger" or (e["type"] == "rebrand" and (known & ({w.lower() for w in CAPS.findall(_topic(e["headline"]))} - own - GENERIC) or re.search(NEWS[2][1], e["headline"]))):
            e["event"] = "deal"
            if e["type"] == "rebrand" and not closed:
                # the new name takes effect when the pending deal closes: an upcoming rebrand is strong (GTM Signals), the merger is its cause
                e["strength"] = "strong"
                e["new_name"] = next((n for n in (new_name(m["headline"]) for m in mer) if n), "")


def news_signals(name, run):
    t, items, rss = today(), [], False
    qs = ["%s rebrand new name" % name, "%s acquisition merger" % name,
          "%s appoints new chief marketing officer head of marketing communications" % name, "%s new website redesign" % name]
    res = [None] * 4

    def go(i):
        res[i] = run.search(qs[i], news=True)
    ths = [threading.Thread(target=go, args=(i,), daemon=True) for i in range(4)]
    for th in ths:
        th.start()
    for th in ths:
        th.join(75)
    for r in res:
        for x in r or []:
            items.append((x.get("title", ""), x.get("url", ""), x.get("date", ""), ""))
    if all(r is None for r in res):  # Firecrawl unavailable: Google News RSS
        rss = True
        try:
            xml = fetch("https://news.google.com/rss/search?q=%s&hl=en-US&gl=US&ceid=US:en" % urllib.parse.quote('"%s" when:180d' % name), 15)[1]
            for it in ET.fromstring(xml).iter("item"):
                src = it.findtext("source") or ""
                items.append((it.findtext("title", ""), it.findtext("link", ""), it.findtext("pubDate", ""), src))
            run.flag("check", "News came from Google News RSS. Its links are Google redirects: open each to confirm the original source.")
        except Exception as ex:  # noqa: BLE001
            run.flag("check", "News search failed (%s). No news signals were checked." % type(ex).__name__)
    key = re.sub(r"[^a-z0-9]", "", name.lower())
    events, leads, seen = [], [], set()
    for title, url, date, src in items:
        if not url or url in seen or key not in re.sub(r"[^a-z0-9]", "", title.lower()):
            continue
        seen.add(url)
        kind, strength = classify_news(title)
        if not kind:
            continue
        d, approx = rel_date(date, t)
        label = "%s%s" % (title, " (%s)" % src if src else "")
        if d is None:
            leads.append({"text": "%s: date unknown, not scored" % label, "url": url})
        elif months_ago(t) <= d <= t:
            if kind == "relaunch":
                run.flag("stop", "News suggests the site was relaunched recently (%s). A site relaunched in the last 6 months is a disqualifier: check %s." % (title, url))
                continue
            events.append({"type": kind, "strength": strength, "date": d.isoformat(), "evidence": title + (". Date is approximate: the news listing says “%s”." % date if approx else ""),
                           "source": "News: " + label, "url": url, "approx": approx, "headline": title, "notes": "Google redirect link" if rss else ""})
    tag_events(events, name)
    return events, leads


def merge_events(events):
    """Same type within 21 days = one event. Newest first; later duplicates become extra sources."""
    out = []
    for e in sorted(events, key=lambda x: x["date"], reverse=True):
        for o in out:
            if o["type"] == e["type"] and (e["type"] == "hiring" or abs((pdate(o["date"]) - pdate(e["date"])).days) <= 21):
                o.setdefault("also", []).append([e["source"], e["url"]])
                break
        else:
            out.append(e)
    return out


# ---------- step 3: supporting signals ----------
KEPT = re.compile(r"(?i)(?:^|/)(landing|lp|campaigns?|solutions?|locations?|stores?|offices?|careers?|jobs|events?)(?:/|$)")
BULK = re.compile(r"(?i)^/(?:[a-z]{2}(?:[-_][a-z]{2})?/)?(blog|news|docs|help|support|forum|articles|press|resources|insights|community|learn)(?:/|$)")


def sitemap_pages(domain):
    urls = []

    def get(u):
        t = count_pages.fetch(u)
        if "<urlset" in t:
            urls.extend(html.unescape(x.strip()) for x in re.findall(r"<loc>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</loc>", t, re.S))
        return t
    r = count_pages.count(domain, get)
    return r, sorted(set(urls))


def support_complexity(domain, peers):
    r, urls = sitemap_pages(domain)
    sup = {"name": "Website complexity", "links": [["Sitemap", "https://%s/sitemap.xml" % domain]], "hypothesis": "More pages and versions may mean more to manage. Never stated as fact."}
    if r["status"] == "unknown":
        return dict(sup, status="unverified", observation="No readable sitemap, so the page count is unknown.")
    n = r["pages"]
    paths = [re.sub(r"^https?://[^/]+", "", u) or "/" for u in urls]
    loc_n = sum(1 for p in paths if loc.LOCALE.match(p.strip("/").split("/")[0] or "-"))
    kept = loc_n + sum(1 for p in paths if KEPT.search(p) and not loc.LOCALE.match(p.strip("/").split("/")[0] or "-"))
    top = {}
    for p in paths:
        seg = p.strip("/").split("/")[0] or "(home)"
        seg = "/xx/ (locale)" if loc.LOCALE.match(seg) else "/%s/" % seg
        top[seg] = top.get(seg, 0) + 1
    pat = ", ".join("%s %d" % kv for kv in sorted(top.items(), key=lambda kv: -kv[1])[:3])
    obs = "Sitemap lists %d pages%s (status %s). Top path patterns: %s." % (n, " or more" if r["status"] == "partial" else "", r["status"], pat)
    if not peers:
        return dict(sup, status="unverified", observation=obs + " No peers given, so it can't be compared.")
    counts, notes = [], []
    res = {}

    def one(p):
        res[p] = capped(count_pages.count, 60, p)[0]
    ths = [threading.Thread(target=one, args=(p,), daemon=True) for p in peers]
    for th in ths:
        th.start()
    for th in ths:
        th.join(70)
    for p in peers:
        c = res.get(p)
        if c and c["pages"] != "":
            counts.append(c["pages"])
            notes.append("%s %d" % (p, c["pages"]))
        else:
            notes.append("%s unreadable" % p)
    obs += " Peers: %s." % ", ".join(notes)
    if len(counts) < 3:
        return dict(sup, status="unverified", observation=obs + " Needs 3 or more peers with a readable sitemap.")
    med = statistics.median(counts)
    ok = n >= 2 * med and kept >= n - med
    bulk = sum(1 for p in paths if BULK.match(p))
    obs += " Median %s. %d of %d pages are locale, campaign, landing, solution, location or careers pages; %d are blog, docs or help." % (med, kept, n, bulk)
    return dict(sup, status="verified" if ok else "absent", observation=obs)


def support_infra(domain):
    sup = {"name": "Disconnected infrastructure", "links": [], "hypothesis": "Separate platforms may mean fragmented ownership or slower publishing. Never stated as fact."}
    hosts, note = [domain, "www." + domain], ""
    try:
        hosts += [h for h in website_stack.subdomains(domain, lambda u: fetch(u, 20, 8_000_000)) if h not in hosts]
    except Exception as ex:  # noqa: BLE001
        note = " Subdomain scan failed (%s, crt.sh is often busy), so only the main site was checked." % type(ex).__name__
    hosts = hosts[:25]
    cache = {}

    def one(h):
        try:
            cache["https://" + h] = fetch("https://" + h, 12, 3_000_000)
        except Exception:  # noqa: BLE001
            pass
    ths = [threading.Thread(target=one, args=(h,), daemon=True) for h in hosts]
    for th in ths:
        th.start()
    for th in ths:
        th.join(40)
    snap = dict(cache)
    rows = website_stack.check(hosts, lambda u: snap[u], own={domain})
    mine = [r for r in rows if r["counts"] == "yes"]
    v = website_stack.verdict(rows)
    obs = "%s. Sites read: %s.%s" % (v, ", ".join("%s: %s" % (r["site"], r["platform"]) for r in rows) or "none", note)
    sup["links"] = [[r["site"], "https://" + r["site"]] for r in mine][:6]
    return dict(sup, status="verified" if v.startswith("Disconnected") else "absent" if v.startswith("Single") and not note else "unverified", observation=obs)


def support_loc(domain):
    sup = {"name": "Localization", "links": [], "hypothesis": "Translations may wait on a manual process or on developers. Sitemap dates can reflect republishing, so compare the pages by eye."}
    dates, links = loc.read_sitemaps(domain)
    if not dates:
        return dict(sup, status="unverified", observation="No readable sitemap, so language versions can't be compared.")
    main, n, rep = loc.compare(loc.group(dates, links))
    if not rep:
        return dict(sup, status="n/a", observation="Only one language found (%s), so localization does not apply." % main)
    behind = sorted((b + (lg,) for lg, r in rep.items() for b in r["behind"]), reverse=True)
    langs = ", ".join("%s (%d pages)" % (lg, r["pages"]) for lg, r in sorted(rep.items(), key=lambda x: -x[1]["pages"])[:5])
    if not behind:
        return dict(sup, status="absent", observation="Main language %s (%d pages); other versions: %s. Translations look in step with the main language (30-day test)." % (main, n, langs))
    gap, mu, md, tu, td, lg = behind[0]
    return dict(sup, status="verified", links=[["%s, %s" % (main, md), mu], ["%s, %s" % (lg, td), tu]],
                observation="Main language %s (%d pages); other versions: %s. Example, %d days apart: %s (%s) against %s (%s). %d translated pages trail the main language." % (main, n, langs, gap, mu, md, tu, td, len(behind)))


# ---------- step 4: contact ----------
def target_roles(main, reports_to, charity):
    if reports_to:
        return [reports_to]
    if charity:
        return ["Director of Fundraising", "Director of Engagement"]
    return {"rebrand": ["Director of Communications", "Head of Brand"], "merger": ["Director of Communications", "Head of Brand"]}.get(main, ["Head of Digital", "Head of Web", "Head of Marketing"])


def find_contact(name, roles, run):
    if not run.fc:
        return []
    q = 'site:linkedin.com/in "%s" %s' % (name, " OR ".join('"%s"' % r for r in roles[:3]))
    cands = []
    for x in run.search(q) or []:
        if "linkedin.com/in/" not in x.get("url", ""):
            continue
        parts = re.sub(r"\s*\|\s*LinkedIn.*$", "", x.get("title", "")).split(" - ")
        who = parts[0].strip()
        if not re.match(r"^[^\W\d_][\w.'’-]*(?: [^\W\d_][\w.'’-]*){1,3}$", who):
            continue
        title = re.sub(r"(?i)\s+(?:at|@)\s+.*$", "", parts[1].strip()) if len(parts) > 1 else ""
        low = (x.get("title", "") + " " + x.get("description", "")).lower()
        if name.lower().split()[0] not in low:
            continue
        desc = x.get("description", "").lower()
        hit = next((r for r in roles if r.lower() in desc and r.lower() not in title.lower()), "")
        if hit:
            title = "%s (per search snippet; headline: %s)" % (hit, title) if title else hit
        sc = 0
        for r in roles:
            if r.lower() in (title + " " + desc).lower():
                sc += 3
            sc += sum(1 for w in re.findall(r"[a-z]{4,}", r.lower()) if w in title.lower())
        sc += 2 if name.lower() in (title + " " + desc).lower() else 0
        sc += 1 if re.search(r"(?i)head|director|vp|chief|manager", title) else 0
        cands.append({"name": who, "title": title, "url": x["url"], "score": sc})
    return sorted(cands, key=lambda c: -c["score"])


def contact_block(main, ev, name, given, roles, cands, run):
    q = "https://www.linkedin.com/search/results/people/?keywords=" + urllib.parse.quote("%s %s" % (name, roles[0]))
    if given:
        nm, _, title = given.partition(",")
        run.flag("check", "Contact was provided by the rep: confirm the person and current role on LinkedIn.")
        c = {"name": nm.strip(), "title": title.strip(), "why": "Provided by the rep.", "source": ["Provided by rep", ""], "provided": True, "alternates": [], "search_url": q}
    elif cands and cands[0]["score"] >= 2:
        top = cands[0]
        why = ("The %s role reports to this position (job ad)." % ev["title"]) if ev and ev.get("reports_to") else \
              "Target role for a %s signal: %s. The title matches; website ownership is an inference." % (TYPES[main]["label"].lower() if main else "website", " or ".join(roles))
        run.flag("check", "Found via search: confirm the person and current role on LinkedIn.")
        c = {"name": top["name"], "title": top["title"], "why": why, "source": ["LinkedIn profile (search result)", top["url"]], "provided": False,
             "alternates": [{"name": a["name"], "title": a["title"], "url": a["url"]} for a in cands[1:3]], "search_url": q}
    else:
        run.flag("check", "No contact found. Target role: %s. Search LinkedIn people for it: %s" % (" or ".join(roles), q))
        c = {"name": "", "title": " or ".join(roles), "why": "No named person found. Target role follows from the signal type.", "source": ["LinkedIn people search", q], "provided": False, "alternates": [], "search_url": q}
    run.flag("check", NOEMAIL)
    return c


# ---------- steps 5 and 6: angle and drafts ----------
def pick_proof(page, name, langs, main_type=""):
    # match on title and meta description only: full-page text mentions customers' industries too
    bits = re.findall(r"(?is)<title[^>]*>(.*?)</title>", page) + re.findall(r"(?is)<meta[^>]+(?:name|property)=[\"'](?:og:)?description[\"'][^>]*content=[\"']([^\"']*)", page)
    low = " ".join(bits + [name]).lower()
    tags = {t for t, rx in [("nonprofit", r"donat|charit|non-?profit|fundrais"), ("legal", r"legal (?:ai|tech|software)|law firm|attorney|lawyer|compliance software"), ("saas", r"\bsaas\b|software as a service")] if re.search(rx, low)}
    if langs:
        tags.add("multilingual")
    tags |= {"rebrand": {"launch", "rebrand"}, "merger": {"launch", "merger"}, "event": {"campaigns"}}.get(main_type, set())
    try:
        proofs = json.loads(rd(os.path.join(HERE, "proof.json")))
    except Exception:  # noqa: BLE001
        return GENERIC_PROOF
    best = max(proofs, key=lambda p: len(tags & set(p["tags"])), default=None)
    return best if best and tags & set(best["tags"]) else GENERIC_PROOF


NUMWORD = {2: "Two", 3: "Three", 4: "Four", 5: "Five", 6: "Six", 7: "Seven", 8: "Eight", 9: "Nine", 10: "Ten"}
NUMS = {w.lower(): n for n, w in NUMWORD.items()}
CHANNEL_WHY = "LinkedIn first: no verified work email yet. Switch to email first once you have a verified address and the topic is formal."


def language_count(notes):
    """'Languages: five languages' or 'Languages: English, French' -> 5 / 2 (or 0)."""
    m = re.search(r"(?i)Languages: (\d+|two|three|four|five|six|seven|eight|nine|ten)\+? languages", notes or "")
    if m:
        return int(m.group(1)) if m.group(1).isdigit() else NUMS[m.group(1).lower()]
    m = re.search(r"Languages: ([^;]+)", notes or "")
    return len(m.group(1).split(", ")) if m else 0


def new_name(headline):
    m = re.search(r"(?:renam\w*(?:\s+itself)?(?:\s+(?:to|as))?|will be called|to be called|(?:to|will) be named|rebrand\w*\s+(?:itself\s+)?as|new name[:,]?)\s+[“\"']?([A-Z][\w-]*)", headline or "")
    return m.group(1) if m else ""


def nm(sig):
    return sig.get("new_name") or new_name(sig.get("headline", ""))


def subject_for(sig):
    """1-4 words and specific: '<n> languages, one CMS' for a migration, '<Name> at launch' for a rebrand with a new name, else the type's short subject."""
    n = language_count(sig.get("notes"))
    if sig["type"] == "migration" and 2 <= n <= 10:
        return "%s languages, one CMS" % NUMWORD[n]
    if sig["type"] == "rebrand" and nm(sig):
        return "%s at launch" % nm(sig)
    return tinfo(sig)["subject"]


def news_headline(sig):
    h = re.split(r"\s+[|–—-]\s+(?=[^|–—-]*$)", (sig.get("headline") or "").strip())[0].rstrip(". ")
    return "" if wc(h) > 22 else h


def news_fact(sig, co):
    h = news_headline(sig)
    if not h:
        return "%s is %s" % (co, tinfo(sig)["doing"])
    return h if h.lower().startswith(co.lower()) or h[:2].isupper() or not h[1:2].islower() else h[0].lower() + h[1:]


def flag(b, text):
    fl = b.setdefault("flags", [])
    if text not in [f["text"] for f in fl]:
        fl.append({"kind": "check", "text": text})


def ask_for(sig):
    n = nm(sig) if sig["type"] == "rebrand" else ""
    if sig["type"] == "migration":
        return "If the CMS choice is still open, worth a 20-minute chat?"
    if n:
        return "Worth a 20-minute chat about what %s needs on day one?" % n
    return "Worth a 20-minute chat about the launch site?" if sig["type"] in ("rebrand", "merger") else "Worth a 20-minute chat?"


def build_drafts(b, t):
    sig = b["signals"][b["score"]["main"]]
    ty = tinfo(sig)
    co, first, d = b["company"], (b["contact"]["name"].split()[0] if b["contact"]["name"] else "[first name]"), pdate(sig["date"])
    jobad, title, sender, team = "title" in sig, sig.get("title", ""), b["sender"], b.get("team") or "[team]"
    crit = next((c for c in best_crit(sig.get("criteria", [])) if wc(c) <= 25 and BAR.search(c) and not DUTY.match(c)), "").rstrip(".")
    crit = re.sub(r"(?i)^success (?:means|is|looks like)\s*:?\s*", "", crit).replace("'", "’")
    proof = b["angle"]["proof"]
    hl = news_headline(sig)
    if jobad:
        p1 = "%s is %s, and the %s ad sets a clear bar: “%s.”" % (co, ty["doing"], title, crit) if crit else "%s is %s, per the %s ad from %s." % (co, ty["doing"], title, nice(d))
    else:
        p1 = ("%s is %s, per the news on %s: “%s.”" % (co, ty["doing"], nice(d), hl.rstrip("."))) if hl else "%s is %s, per the news on %s." % (co, ty["doing"], nice(d))
    usually = "when page changes still go through developers, the languages drift out of sync and the new CMS ends up as slow as the old one" if sig["type"] == "migration" and language_count(sig.get("notes")) >= 2 else ty["usually"]
    p2 = "What we usually see at Framer is that %s." % usually
    who = "I’m %s, part of the %s team at Framer." % (sender, team)
    if proof["name"]:
        p3 = "%s We’ve worked with %s on %s: %s." % (who, proof["name"], proof["on"], proof["result"])
    else:
        p3 = "%s Teams use Framer to launch new pages and campaign sites themselves, without a new build each time." % who
        flag(b, "No matching customer story. Pick one from framer.com/stories before sending.")
    if "[Your name]" in sender or "[team]" in team:
        flag(b, "Fill in your name and team before sending.")
    ask = ask_for(sig)
    seq0, call_d = bday(t, 0), bday(t, 8)
    m1 = bday(call_d, 1)
    m2 = bday(m1, 1)
    ctx = ("the %s role at %s" % (title, co)) if jobad else "the news about %s" % co
    note = ("%s’s result" % proof["name"]) if proof["name"] else ("the %s ad" % title if jobad else "the news")
    oq, oa = OBJECTIONS[ty["obj"]]
    b["email"] = {"subject": subject_for(sig), "greeting": "Hi %s," % first, "body": "\n\n".join((p1, p2, p3, ask)), "signoff": "Have a great day,\n" + sender}
    problem = ("saw the %s role at %s" % (title, co)) if jobad else ("saw the %s news: “%s”" % (nice(d), hl.rstrip(".")) if hl else "saw the news on %s that %s" % (nice(d), news_fact(sig, co)))
    short_problem = ("saw the %s role at %s" % (title, co)) if jobad else "saw the news"
    tail = " while the CMS is still open" if sig["type"] == "migration" else ""
    chat = "Worth a 20-minute chat%s?" % tail
    pr = ["%s runs its site on Framer: %s." % (proof["name"], proof["short"])] if proof["name"] else []
    b["linkedin"] = next(x for x in (" ".join(["Hi %s, %s." % (first, problem)] + pr + [chat]), "Hi %s, %s. %s" % (first, problem, chat), "Hi %s, %s. %s" % (first, short_problem, chat), "Hi %s, %s" % (first, chat)) if len(x) < 300)
    b["call"] = {"opener": "Hi %s, it’s %s from Framer. I’m calling about %s. I sent a note about %s. Is now a bad time for a quick question?" % (first, sender, ctx, note),
                 "questions": [ty["q"], "The ad mentions “%s.” How do you measure that today?" % crit if crit else "How will you know the new site is working? The sources don’t say what success looks like."],
                 "objection": {"q": oq, "a": oa},
                 "ask": "Would 20 minutes on %s, or %s, work? I’ll bring %s and show how it could work for %s. If those dates are tight, the week after." % (
                     long(m1), long(m2), "%s’s setup" % proof["name"] if proof["name"] else "an example", co)}
    b["channel_why"] = CHANNEL_WHY
    b["sequence"] = ("Pre-warm: like or comment on their post about the signal if there is one; otherwise view their profile and follow %s (Day 1, %s) → "
                     "LinkedIn: connection note with the problem, a customer result and a 20-minute ask (Day 2, %s) → Email: the full problem, what usually happens, the customer result and the ask, once you have a verified address (Day 6, %s) → "
                     "Call: check the decision and ask for 20 minutes (Day 9, %s)") % (co, short(seq0), short(bday(t, 1)), short(bday(t, 5)), short(call_d))


# ---------- the pipeline ----------
def build(domain, company="", contact="", peers=(), sender="", no_search=False, logo=True, team=""):
    t, run = today(), Run(no_search)
    name, plat, page, final = company_info(domain, run, company)
    tasks = {"jobs": (job_signals, 60, (domain, name, page, run)), "news": (news_signals, 90, (name, run)), "cx": (support_complexity, 120, (domain, list(peers))),
             "infra": (support_infra, 100, (domain,)), "loc": (support_loc, 90, (domain,))}
    out = {}
    ths = []
    for k, (fn, secs, args) in tasks.items():
        th = threading.Thread(target=lambda k=k, fn=fn, secs=secs, args=args: out.__setitem__(k, capped(fn, secs, *args)), daemon=True)
        th.start()
        ths.append(th)
    for th in ths:
        th.join(130)
    res = lambda k: out.get(k, (None, "timed out"))[0]
    for k, label in (("jobs", "Job board check"), ("news", "News check")):
        if out.get(k, (None, "timed out"))[1]:
            run.flag("check", "%s did not finish (%s). Its signals are missing." % (label, out[k][1]))
    ev = list(res("jobs") or [])
    nev, leads = res("news") or ([], [])
    signals = merge_events(ev + nev)
    support = []
    for k in ("cx", "infra", "loc"):
        r, err = out.get(k, (None, "timed out"))
        nm = {"cx": "Website complexity", "infra": "Disconnected infrastructure", "loc": "Localization"}[k]
        support.append(r or {"name": nm, "status": "unverified", "observation": "Could not check (%s)." % err, "hypothesis": "", "links": []})
    sc = score(signals, t)
    if sc["main"] is not None:  # show the main signal first
        signals.insert(0, signals.pop(sc["main"]))
        sc["main"] = 0
    main = signals[sc["main"]] if sc["main"] is not None else None
    low = page.lower()
    charity = bool(re.search(r"donat|charit|fundrais", low))
    roles = target_roles(main["type"] if main else "", main.get("reports_to", "") if main else "", charity)
    cands = find_contact(name, roles, run) if not contact else []
    c = contact_block(main["type"] if main else "", main, name, contact, roles, cands, run)
    # a named leader in a news headline is the better contact when no one was given
    langs = (main or {}).get("notes", "").count("Languages")
    proof = pick_proof(page, name, langs, main["type"] if main else "")
    b = {"company": name, "domain": domain, "run_date": t.isoformat(), "sender": sender or os.environ.get("BRIEF_SENDER") or "[Your name]",
         "team": team or os.environ.get("BRIEF_TEAM") or "[team]", "platform": plat, "signals": signals, "supporting": support, "leads": leads, "contact": c}
    b["score"] = sc
    b["flags"] = run.flags
    run.flag("check", "LinkedIn engagement with competitors or adjacent tools (Webflow, WordPress agencies, headless CMS) was not checked. Look at the contact's recent public activity by hand.")
    ty = tinfo(main) if main else None
    crit = best_crit((main or {}).get("criteria") or [])
    b["angle"] = {"doing": main["evidence"] if main else "No dated signal found.",
                  "criteria": ("“%s” (%s)" % (crit[0].rstrip("."), main["source"])) if crit else "Not found. Assumption: the team wants pages live faster and more visitors converting. Ask how they measure it.",
                  "fit": ty["fit"] if ty else "", "proof": proof, "risk": ty["risk"] if ty else "", "question": ty["q"] if ty else ""}
    if not crit and main:
        run.flag("check", "Success criteria were not found in the sources. Assumption: faster publishing and more conversions. Ask how the team measures the site.")
    if main:
        b["why"] = "%s: %s (%s) in the %s, %s%s" % (name, (lambda l: l if l[:3].isupper() else l[0].lower() + l[1:])(TYPES[main["type"]]["label"]), main["strength"], main["source"], nice(pdate(main["date"])), ". Contact: %s, %s." % (c["name"], c["title"]) if c["name"] else ". Target role: %s." % c["title"])
        if main.get("approx"):
            run.flag("check", "The main signal date is approximate (the news listing gave a relative date). Open the source and confirm the date.")
        build_drafts(b, t)
    else:
        b["why"] = "%s: no strong or medium signal with a source and date in the last 6 months. No drafts without a sourced signal." % name
        b["email"] = b["linkedin"] = b["call"] = None
        b["sequence"] = ""
        run.flag("check", "No signal found, so no drafts. Unknown is a valid answer: check the newsroom and careers page by hand.")
    b["method"] = {"searches": run.searches, "notes": ["Job boards: Lever, Greenhouse, Ashby, Workable, Recruitee APIs (no key).",
                   "News: %s." % ("Firecrawl news search (4 queries, last year, kept items from the last 6 months)" if run.fc or run.searches else "Google News RSS (keyless)"),
                   "Supporting checks: sitemap page count, website stack scan, localization sitemap comparison. Sitemap dates can reflect republishing."]}
    if logo:
        try:
            b["_logo"] = "data:image/png;base64," + base64.b64encode(fetch("https://www.google.com/s2/favicons?domain=%s&sz=64" % domain, 8, 200_000, True)[1]).decode()
        except Exception:  # noqa: BLE001
            pass
    return b


def finalize(b):
    """Same for demo and live: recompute score, style checks and the source list."""
    t = pdate(b["run_date"]) or today()
    b["score"] = score(b["signals"], t)
    b["style"] = style_checks(b)
    urls = []
    for s in b["signals"]:
        urls += [(s["source"], s["url"])] + [tuple(a) for a in s.get("also", [])]
    for s in b["supporting"]:
        urls += [tuple(a) for a in s.get("links", [])]
    urls += [(l["text"][:60], l["url"]) for l in b.get("leads", [])] + [tuple(b["contact"]["source"])] + [(a["name"], a["url"]) for a in b["contact"].get("alternates", [])]
    if b["angle"]["proof"].get("url"):
        urls.append((b["angle"]["proof"]["name"] or "Framer", b["angle"]["proof"]["url"]))
    b["sources"] = []
    for label, u in urls:
        if safe_url(u) and u not in [x[1] for x in b["sources"]]:
            b["sources"].append([label, u])
    return b


# ---------- rendering ----------
def put(path, text, mode="w"):
    with open(path, mode, **({} if "b" in mode else {"encoding": "utf-8"})) as f:
        f.write(text)


def rd(path, mode="r"):
    with open(path, mode, **({} if "b" in mode else {"encoding": "utf-8"})) as f:
        return f.read()


def e(s):
    return html.escape(str(s))


def link(label, url, md=False):
    u = safe_url(url)
    return ("[%s](%s)" % (label, u) if md else '<a href="%s" target="_blank" rel="noopener">%s</a>' % (e(u), e(label))) if u else (label if md else e(label))


def email_text(b):
    em = b["email"]
    return "%s\n\n%s\n\n%s" % (em["greeting"], em["body"], em["signoff"])


def render_md(b):
    L = ["# %s (%s)" % (b["company"], b["domain"]), "", "**%s** · Run date %s" % (DRAFT, b["run_date"]), "", b["why"], ""]
    stops = [f for f in b["flags"] if f["kind"] == "stop"]
    for f in stops:
        L.append("> **Stop and check:** " + f["text"])
    L += [""] if stops else []
    L += ["## 1. Signal", "", "Score: **%d** — %s" % (b["score"]["value"], b["score"]["explanation"]), ""]
    L += ["| Type | Strength | Date | Evidence | Source |", "|---|---|---|---|---|"]
    for s in b["signals"]:
        L.append("| %s | %s | %s | %s | %s |" % (lab(s), s["strength"], s["date"], s["evidence"].replace("|", "/") + (" " + s["notes"] if s.get("notes") else ""), link(s["source"], s["url"], True)))
    if not b["signals"]:
        L.append("| None found | | | | |")
    for l in b.get("leads", []):
        L.append("\nLead to check: " + link(l["text"], l["url"], True))
    L += ["", "### Supporting signals", ""]
    for s in b["supporting"]:
        L += ["- **%s** (%s): %s%s %s" % (s["name"], s["status"], s["observation"], " Hypothesis: " + s["hypothesis"] if s.get("hypothesis") else "", " ".join(link(a, u, True) for a, u in s.get("links", [])))]
    c = b["contact"]
    L += ["", "## Who to contact", "", "**%s**, %s%s" % (c["name"] or "No name found", c["title"], " (provided by rep)" if c.get("provided") else ""), "", c["why"], "", "Source: " + link(c["source"][0], c["source"][1], True)]
    if c.get("alternates"):
        L.append("\nAlternates: " + "; ".join("%s, %s %s" % (a["name"], a["title"], link("profile", a["url"], True)) for a in c["alternates"]))
    if not c["name"]:
        L.append("\nLinkedIn people search: " + c["search_url"])
    a = b["angle"]
    L += ["", "## 2. Angle", "", "- **What they are doing:** " + a["doing"], "- **Their success criteria:** " + a["criteria"], "- **Where Framer fits:** " + a["fit"],
          "- **Proof point:** %s %s" % (a["proof"]["claim"], link("Source", a["proof"]["url"], True)), "- **Strongest counterargument:** " + a["risk"], "- **Question to ask:** " + a["question"]]
    if b.get("email"):
        ca = b["call"]
        L += ["", "## 3. Channel", ""] + (["**Why this channel first:** " + b["channel_why"], ""] if b.get("channel_why") else []) + ["**Sequence:** " + b["sequence"],
              "", "## 4. Message", "", "### Email (%s)" % DRAFT, "", "**Subject:** " + b["email"]["subject"], "", email_text(b),
              "", "### LinkedIn note (%s)" % DRAFT, "", b["linkedin"], "", "## 5. Call prep and objection", "", "**Opener:** " + ca["opener"], "", "**Discovery questions**", ""]
        L += ["%d. %s" % (i + 1, q) for i, q in enumerate(ca["questions"])]
        L += ["", "**Possible objection:** %s  \n**Response:** %s" % (ca["objection"]["q"], ca["objection"]["a"]), "", "**Meeting ask:** " + ca["ask"]]
    L += ["", "## Style check", ""]
    for d in b["style"]:
        L.append("- **%s:** %s" % (d["draft"], "; ".join("%s: %s (%s)" % (c_["rule"], "pass" if c_["ok"] else "FAIL", c_["detail"]) for c_ in d["checks"])))
    L += ["", "## Assumptions to check", ""] + ["- %s" % f["text"] for f in b["flags"]]
    L += ["", "## Sources", ""] + ["- " + link(l, u, True) for l, u in b["sources"]]
    L += ["", "## Method", "", "Searches used: %d of %d." % (b["method"]["searches"], MAX_SEARCHES)] + ["- " + n for n in b["method"]["notes"]]
    L += ["", "*%s. Review every source before sending anything yourself.*" % DRAFT, ""]
    return "\n".join(L)


CSS = """:root{--bg:#fff;--fg:#14161a;--mut:#6b7280;--line:#e5e7eb;--acc:#2563eb;--soft:#f7f9fc;--ok:#15803d;--warn:#b45309;--bad:#b91c1c;--badbg:#fef2f2}
@media(prefers-color-scheme:dark){:root{--bg:#111317;--fg:#e8eaed;--mut:#9aa1ab;--line:#2a2e35;--acc:#6ea0ff;--soft:#171a20;--ok:#4ade80;--warn:#f0b35a;--bad:#f87171;--badbg:#2a1517}}
*{box-sizing:border-box}body{margin:0;padding:16px 16px 80px;overflow-wrap:anywhere;background:var(--bg);color:var(--fg);font:15px/1.55 system-ui,sans-serif}
main{max-width:760px;margin:auto}h1{margin:0;font-size:24px;line-height:1.2}h2{margin:28px 0 8px;font-size:13px;letter-spacing:.04em;text-transform:uppercase;color:var(--mut)}
h3{margin:18px 0 6px;font-size:15px}a{color:var(--acc)}p{margin:0 0 8px}ul,ol{margin:0;padding-left:20px}li{margin:3px 0}small,.mut{color:var(--mut)}
.head{display:flex;align-items:center;gap:12px;margin-bottom:6px}.logo{width:44px;height:44px;border-radius:10px;border:1px solid var(--line);background:#fff;flex:none}
.card{border:1px solid var(--line);border-radius:12px;padding:12px 14px;margin:8px 0;background:var(--soft)}.card p:last-child{margin:0}
.chip{display:inline-block;font-size:11px;font-weight:600;border-radius:99px;padding:1px 9px;border:1px solid currentColor;margin-right:6px;vertical-align:1px}
.strong,.verified,.pass{color:var(--ok)}.medium,.unverified{color:var(--warn)}.weak,.absent,.na,.timing{color:var(--mut)}.fail{color:var(--bad)}
.draft{display:inline-block;font-size:12px;font-weight:600;border:1px solid var(--line);border-radius:99px;padding:1px 10px;margin-left:8px;vertical-align:4px;color:var(--mut)}
.stop{border:2px solid var(--bad);background:var(--badbg);border-radius:12px;padding:10px 14px;margin:12px 0}.stop b{color:var(--bad)}
.why{font-size:17px;margin:10px 0}.draftbox{border:1px solid var(--line);border-radius:12px;padding:12px 14px;white-space:pre-wrap;background:var(--bg)}
.score{font-size:15px}.score b{font-size:20px}"""


def render_html(b, logo=""):
    h = ['<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
         "<title>%s outreach brief</title><style>%s</style><body><main>" % (e(b["company"]), CSS)]
    h.append('<div class="head">%s<div><h1>%s</h1><small>%s · Run date %s</small></div></div>' % ('<img class="logo" alt="" src="%s">' % e(logo) if logo else "", e(b["company"]), e(b["domain"]), e(b["run_date"])))
    h.append('<span class="draft">%s</span><p class="why">%s</p>' % (DRAFT, e(b["why"])))
    stops = [f for f in b["flags"] if f["kind"] == "stop"]
    if stops:
        h.append('<div class="stop"><b>Stop and check</b><ul>%s</ul></div>' % "".join("<li>%s</li>" % e(f["text"]) for f in stops))
    h.append('<h2>1. Signal</h2><p class="score">Score <b>%d</b> · %s</p>' % (b["score"]["value"], e(b["score"]["explanation"])))
    for s in b["signals"]:
        h.append('<div class="card"><p><span class="chip %s">%s</span><b>%s</b> · %s</p><p>%s</p>%s<p>%s%s</p></div>' % (
            s["strength"], s["strength"], e(lab(s)), e(s["date"]), e(s["evidence"]),
            '<p><small>%s</small></p>' % e(s["notes"]) if s.get("notes") else "", link(s["source"], s["url"]),
            "".join(" · " + link(a, u) for a, u in s.get("also", []))))
    if not b["signals"]:
        h.append('<div class="card"><p>No dated signal found. Unknown is a valid answer.</p></div>')
    if b.get("leads"):
        h.append("<h2>Leads to check (date unknown, not scored)</h2><ul>%s</ul>" % "".join("<li>%s</li>" % link(l["text"], l["url"]) for l in b["leads"]))
    h.append("<h3>Supporting signals</h3>")
    for s in b["supporting"]:
        h.append('<div class="card"><p><span class="chip %s">%s</span><b>%s</b></p><p>%s</p>%s<p>%s</p></div>' % (
            s["status"].replace("/", ""), e(s["status"]), e(s["name"]), e(s["observation"]),
            '<p><small>Hypothesis: %s</small></p>' % e(s["hypothesis"]) if s.get("hypothesis") else "", " · ".join(link(a, u) for a, u in s.get("links", []))))
    c = b["contact"]
    h.append('<h2>Who to contact</h2><div class="card"><p><b>%s</b>, %s%s</p><p>%s</p><p>Source: %s</p>' % (
        e(c["name"] or "No name found"), e(c["title"]), " <small>(provided by rep)</small>" if c.get("provided") else "", e(c["why"]), link(c["source"][0], c["source"][1])))
    if c.get("alternates"):
        h.append("<p><small>Alternates: %s</small></p>" % "; ".join("%s, %s (%s)" % (e(a["name"]), e(a["title"]), link("profile", a["url"])) for a in c["alternates"]))
    if not c["name"]:
        h.append("<p>%s</p>" % link("LinkedIn people search", c["search_url"]))
    h.append("</div>")
    a = b["angle"]
    h.append("<h2>2. Angle</h2><ul><li><b>What they are doing:</b> %s</li><li><b>Their success criteria:</b> %s</li><li><b>Where Framer fits:</b> %s</li><li><b>Proof point:</b> %s %s</li>"
             "<li><b>Strongest counterargument:</b> %s</li><li><b>Question to ask:</b> %s</li></ul>" % (e(a["doing"]), e(a["criteria"]), e(a["fit"]), e(a["proof"]["claim"]), link("Source", a["proof"]["url"]), e(a["risk"]), e(a["question"])))
    if b.get("email"):
        ca = b["call"]
        h.append("<h2>3. Channel</h2>%s<p><b>Sequence</b></p><ol>%s</ol>" % ("<p><b>Why this channel first:</b> %s</p>" % e(b["channel_why"]) if b.get("channel_why") else "", "".join("<li>%s</li>" % e(x) for x in b["sequence"].split(" → "))))
        h.append('<h2>4. Message</h2><h3>Email <span class="draft">%s</span></h3><p><b>Subject:</b> %s</p><div class="draftbox">%s</div>' % (DRAFT, e(b["email"]["subject"]), e(email_text(b))))
        h.append('<h3>LinkedIn note <span class="draft">%s</span></h3><div class="draftbox">%s</div>' % (DRAFT, e(b["linkedin"])))
        h.append("<h2>5. Call prep and objection</h2><p><b>Opener:</b> %s</p><p><b>Discovery questions</b></p><ol>%s</ol><p><b>Possible objection:</b> %s<br><b>Response:</b> %s</p><p><b>Meeting ask:</b> %s</p>" % (
            e(ca["opener"]), "".join("<li>%s</li>" % e(q) for q in ca["questions"]), e(ca["objection"]["q"]), e(ca["objection"]["a"]), e(ca["ask"])))
    h.append("<h2>Style check</h2>")
    for d in b["style"]:
        h.append("<p><b>%s</b></p><ul>%s</ul>" % (e(d["draft"]), "".join('<li><span class="chip %s">%s</span>%s <small>%s</small></li>' % ("pass" if k["ok"] else "fail", "pass" if k["ok"] else "fail", e(k["rule"]), e(k["detail"])) for k in d["checks"])))
    h.append('<h2>Assumptions to check</h2><ul>%s</ul>' % "".join("<li>%s</li>" % e(f["text"]) for f in b["flags"]))
    h.append("<h2>Sources</h2><ul>%s</ul>" % "".join("<li>%s</li>" % link(l, u) for l, u in b["sources"]))
    h.append("<h2>Method</h2><p>Searches used: %d of %d.</p><ul>%s</ul>" % (b["method"]["searches"], MAX_SEARCHES, "".join("<li>%s</li>" % e(n) for n in b["method"]["notes"])))
    h.append("<p><small>%s. Review every source yourself before using anything.</small></p></main></body></html>" % DRAFT)
    return "".join(h)


def render_index(items):
    h = ['<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Outreach briefs</title><style>%s</style><body><main>' % CSS,
         '<h1>Outreach briefs</h1><span class="draft">%s</span>' % DRAFT]
    for b, logo in items:
        h.append('<div class="card"><div class="head">%s<b><a href="%s/brief.html">%s</a></b></div><p>%s</p><p><small>Score %d · %s</small></p></div>' % (
            '<img class="logo" alt="" src="%s">' % e(logo) if logo else "", e(b["domain"]), e(b["company"]), e(b["why"]), b["score"]["value"], e(b["contact"]["name"] or "no contact found")))
    return "".join(h) + "</main></body></html>"


# ---------- output and CLI ----------
def write(b, out):
    d = os.path.join(out, b["domain"])
    os.makedirs(d, exist_ok=True)
    logo = b.pop("_logo", "")
    md = render_md(b)
    for name, text in (("brief.md", md), ("brief.html", render_html(b, logo)), ("brief.json", json.dumps(b, indent=1, ensure_ascii=False))):
        put(os.path.join(d, name), text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(md + "\n")
    return d, logo


def summary(b, d):
    m = b["score"]["main"]
    top = b["signals"][m] if m is not None else None
    c = b["contact"]
    stops = sum(1 for f in b["flags"] if f["kind"] == "stop")
    print("%s (%s) — %s" % (b["company"], b["domain"], DRAFT))
    print("Top signal: %s" % ("%s, %s (%s), score %d" % (lab(top), top["strength"], top["date"], b["score"]["value"]) if top else "none found, score 0"))
    print("Contact: %s" % (("%s, %s" % (c["name"], c["title"])) if c["name"] else "no name found; target role %s" % c["title"]))
    print("Supporting: %s" % ", ".join("%s %s" % (s["name"].lower(), s["status"]) for s in b["supporting"]))
    print("Flags: %d (%d stop)" % (len(b["flags"]), stops))
    print("Style checks: %s" % ("all pass" if all(k["ok"] for dd in b["style"] for k in dd["checks"]) else "some FAIL"))
    print("Files: %s/brief.md, brief.html, brief.json" % d)
    print("Searches used: %d of %d" % (b["method"]["searches"], MAX_SEARCHES))


def demo(out):
    items = []
    for slug, dom in DEMO:
        b = json.loads(rd(os.path.join(HERE, "demo", slug + ".json")))
        b["score"] = score(b["signals"], pdate(b["run_date"]))
        build_drafts(b, pdate(b["run_date"]))  # drafts are generated from the stored signals, never stored
        b = finalize(b)
        path = os.path.join(HERE, "demo", b.pop("logo", ""))
        b["_logo"] = "data:image/png;base64," + base64.b64encode(rd(path, "rb")).decode() if os.path.isfile(path) else ""
        d, logo = write(b, out)
        items.append((b, logo))
        summary(b, d)
    put(os.path.join(out, "index.html"), render_index(items))
    print("Index: %s/index.html" % out)
    return items


def main(argv=None):
    ap = argparse.ArgumentParser(description="Domain in, draft outreach brief out. Nothing is ever sent.")
    ap.add_argument("target", help="company domain, or 'demo'")
    ap.add_argument("--company")
    ap.add_argument("--contact", help='"Full Name, Title"')
    ap.add_argument("--peers", default="", help="comma-separated peer domains")
    ap.add_argument("--sender", default="")
    ap.add_argument("--team", default="", help="your Framer team, used in the email (env BRIEF_TEAM)")
    ap.add_argument("--no-search", action="store_true")
    ap.add_argument("--live", action="store_true", help="with demo: re-run the live pipeline")
    ap.add_argument("--out", default="briefs")
    a = ap.parse_args(argv)
    os.makedirs(a.out, exist_ok=True)
    if a.target == "demo" and not a.live:
        demo(os.path.join(a.out, "demo"))
        return 0
    try:
        doms = [d for _, d in DEMO] if a.target == "demo" else [clean_domain(a.target)]
        peers = [clean_domain(p) for p in a.peers.split(",") if p.strip()]
    except ValueError as ex:
        print("Error: %s" % ex, file=sys.stderr)
        return 2
    if a.company and len(a.company) > 80 or a.contact and len(a.contact) > 200:
        print("Error: --company or --contact is too long", file=sys.stderr)
        return 2
    for dom in doms:
        t0 = time.time()
        b = finalize(build(dom, (a.company or "").strip(), (a.contact or "").strip(), peers, a.sender.strip(), a.no_search, team=a.team.strip()))
        d, _ = write(b, a.out)
        summary(b, d)
        print("Took %ds" % (time.time() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
