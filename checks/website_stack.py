#!/usr/bin/env python3
"""Check which platform each of a company's websites runs on: the "disconnected infrastructure" signal.

Usage:  python3 website_stack.py company.com [other-site.com ...] [--no-scan]
        python3 website_stack.py --selftest

It finds the company's subdomains in public certificate logs (crt.sh), opens each
site's homepage, and looks for the fingerprints platforms leave in the page code.
Add sister or brand sites on other domains by hand. Output is CSV, then a verdict.
"""
import csv, json, re, sys, time, urllib.parse, urllib.request

MAX_SITES = 40  # ponytail: cap per run; raise it for very large estates
# Hostnames that are rarely public websites.
SKIP = re.compile(r"(^|[.-])(mail|smtp|mx|vpn|api|sso|auth|login|id|cdn|static|assets|img|dev|test|qa|uat|staging|stage|sandbox|autodiscover|lyncdiscover|ftp|remote|webmail|portal|admin|intranet)\d*([.-]|$)")

# (name, counts as a website platform?, fingerprint). Tools such as job boards and
# help centres are listed so they are recognised, but they don't count.
PLATFORMS = [
    ("Adobe AEM", True, r"/etc\.clientlibs/|/content/dam/"),
    ("Sitecore", True, r"/sitecore/|/-/media/"),
    ("Drupal", True, r"data-drupal|drupal-settings-json|/sites/default/files/|x-generator: drupal"),
    ("WordPress", True, r"wp-content/|wp-includes/"),
    ("TYPO3", True, r"content=\"TYPO3|/typo3conf/|/typo3temp/"),
    ("Umbraco", True, r"/umbraco/"),
    ("Optimizely", True, r"episerver|optimizely\.com/cms"),
    ("Contentful", True, r"ctfassets\.net"),
    ("Sanity", True, r"cdn\.sanity\.io"),
    ("Storyblok", True, r"a\.storyblok\.com"),
    ("Contentstack", True, r"(images|assets)\.contentstack\.io"),
    ("HubSpot CMS", True, r"hs-sites\.com|hubspotusercontent|hs_cos_wrapper"),
    ("Webflow", True, r"data-wf-site|website-files\.com"),
    ("Framer", True, r"framerusercontent\.com|content=\"Framer"),
    ("Wix", True, r"wixstatic\.com|x-wix-request-id"),
    ("Squarespace", True, r"static1\.squarespace\.com"),
    ("Shopify", True, r"cdn\.shopify\.com/s/files|Shopify\.theme"),
    ("Funraisin", True, r"funraisin"),
    ("Next.js", True, r"/_next/static/"),
    ("Nuxt", True, r"/_nuxt/"),
    ("Gatsby", True, r"___gatsby"),
    ("Job board", False, r"greenhouse\.io|lever\.co|myworkdayjobs|phenompeople|smartrecruiters|ashbyhq|teamtailor|successfactors"),
    ("Help centre", False, r"zendesk|intercom-help|freshdesk|helpscout"),
    ("Docs", False, r"gitbook|readme\.io|mintlify"),
    ("Status page", False, r"statuspage\.io|status\.io"),
    ("Course platform", False, r"skilljar|thinkific|teachable"),
]


