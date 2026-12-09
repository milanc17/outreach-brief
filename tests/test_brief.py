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
        self.assertEqual(brief.score([sig("leader", "strong", "2026-11-20")], T)["value"], 4)  # new leader is strong
        self.assertEqual(brief.score([sig("leader", "strong", "2026-08-01")], T)["value"], 3)
        self.assertEqual(brief.points(sig("event", "timing", "2026-11-20"), T), 0)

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

    def test_leader_never_beats_equal_points(self):
        r = brief.score([sig("leader", "strong", "2026-12-01"), sig("migration", "strong", "2026-11-20")], T)
        self.assertEqual(r["main"], 1)

    def test_timing_hint_adds_no_points(self):
        r = brief.score([sig("redesign", "strong", "2026-11-02"), sig("event", "timing", "2026-11-17")], T)
        self.assertEqual(r["value"], 4)
        self.assertIn("Timing hint", r["explanation"])
        only = brief.score([sig("event", "timing", "2026-11-17")], T)
        self.assertEqual((only["value"], only["main"]), (0, None))

    def test_window(self):
        self.assertEqual(brief.months_ago(T), dt.date(2026, 6, 8))
        self.assertEqual(brief.score([sig("migration", "strong", "2026-06-07")], T)["value"], 0)
        self.assertEqual(brief.score([sig("migration", "strong", "2026-06-08")], T)["value"], 3)
        self.assertEqual(brief.score([sig("migration", "strong", "2026-12-20")], T)["value"], 0)  # future
        self.assertEqual(brief.score([sig("partnership", "weak", "2026-11-20")], T)["value"], 0)  # weak never scores


def ev(type_, headline, date, strength="medium"):
    return dict(type=type_, strength=strength, date=date, headline=headline, evidence=headline, source="News", url="https://e.com/" + headline[:8])


class NewsEvents(unittest.TestCase):
    AKZO = [ev("merger", "UK watchdog considers AkzoNobel, Axalta remedies for proposed $25 billion merger - Reuters", "2026-11-25"),
            ev("merger", "AkzoNobel & Axalta to be named Axanzo following completed merger - Woodworking Network", "2026-10-20"),
            ev("rebrand", "AkzoNobel and Axalta Announce New Name - Trade Only Today", "2026-10-16")]

    def test_pending_merger_stays_pending(self):  # "following completed merger" is future tense, and a newer regulator story exists
        e = [dict(x) for x in self.AKZO]
        brief.tag_events(e, "AkzoNobel")
        self.assertFalse(any(x.get("completed") for x in e))

    def test_completed_merger(self):
        e = [ev("merger", "AkzoNobel completes merger with Axalta - Reuters", "2026-12-01"), ev("merger", "UK regulator clears AkzoNobel Axalta merger", "2026-11-20")]
        brief.tag_events(e, "AkzoNobel")
        self.assertTrue(all(x.get("completed") for x in e))
        s = e[0]
        self.assertNotIn("closing day", brief.tinfo(s)["q"])
        self.assertIn("completing", brief.tinfo(s)["doing"])

    def test_newer_pending_beats_older_completed(self):
        e = [ev("merger", "AkzoNobel completes acquisition of Foo", "2026-08-01"), ev("merger", "AkzoNobel to buy Bar in new deal", "2026-11-20")]
        brief.tag_events(e, "AkzoNobel")
        self.assertFalse(any(x.get("completed") for x in e))

    def test_rename_from_the_merger_scores_once(self):
        e = [dict(x) for x in self.AKZO]
        brief.tag_events(e, "AkzoNobel")
        self.assertEqual({x["event"] for x in e if x["type"] in ("merger", "rebrand")}, {"deal"})
        r = brief.score(e, T)
        self.assertEqual(r["value"], 4)  # one event, not 4 + 1
        self.assertEqual(e[r["main"]]["type"], "rebrand")  # the cause (merger) doesn't outrank the upcoming rebrand

    def test_upcoming_rebrand_takes_the_new_name(self):
        e = [dict(x) for x in self.AKZO]
        brief.tag_events(e, "AkzoNobel")
        rb = e[2]
        self.assertEqual((rb["strength"], brief.subject_for(rb)), ("strong", "Axanzo at launch"))

    def test_rebrand_after_closing_is_medium(self):
        e = [ev("merger", "AkzoNobel completes merger with Axalta", "2026-12-01"), ev("rebrand", "AkzoNobel and Axalta announce new name", "2026-10-16")]
        brief.tag_events(e, "AkzoNobel")
        self.assertEqual(e[1]["strength"], "medium")

    def test_unrelated_rebrand_still_counts(self):
        e = [ev("merger", "AkzoNobel, Axalta merger heads to vote - Reuters", "2026-11-25"), ev("rebrand", "AkzoNobel unveils new logo for decorative paints - Paint Mag", "2026-11-10")]
        brief.tag_events(e, "AkzoNobel")
        self.assertNotIn("event", e[1])
        self.assertEqual(brief.score(e, T)["value"], 3)


