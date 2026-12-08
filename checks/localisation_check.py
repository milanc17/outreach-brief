#!/usr/bin/env python3
"""Find language versions of a website that have fallen behind: the "localisation inconsistency" signal.

Usage:  python3 localisation_check.py company.com [--days 30] [--main en]
        python3 localisation_check.py --selftest

It reads the site's sitemaps, matches each page with its translations, and
compares the "last changed" dates. A translation that is much older than the main
language version, or missing, is a candidate. Open the examples and compare them
by eye before calling it a signal: dates can change without the text changing.
"""
import collections, datetime, gzip, html, re, sys, urllib.request

MAX_SITEMAPS = 200  # ponytail: cap per site; raise it for very large sites
LOCALE = re.compile(r"^[a-z]{2}([-_][a-z]{2})?$", re.I)


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (localisation check)"})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = r.read(60_000_000)
    return (gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data).decode("utf-8", "replace")


def read_sitemaps(domain, get=fetch):
    """{page url: last-changed date} and the translation links the sitemap lists, if any."""
    domain = domain.removeprefix("www.")
    queue = []
    for host in (f"www.{domain}", domain):
        try:
            queue = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", get(f"https://{host}/robots.txt"))
        except Exception:
            continue
        if queue:
            break
    queue = queue or [f"https://www.{domain}/sitemap.xml"]
    dates, links, seen = {}, {}, set()
    while queue and len(seen) < MAX_SITEMAPS:
        url = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        try:
            xml = get(url)
        except Exception:
            continue
        if "<sitemapindex" in xml:
            queue += [html.unescape(x.strip()) for x in re.findall(r"<loc>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</loc>", xml, re.S)]
            continue
        for block in re.findall(r"<url>(.*?)</url>", xml, re.S):
            loc = re.search(r"<loc>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</loc>", block, re.S)
            if not loc:
                continue
            page = html.unescape(loc.group(1).strip())
            mod = re.search(r"<lastmod>\s*(\d{4}-\d{2}-\d{2})", block)
            dates[page] = mod.group(1) if mod else ""
            alts = re.findall(r'hreflang="([^"]+)"[^>]*href="([^"]+)"|href="([^"]+)"[^>]*hreflang="([^"]+)"', block)
            alts = {(a or d).lower(): html.unescape(b or c) for a, b, c, d in alts}
            if alts:
                links[page] = alts
    return dates, links


def split(url):
    """('de', '/pricing') for https://site.com/de/pricing. Handles /nl/nl/ and /en-gb/ too."""
    path = re.sub(r"^https?://[^/]+", "", url).rstrip("/") or "/"
    parts = path.strip("/").split("/")
    lang = []
    while parts and len(lang) < 2 and LOCALE.match(parts[0]):
        lang.append(parts.pop(0).lower())
    return "/".join(lang) or "default", "/" + "/".join(parts)


def group(dates, links):
    """One entry per page: {language: (url, date)}. Uses the sitemap's translation links when present."""
    pages = collections.defaultdict(dict)
    done = set()
    for url, alts in links.items():  # the sitemap says which pages are translations of each other
        if url in done:
            continue
        key = min(alts.values())
        for lang, alt in alts.items():
            if lang != "x-default" and alt in dates:
                pages[key][lang] = (alt, dates[alt])
                done.add(alt)
    for url, date in dates.items():  # otherwise: same address apart from the language part
        if url not in done:
            lang, path = split(url)
            pages[path][lang] = (url, date)
    return pages


def compare(pages, main=None, days=30, min_pages=5):
    langs = collections.Counter(lang for p in pages.values() for lang in p)
    main = main or langs.most_common(1)[0][0]
    report = {}
    for lang, total in langs.items():
        if lang == main or total < max(min_pages, langs[main] * 0.05):
            continue  # a handful of pages is a slug such as /ai/, not a language version
        missing, behind = [], []
        for p in pages.values():
            if main not in p:
                continue
            (m_url, m_date) = p[main]
            if lang not in p:
                missing.append(m_url)
            elif m_date and p[lang][1]:
                gap = (datetime.date.fromisoformat(m_date) - datetime.date.fromisoformat(p[lang][1])).days
                if gap > days:
                    behind.append((gap, m_url, m_date, p[lang][0], p[lang][1]))
        report[lang] = {"pages": total, "missing": missing, "behind": sorted(behind, reverse=True)}
    return main, langs[main], report


