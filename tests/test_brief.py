import contextlib, datetime as dt, io, json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import brief

T = dt.date(2026, 12, 8)


def sig(type_, strength, date, **kw):
    return dict(type=type_, strength=strength, date=date, evidence="x", source="s", url="https://e.com", **kw)


class Domain(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(brief.clean_domain("https://www.Acme.com/"), "acme.com")
        self.assertEqual(brief.clean_domain("diabetes.org.uk"), "diabetes.org.uk")

    def test_invalid(self):
        for bad in ["", "acme", "acme.com/path", "a b.com", "acme.com; rm -rf /", "-a.com", "acme.c", "$(x).com", "acme.com\nx.com"]:
            with self.assertRaises(ValueError, msg=bad):
                brief.clean_domain(bad)


class Scoring(unittest.TestCase):
    def test_tiers(self):
        self.assertEqual(brief.score([sig("migration", "strong", "2026-11-02")], T)["value"], 4)
        self.assertEqual(brief.score([sig("migration", "strong", "2026-08-01")], T)["value"], 3)
        self.assertEqual(brief.score([sig("hiring", "medium", "2026-11-02")], T)["value"], 2)
        self.assertEqual(brief.score([sig("hiring", "medium", "2026-07-01")], T)["value"], 1)
        self.assertEqual(brief.score([sig("leader", "medium", "2026-11-20")], T)["value"], 1)

    def test_extras_and_cap(self):
        s = [sig("migration", "strong", "2026-11-02"), sig("hiring", "medium", "2026-11-05"), sig("merger", "medium", "2026-10-01"), sig("rebrand", "strong", "2026-10-02")]
        self.assertEqual(brief.score(s, T)["value"], 6)  # 4 + 2 (cap)

    def test_same_type_counts_once(self):
        s = [sig("migration", "strong", "2026-11-02"), sig("migration", "strong", "2026-10-20"), sig("hiring", "medium", "2026-11-05"), sig("hiring", "medium", "2026-11-06")]
        self.assertEqual(brief.score(s, T)["value"], 5)

    def test_one_event_one_signal(self):
        s = [sig("migration", "strong", "2026-11-02", event="ad"), sig("bottleneck", "strong", "2026-11-02", event="ad")]
        self.assertEqual(brief.score(s, T)["value"], 4)
        s.append(sig("merger", "medium", "2026-10-01"))
        self.assertEqual(brief.score(s, T)["value"], 5)

    def test_leader_never_beats_other_medium(self):
        r = brief.score([sig("leader", "medium", "2026-12-01"), sig("hiring", "medium", "2026-07-01")], T)
        self.assertEqual(r["main"], 1)

    def test_window(self):
        self.assertEqual(brief.months_ago(T), dt.date(2026, 6, 8))
        self.assertEqual(brief.score([sig("migration", "strong", "2026-06-07")], T)["value"], 0)
        self.assertEqual(brief.score([sig("migration", "strong", "2026-06-08")], T)["value"], 3)
        self.assertEqual(brief.score([sig("migration", "strong", "2026-12-20")], T)["value"], 0)  # future
        self.assertEqual(brief.score([sig("partnership", "weak", "2026-11-20")], T)["value"], 0)  # weak never scores


class Style(unittest.TestCase):
    def draft(self, **kw):
        body = " ".join(["word"] * 69) + "?"
        b = {"email": {"subject": "CMS move", "body": "I saw the ad.\n\n" + body, "greeting": "Hi A,", "signoff": "B"}, "linkedin": "Hi A, I saw it. Is it open?", "call": None}
        b["email"].update(kw)
        return b

    def ok(self, b):
        return {(c["rule"] if d["draft"] == "Email" or c["rule"].startswith("Under") else "LI " + c["rule"]): c["ok"] for d in brief.style_checks(b) for c in d["checks"]}

    def test_pass(self):
        self.assertTrue(all(self.ok(self.draft()).values()))

    def test_fail_cases(self):
        self.assertFalse(self.ok(self.draft(body="Too short?"))["Body 60-80 words"])
        self.assertFalse(self.ok(self.draft(subject="Your site"))["Subject 1-4 words, no “your”"])
        self.assertFalse(self.ok(self.draft(subject="One two three four five"))["Subject 1-4 words, no “your”"])
        self.assertFalse(self.ok(self.draft(body=self.draft()["email"]["body"] + " Why?"))["Exactly one question"])
        self.assertFalse(self.ok(self.draft(body="I hope this finds you well. " + self.draft()["email"]["body"]))["No banned phrases"])
        b = self.draft()
        b["linkedin"] = "x" * 200 + "?"
        self.assertFalse(self.ok(b)["Under 200 characters"])


class Fit(unittest.TestCase):
    def test_lands_in_range(self):
        first, ask = "I saw the ad that Acme posted on Nov 2.", "Is the new CMS already chosen, or still open?"
        pool = [(1, 1, "It describes a CMS migration."), (2, 2, " ".join(["fit"] * 20)), (3, 2, " ".join(["proof"] * 18)), (5, 2, " ".join(["more"] * 9)), (6, 2, " ".join(["x"] * 14))]
        n = brief.wc(brief.fit_email(first, pool, ask))
        self.assertTrue(60 <= n <= 80, n)
        # a long optional sentence that would overshoot is skipped
        pool.append((4, 2, " ".join(["big"] * 60)))
        self.assertTrue(60 <= brief.wc(brief.fit_email(first, pool, ask)) <= 80)


class Dates(unittest.TestCase):
    def test_business_days(self):
        self.assertEqual(brief.bday(T, 8), dt.date(2026, 12, 18))  # Day 9
        self.assertEqual(brief.bday(dt.date(2026, 12, 12), 0), dt.date(2026, 12, 14))  # Saturday rolls to Monday

    def test_relative_news_date(self):
        d, approx = brief.rel_date("1 month ago", T)
        self.assertTrue(approx and d == dt.date(2026, 11, 8))


class Demo(unittest.TestCase):
    def test_demo_renders_three_briefs(self):
        with tempfile.TemporaryDirectory() as out:
            with contextlib.redirect_stdout(io.StringIO()):
                items = brief.demo(out)
            self.assertEqual(len(items), 3)
            for b, logo in items:
                d = os.path.join(out, b["domain"])
                for f in ("brief.md", "brief.html", "brief.json"):
                    self.assertTrue(os.path.getsize(os.path.join(d, f)) > 500, f)
                fails = [(x["draft"], c["rule"]) for x in b["style"] for c in x["checks"] if not c["ok"]]
                self.assertEqual(fails, [], b["domain"])
                self.assertIn("Draft — nothing sent", open(os.path.join(d, "brief.html"), encoding="utf-8").read())
                self.assertTrue(logo.startswith("data:image/png;base64,"))
            self.assertTrue(os.path.isfile(os.path.join(out, "index.html")))


def live_brief(sig_extra=None, proof=None):
    sg = dict(type="migration", strength="strong", date="2026-11-02", evidence="x", source="Web Manager job ad", url="https://e.com", title="Web Manager",
              notes="Languages: five languages", criteria=["Success means a site that's faster to build and run."])
    sg.update(sig_extra or {})
    sg = {k: v for k, v in sg.items() if v is not None}
    b = {"company": "Acme", "domain": "acme.com", "run_date": "2026-12-08", "sender": "Sam", "signals": [sg], "score": {"main": 0},
         "contact": {"name": "Ann Lee", "title": "Head of Web"}, "angle": {"proof": proof or brief.GENERIC_PROOF}}
    brief.build_drafts(b, T)
    return b


class Drafts(unittest.TestCase):
    def test_signoff_is_name_only(self):
        b = live_brief()
        self.assertEqual(b["email"]["signoff"], "Sam")
        self.assertNotIn("Regards", brief.email_text(b))

    def test_live_channel_is_linkedin_first(self):
        b = live_brief()
        self.assertTrue(b["channel_why"].startswith("LinkedIn first: no verified work email yet."))
        self.assertIn("LinkedIn: connection note with the one question (Day 2, Wed Dec 9)", b["sequence"])
        self.assertTrue(b["sequence"].startswith("Pre-warm:"))

    def test_opener_and_style(self):
        b = live_brief()
        self.assertTrue(b["email"]["body"].startswith("Acme’s Web Manager ad sets a clear bar: “a site that’s faster to build and run.”"))
        self.assertIn("In 20 minutes I can show how", b["email"]["body"])
        self.assertNotIn("correct me", b["email"]["body"])
        self.assertTrue(all(c["ok"] for d in brief.style_checks(b) for c in d["checks"]))
        self.assertTrue(b["call"]["opener"].startswith("Hi Ann, it’s Sam from Framer. I’m calling about the Web Manager role at Acme."))
        self.assertIn("If those dates are tight, the week after.", b["call"]["ask"])
        self.assertLess(len(b["linkedin"]), 200)

    def test_no_criteria_uses_date_form(self):
        self.assertIn("Acme’s Web Manager ad from Nov 2 describes a CMS migration.", live_brief(dict(criteria=["Own the roadmap for the web team."]))["email"]["body"])

    def test_news_opener(self):
        b = live_brief(dict(type="merger", title=None, headline="Acme to buy Beta - Reuters"))
        self.assertTrue(b["email"]["body"].startswith("I saw the news on Nov 2 that Acme to buy Beta."))

    def test_subjects(self):
        self.assertEqual(brief.subject_for(dict(type="migration", notes="Languages: five languages")), "Five languages, one CMS")
        self.assertEqual(brief.subject_for(dict(type="migration", notes="Languages: English, French, German")), "Three languages, one CMS")
        self.assertEqual(brief.subject_for(dict(type="rebrand", headline="AkzoNobel to be renamed Axanzo after merger")), "Axanzo at launch")
        self.assertEqual(brief.subject_for(dict(type="rebrand", headline="Acme plans a rebrand")), "Rebrand launch")
        self.assertEqual(brief.subject_for(dict(type="hiring")), "Web hiring")


class Sections(unittest.TestCase):
    ORDER = ["1. Signal", "Who to contact", "2. Angle", "3. Channel", "4. Message", "5. Call prep and objection", "Style check", "Assumptions to check", "Sources", "Method"]

    def test_order_demo_and_live(self):
        with tempfile.TemporaryDirectory() as out:
            with contextlib.redirect_stdout(io.StringIO()):
                items = brief.demo(out)
            b = brief.finalize(dict(live_brief(), angle=dict(brief.TYPES["migration"], doing="d", criteria="c", proof=brief.GENERIC_PROOF, risk="r", question="q"), flags=[], supporting=[], contact=dict(live_brief()["contact"], source=["x", ""], why="w"), method={"searches": 0, "notes": []}, why="w"))
            for x in [i[0] for i in items] + [b]:
                heads = [l[3:] for l in brief.render_md(x).split("\n") if l.startswith("## ")]
                self.assertEqual(heads, self.ORDER, x["domain"])
                hh = [h for h in __import__("re").findall(r"<h2>(?:<[^>]+>)*([^<]+)", brief.render_html(x))]
                self.assertEqual(hh, self.ORDER, x["domain"])
            self.assertTrue(all(i[0]["channel_why"] for i in items))


class Name(unittest.TestCase):
    def test_brand_name_casing(self):
        self.assertEqual(brief.brand_name("Dilitrust", "DiliTrust | Governance software"), "DiliTrust")
        self.assertEqual(brief.brand_name("Acme", "Welcome"), "Acme")
        self.assertEqual(brief.brand_name("Ace", "Place and Ace"), "Ace")


if __name__ == "__main__":
    unittest.main()