class Style(unittest.TestCase):
    def draft(self, **kw):
        body = " ".join(["word"] * 89) + "? What we usually see at Framer is x. Acme."
        b = {"email": {"subject": "CMS move", "body": "I saw the ad.\n\n" + body, "greeting": "Hi A,", "signoff": "B"}, "linkedin": "Hi A, I saw it. Is it open?", "call": None, "angle": {"proof": {"name": "Acme"}}}
        b["email"].update(kw)
        return b

    def ok(self, b):
        return {(c["rule"] if d["draft"] == "Email" or c["rule"].startswith("Under") else "LI " + c["rule"]): c["ok"] for d in brief.style_checks(b) for c in d["checks"]}

    def test_pass(self):
        self.assertTrue(all(self.ok(self.draft()).values()))

    def test_fail_cases(self):
        self.assertFalse(self.ok(self.draft(body="Too short? What we usually see at Framer is x. Acme."))["Body 80-140 words"])
        self.assertFalse(self.ok(self.draft(body="Acme? What we usually see at Framer " + " ".join(["w"] * 150)))["Body 80-140 words"])
        self.assertFalse(self.ok(self.draft(body=self.draft()["email"]["body"].replace("What we usually see at Framer", "We see")))["Says what we usually see at Framer"])
        self.assertFalse(self.ok(self.draft(body=self.draft()["email"]["body"].replace("Acme", "Zed")))["Names a customer or flags missing proof"])
        self.assertFalse(self.ok(self.draft(subject="Your site"))["Subject 1-4 words, no “your”"])
        self.assertFalse(self.ok(self.draft(subject="One two three four five"))["Subject 1-4 words, no “your”"])
        self.assertFalse(self.ok(self.draft(body=self.draft()["email"]["body"] + " Why?"))["Exactly one question"])
        self.assertFalse(self.ok(self.draft(body="I hope this finds you well. " + self.draft()["email"]["body"]))["No banned phrases"])
        b = self.draft()
        b["linkedin"] = "x" * 300 + "?"
        self.assertFalse(self.ok(b)["Under 300 characters"])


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
            self.assertEqual([i[0]["angle"]["proof"]["name"] for i in items], ["Legora", "(RED)", "Perplexity"])
            self.assertTrue(all("What we usually see at Framer" in i[0]["email"]["body"] and i[0]["email"]["signoff"].startswith("Have a great day,") for i in items))


def live_brief(sig_extra=None, proof=None, sender="Sam", team="enterprise"):
    sg = dict(type="migration", strength="strong", date="2026-11-02", evidence="x", source="Web Manager job ad", url="https://e.com", title="Web Manager",
              notes="Languages: five languages", criteria=["Success means a site that's faster to build and run."])
    sg.update(sig_extra or {})
    sg = {k: v for k, v in sg.items() if v is not None}
    b = {"company": "Acme", "domain": "acme.com", "run_date": "2026-12-08", "sender": sender, "team": team, "signals": [sg], "score": {"main": 0},
         "contact": {"name": "Ann Lee", "title": "Head of Web"}, "angle": {"proof": proof or brief.GENERIC_PROOF}}
    brief.build_drafts(b, T)
    return b