def selftest():
    assert split("https://a.test/nl/nl/products/x") == ("nl/nl", "/products/x")
    assert split("https://a.test/en-gb/") == ("en-gb", "/")
    assert split("https://a.test/pricing") == ("default", "/pricing")
    site = {
        "https://www.a.test/robots.txt": "Sitemap: https://www.a.test/s.xml",
        "https://www.a.test/s.xml": "<urlset>"
        "<url><loc>https://a.test/en/pharma</loc><lastmod>2026-12-02</lastmod></url>"
        "<url><loc>https://a.test/fr/pharma</loc><lastmod>2025-11-20</lastmod></url>"
        "<url><loc>https://a.test/en/about</loc><lastmod>2026-01-01</lastmod></url>"
        "<url><loc>https://a.test/fr/about</loc><lastmod>2026-01-05</lastmod></url>"
        "<url><loc>https://a.test/en/new</loc><lastmod>2026-11-01</lastmod></url>"
        "<url><loc>https://a.test/en/x</loc><lastmod>2026-11-01</lastmod>"
        '<xhtml:link rel="alternate" hreflang="de" href="https://a.test/de/y"/>'
        '<xhtml:link rel="alternate" hreflang="en" href="https://a.test/en/x"/></url>'
        "<url><loc>https://a.test/de/y</loc><lastmod>2026-01-01</lastmod></url>"
        "</urlset>"}
    dates, links = read_sitemaps("a.test", site.__getitem__)
    assert len(dates) == 7 and links["https://a.test/en/x"]["de"] == "https://a.test/de/y"
    main, n, rep = compare(group(dates, links), min_pages=1)
    assert main == "en" and n == 4, (main, n)
    assert [b[1] for b in rep["fr"]["behind"]] == ["https://a.test/en/pharma"]
    assert sorted(rep["fr"]["missing"]) == ["https://a.test/en/new", "https://a.test/en/x"]
    assert [b[3] for b in rep["de"]["behind"]] == ["https://a.test/de/y"]  # matched by translation link, not address
    print("selftest passed")


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        sys.exit(__doc__)
    if args == ["--selftest"]:
        selftest()
        sys.exit()
    opt = lambda k, d: args[args.index(k) + 1] if k in args else d
    days, main = int(opt("--days", 30)), opt("--main", None)
    dates, links = read_sitemaps(args[0])
    if not dates:
        sys.exit("No readable sitemap: can't check this site.")
    main, n, rep = compare(group(dates, links), main, days)
    if not rep:
        sys.exit(f"Only one language found ({main}): localisation doesn't apply.")
    print(f"Main language: {main} ({n} pages). Translation counts as behind when {days}+ days older.\n")
    print("language,pages,no_match_found,behind_main")
    for lang, r in sorted(rep.items(), key=lambda x: -x[1]["pages"]):
        print(f"{lang},{r['pages']},{len(r['missing'])},{len(r['behind'])}")
    print("(no_match_found is high when translated pages have translated addresses; it is a hint, not proof)")
    examples = sorted((b + (lang,) for lang, r in rep.items() for b in r["behind"]), reverse=True)[:10]
    if examples:
        print("\nCheck these by eye (main page, then the older translation):")
        for gap, m_url, m_date, t_url, t_date, lang in examples:
            print(f"- {gap} days: {m_url} ({m_date})\n  {t_url} ({t_date})")
        print("\nVerdict: candidate. It is a signal only if the text really differs.")
    else:
        print("\nVerdict: translations look in step.")
