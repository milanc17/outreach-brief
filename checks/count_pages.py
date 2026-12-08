#!/usr/bin/env python3
"""Count pages listed in a site's sitemaps: the "website complexity" signal.

Usage:  python3 scripts/count_pages.py company.com peer1.com peer2.com peer3.com
        python3 scripts/count_pages.py --selftest

Output is CSV. status: ok, partial (a sitemap failed or the cap was hit, so the
count is a floor) or unknown (no readable sitemap). It counts listed URLs only,
not subdomains the sitemaps leave out, so compare peers as indications.
"""
import csv, datetime, gzip, html, re, sys, urllib.request

MAX_SITEMAPS = 200  # ponytail: cap per domain; raise it if big sites show "partial"
MAX_BYTES = 60_000_000


def fetch(url):
    if not url.startswith(("http://", "https://")):
        raise ValueError("not a web address")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (sitemap counter)"})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = r.read(MAX_BYTES)
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    return data.decode("utf-8", "replace")


def count(domain, get=fetch):
    domain = domain.removeprefix("www.")
    queue = []
    for host in (f"www.{domain}", domain):  # the two can serve different robots.txt files
        try:
            queue = re.findall(r"(?im)^\s*sitemap:\s*(\S+)", get(f"https://{host}/robots.txt"))
        except Exception:
            continue
        if queue:
            break
    queue = queue or [f"https://{domain}/sitemap.xml"]
    seen, pages, read, failed = set(), set(), 0, 0
    while queue and len(seen) < MAX_SITEMAPS:
        url = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        try:
            xml = get(url)
        except Exception:
            failed += 1
            continue
        if "<urlset" not in xml and "<sitemapindex" not in xml:
            failed += 1  # e.g. an HTML error page served with status 200
            continue
        read += 1
        locs = [html.unescape(x.strip()) for x in
                re.findall(r"<loc>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</loc>", xml, re.S)]
        if "<sitemapindex" in xml:
            queue.extend(locs)
        else:
            pages.update(locs)
    status = "unknown" if not read or not pages else "partial" if failed or queue else "ok"
    return {"domain": domain, "pages": "" if status == "unknown" else len(pages),
            "status": status, "sitemaps_read": read, "sitemaps_failed": failed,
            "checked": datetime.date.today().isoformat()}


def selftest():
    site = {
        "https://a.test/robots.txt": "Sitemap: https://a.test/index.xml",
        "https://a.test/index.xml": "<sitemapindex><loc>https://a.test/1.xml</loc><loc>https://a.test/2.xml</loc></sitemapindex>",
        "https://a.test/1.xml": "<urlset><loc>https://a.test/x</loc><loc><![CDATA[https://a.test/y]]></loc></urlset>",
        "https://a.test/2.xml": "<urlset><loc>https://a.test/y</loc></urlset>",
    }
    r = count("a.test", site.__getitem__)
    assert (r["pages"], r["status"]) == (2, "ok"), r
    del site["https://a.test/2.xml"]
    assert count("a.test", site.__getitem__)["status"] == "partial"
    assert count("b.test", site.__getitem__)["status"] == "unknown"
    assert count("www.a.test", site.__getitem__)["domain"] == "a.test"
    site["https://www.a.test/robots.txt"] = site.pop("https://a.test/robots.txt")
    assert count("a.test", site.__getitem__)["pages"] == 2
    print("selftest passed")


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        sys.exit(__doc__)
    if args == ["--selftest"]:
        selftest()
    else:
        w = csv.DictWriter(sys.stdout, ["domain", "pages", "status", "sitemaps_read", "sitemaps_failed", "checked"])
        w.writeheader()
        for d in args:
            w.writerow(count(d))
            sys.stdout.flush()