class Drafts(unittest.TestCase):
    LEGORA = dict(name="Legora", on="running its whole site in-house", result="30 editors now ship 40+ updates a week", short="30 editors, 40+ updates a week")

    def test_email_four_parts_in_order(self):
        b = live_brief(proof=self.LEGORA)
        body = b["email"]["body"]
        marks = ["Acme is moving its website to a new CMS, and the Web Manager ad sets a clear bar: “a site that’s faster to build and run.”",
                 "What we usually see at Framer is that when page changes still go through developers, the languages drift", "Legora", "If the CMS choice is still open, worth a 20-minute chat?"]
        pos = [body.index(m) for m in marks]
        self.assertEqual(pos, sorted(pos))
        self.assertIn("I’m Sam, part of the enterprise team at Framer.", body)
        self.assertEqual(body.count("?"), 1)
        self.assertEqual(len(body.split("\n\n")), 4)
        self.assertEqual(b["email"]["signoff"], "Have a great day,\nSam")
        txt = brief.email_text(b)
        self.assertTrue(txt.startswith("Hi Ann,\n\n") and txt.endswith("Have a great day,\nSam"))
        self.assertTrue(all(c["ok"] for d in brief.style_checks(b) for c in d["checks"]))

    def test_linkedin(self):
        b = live_brief(proof=self.LEGORA)
        self.assertEqual(b["linkedin"], "Hi Ann, saw the Web Manager role at Acme. Legora runs its site on Framer: 30 editors, 40+ updates a week. Worth a 20-minute chat while the CMS is still open?")
        long_title = live_brief(dict(title="Senior " + "Website " * 30 + "Manager"), proof=self.LEGORA)["linkedin"]
        for li in (b["linkedin"], long_title, live_brief()["linkedin"]):
            self.assertLess(len(li), 300)
            self.assertEqual(li.count("?"), 1)

    def test_placeholder_and_proof_flags(self):
        flags = [f["text"] for f in live_brief()["flags"]]
        self.assertIn("No matching customer story. Pick one from framer.com/stories before sending.", flags)
        self.assertNotIn("Fill in your name and team before sending.", flags)
        b = live_brief(proof=self.LEGORA, sender="[Your name]", team="[team]")
        self.assertIn("Fill in your name and team before sending.", [f["text"] for f in b["flags"]])
        self.assertIn("part of the [team] team", b["email"]["body"])
        self.assertIn("Fill in your name and team before sending.", [f["text"] for f in live_brief(team="[team]")["flags"]])

    def test_live_channel_is_linkedin_first(self):
        b = live_brief()
        self.assertTrue(b["channel_why"].startswith("LinkedIn first: no verified work email yet."))
        self.assertIn("LinkedIn: connection note with the problem, a customer result and a 20-minute ask (Day 2, Wed Dec 9)", b["sequence"])
        self.assertIn("Email: the full problem, what usually happens, the customer result and the ask, once you have a verified address", b["sequence"])
        self.assertTrue(b["sequence"].startswith("Pre-warm:"))

    def test_call_prep(self):
        b = live_brief(proof=self.LEGORA)
        self.assertTrue(b["call"]["opener"].startswith("Hi Ann, it’s Sam from Framer. I’m calling about the Web Manager role at Acme. I sent a note about Legora’s result."))
        self.assertEqual(b["call"]["questions"][0], brief.TYPES["migration"]["q"])
        self.assertIn("If those dates are tight, the week after.", b["call"]["ask"])

    def test_no_criteria_uses_date_form(self):
        self.assertTrue(live_brief(dict(criteria=["Own the roadmap for the web team."]))["email"]["body"].startswith("Acme is moving its website to a new CMS, per the Web Manager ad from Nov 2."))

    def test_news_opener_and_asks(self):
        b = live_brief(dict(type="merger", title=None, headline="Acme to buy Beta - Reuters"))
        self.assertTrue(b["email"]["body"].startswith("Acme is going through a merger or acquisition, per the news on Nov 2: “Acme to buy Beta.”"))
        self.assertTrue(b["email"]["body"].endswith("Worth a 20-minute chat about the launch site?"))
        self.assertIn("saw the Nov 2 news: “Acme to buy Beta”.", b["linkedin"])
        b = live_brief(dict(type="rebrand", title=None, headline="Acme to be called Axanzo after merger"))
        self.assertTrue(b["email"]["body"].endswith("Worth a 20-minute chat about what Axanzo needs on day one?"))
        self.assertTrue(live_brief(dict(type="hiring", notes=""))["email"]["body"].endswith("\n\nWorth a 20-minute chat?"))

    def test_usually_for_every_scoring_type(self):
        for k, v in brief.TYPES.items():
            if v["strength"] != "weak":
                self.assertTrue(v["usually"], k)
        one = live_brief(dict(notes=""))["email"]["body"]
        self.assertIn("as slow as the old one", one)
        self.assertNotIn("languages drift", one)

    def test_subjects(self):
        self.assertEqual(brief.subject_for(dict(type="migration", notes="Languages: five languages")), "Five languages, one CMS")
        self.assertEqual(brief.subject_for(dict(type="migration", notes="Languages: English, French, German")), "Three languages, one CMS")
        self.assertEqual(brief.subject_for(dict(type="rebrand", headline="AkzoNobel to be renamed Axanzo after merger")), "Axanzo at launch")
        self.assertEqual(brief.subject_for(dict(type="rebrand", headline="Acme plans a rebrand")), "Rebrand launch")
        self.assertEqual(brief.subject_for(dict(type="hiring")), "Web hiring")