def fetch(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (website stack check)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        head = "\n".join(f"{k}: {v}" for k, v in r.headers.items())
        return r.geturl(), head + "\n" + r.read(3_000_000).decode("utf-8", "replace")


def subdomains(domain, get=lambda u: fetch(u, timeout=90)):
    """Hostnames under the domain that ever had a security certificate. crt.sh is slow: allow 90 s."""
    for attempt in range(3):  # crt.sh often answers "busy"; try again
        try:
            _, text = get(f"https://crt.sh/?q=%25.{urllib.parse.quote(domain)}&output=json")
            break
        except Exception:
            if attempt == 2:
                raise
            time.sleep(10)
    names = set()
    for row in json.loads(text[text.index("["):]):
        for n in row.get("name_value", "").lower().split("\n"):
            n = n.strip().lstrip("*.")
            if n.endswith(domain) and not SKIP.search(n[: -len(domain)]):
                names.add(n)
    return sorted(names)


def detect(page):
    """Names of the fingerprints found. Website platforms first, tools after."""
    return [name for name, _, sign in PLATFORMS if re.search(sign, page, re.I)]


def platform_of(found):
    """One label per site: the content system if there is one, else the framework, else the tool."""
    sites = [n for n in found if dict((p[0], p[1]) for p in PLATFORMS)[n]]
    if sites:
        return sites[0], True
    return (found[0], False) if found else ("unknown", False)


def verdict(rows):
    platforms = {r["platform"] for r in rows if r["counts"] == "yes"}
    if len(platforms) >= 2:
        return f"Disconnected: {len(platforms)} website platforms ({', '.join(sorted(platforms))})"
    if len(platforms) == 1:
        return f"Single platform: {platforms.pop()}"
    return "Not enough readable sites to judge"


def check(hosts, get=fetch, own=None):
    """own: the company's domains. A site that redirects elsewhere (a donation or booking vendor) doesn't count."""
    own = own or {hosts[0].removeprefix("www.")}
    rows, seen = [], set()
    for host in hosts[:MAX_SITES]:
        try:
            final, page = get(f"https://{host}")
        except Exception:
            continue  # not a live website
        final_host = urllib.parse.urlparse(final).hostname or host
        if final_host in seen:
            continue  # redirects to a site already checked
        seen.add(final_host)
        name, counts = platform_of(detect(page))
        if not any(final_host == d or final_host.endswith("." + d) for d in own):
            name, counts = f"other company's site ({name})", False
        rows.append({"site": final_host, "platform": name,
                     "counts": "yes" if counts else "no", "all_fingerprints": " + ".join(detect(page))})
    return rows


def selftest():
    assert detect('<script src="/_next/static/a.js"></script><img src="https://images.ctfassets.net/x">') == ["Contentful", "Next.js"]
    assert platform_of(["Contentful", "Next.js"]) == ("Contentful", True)
    assert platform_of(["Job board"]) == ("Job board", False)
    web = {"https://a.test": ("https://www.a.test/", "wp-content/x"),
           "https://shop.a.test": ("https://shop.a.test/", "/_next/static/"),
           "https://jobs.a.test": ("https://jobs.a.test/", "boards.greenhouse.io"),
           "https://old.a.test": ("https://www.a.test/", "wp-content/x"),
           "https://give.a.test": ("https://vendor.test/a", "/_nuxt/")}
    rows = check(["a.test", "shop.a.test", "jobs.a.test", "old.a.test", "gone.a.test", "give.a.test"], lambda u: web[u])
    assert rows.pop() == {"site": "vendor.test", "platform": "other company's site (Nuxt)", "counts": "no", "all_fingerprints": "Nuxt"}
    assert [r["site"] for r in rows] == ["www.a.test", "shop.a.test", "jobs.a.test"], rows
    assert verdict(rows) == "Disconnected: 2 website platforms (Next.js, WordPress)"
    assert verdict(rows[:1] + rows[2:]) == "Single platform: WordPress"
    crt = ('[{"name_value":"www.a.test\\n*.a.test"},{"name_value":"mail.a.test"},'
           '{"name_value":"shop.a.test"},{"name_value":"a.test.evil"}]')
    assert subdomains("a.test", lambda u: (u, crt)) == ["a.test", "shop.a.test", "www.a.test"]
    print("selftest passed")


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        sys.exit(__doc__)
    if args == ["--selftest"]:
        selftest()
        sys.exit()
    scan = "--no-scan" not in args
    sites = [a.lower().removeprefix("https://").strip("/") for a in args if a != "--no-scan"]
    hosts, note = list(sites), ""
    if scan:
        try:
            hosts += [h for h in subdomains(sites[0].removeprefix("www.")) if h not in hosts]
        except Exception as e:
            note = f" (subdomain scan failed: {type(e).__name__}. Only the sites given were checked; try again later)"
    rows = check(hosts, own={s.removeprefix("www.") for s in sites})
    w = csv.DictWriter(sys.stdout, ["site", "platform", "counts", "all_fingerprints"])
    w.writeheader()
    w.writerows(rows)
    print(f"\n{verdict(rows)}{note}")