class Proof(unittest.TestCase):
    def pick(self, page, name, langs, main):
        return brief.pick_proof(page, name, langs, main)["name"]

    def test_demo_companies(self):  # synthetic pages: the demo works offline
        self.assertEqual(self.pick("<title>DiliTrust | Governance, risk and compliance software</title>", "DiliTrust", 5, "migration"), "Legora")
        self.assertEqual(self.pick("<title>Diabetes UK</title><meta name='description' content='Donate and fundraise'>", "Diabetes UK", 0, "redesign"), "(RED)")
        self.assertEqual(self.pick("<title>AkzoNobel | Paints and coatings</title>", "AkzoNobel", 0, "rebrand"), "Perplexity")

    def test_no_match_is_generic(self):
        self.assertEqual(self.pick("<title>Acme</title>", "Acme", 0, "migration"), "")

    def test_proof_file_fields(self):
        for p in json.load(open(os.path.join(os.path.dirname(brief.__file__), "proof.json"), encoding="utf-8")):
            self.assertTrue(all(p.get(k) for k in ("name", "claim", "url", "on", "result", "short", "tags")), p["name"])


class Tiers(unittest.TestCase):
    def test_hiring_website_ad_is_strong_and_adjacent_is_medium(self):
        board = [{"title": "Website Manager", "url": "https://e.com/1", "date": dt.date(2026, 11, 2), "text": "Run our marketing site.", "board": "lever", "slug": "acme"},
                 {"title": "Brand Designer", "url": "https://e.com/2", "date": dt.date(2026, 11, 3), "text": "Create campaign visuals.", "board": "lever", "slug": "acme"}]
        saved = brief.find_boards, brief.load_board, brief.today
        brief.find_boards, brief.load_board, brief.today = lambda *a: {("lever", "acme"): True}, lambda key: board, lambda: T
        try:
            ev = {x["title"]: x for x in brief.job_signals("acme.com", "Acme", "", brief.Run(no_search=True))}
        finally:
            brief.find_boards, brief.load_board, brief.today = saved
        self.assertEqual((ev["Website Manager"]["type"], ev["Website Manager"]["strength"]), ("hiring", "strong"))
        self.assertEqual(ev["Brand Designer"]["strength"], "medium")
        self.assertIn("(adjacent)", ev["Brand Designer"]["evidence"])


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
