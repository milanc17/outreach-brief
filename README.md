# Outreach brief

Turns a company domain into a draft outreach brief for a Framer GTM rep: sourced buying signals, a likely contact, and draft messages.

## Why

I built this after the Framer GTM case, to make that process repeatable: signal → angle → channel → message → objection, with sources and assumptions shown so a rep can review in minutes. Every brief follows that order.

Python 3.9+, standard library only. The documentation is in British English; the generated outreach is American English.

## Quickstart

```
git clone https://github.com/milanc17/outreach-brief && cd outreach-brief && ./brief demo
./brief acme.com        # live run: briefs/acme.com/brief.md, brief.html, brief.json
```

Open `briefs/demo/index.html` or `briefs/<domain>/brief.html`. The HTML is one self-contained file.

The demo is instant and offline. It shows the three reviewed case briefs (DiliTrust, Diabetes UK, AkzoNobel) with contacts named from public sources, and no contact details. The drafts are generated from the stored signals, so they always match the current templates.

## GitHub Actions

```
gh workflow run brief.yml -f domain=acme.com
gh workflow run brief.yml -f domain=demo
```

The brief appears in the job summary and as the `briefs` artifact. Pushes and pull requests run the tests and the demo.

## Optional: Firecrawl

Add a repo secret `FIRECRAWL_API_KEY`. Locally, run `npm i -g firecrawl-cli` and log in. It adds:

- news search for rebrands, mergers, new leaders and new sites (4 searches),
- a LinkedIn people search for the contact (1 search).

Searches are capped at 8 per run. Without it the tool uses keyless job-board APIs and Google News RSS (links are Google redirects: open them to confirm the source), and gives a role to search for instead of a name.

Set the repo variables `BRIEF_SENDER` and `BRIEF_TEAM` (locally the env vars, or `--sender` and `--team`) for the sign-off name and your Framer team. Defaults: `[Your name]` and `[team]`. A draft that still has a placeholder gets a "Fill in your name and team" flag.

## Options

```
./brief <domain> [--company NAME] [--contact "Full Name, Title"] [--peers a.com,b.com,c.com]
                 [--sender NAME] [--team NAME] [--no-search] [--out DIR]
./brief demo [--live]   # --live re-runs the live pipeline on the three demo domains
```

`--peers` (3 or more with readable sitemaps) enables the website complexity comparison.

## How to review a brief

1. Read "Stop and check" first. It flags a site that already uses Framer, or a named destination platform in a job ad.
2. Open every source link. Check the date and the wording.
3. Work through "Assumptions to check". Anything inferred is there, and the drafts phrase it as a question.
4. Confirm the contact and current role on LinkedIn. Find a verified work email yourself: the tool never finds one, so live briefs go LinkedIn first.
5. Edit the drafts. You send them.

## Method

- Signals: strong = redesign, CMS migration, rebrand, documented website bottleneck, a job ad for the website (web, website, front-end or CMS in the title or duties), a new marketing, web, brand, digital or communications leader. Medium = acquisition, adjacent marketing, design, brand or communications roles. Weak never scores.
- A dated event is a timing hint: it is listed and can raise urgency, but adds no points. With only a timing hint, there are no drafts.
- Score: main signal 4 (strong, under 90 days), 3 (strong, 90 days to 6 months), 2 (medium, under 90 days), 1 (medium, older). Add 1 per extra independent event of a different type, max +2. One announcement counts once. Window: 6 months.
- Supporting signals never score alone: website complexity, disconnected infrastructure, localisation. Each is verified, absent, unverified or n/a, with the observation and a separate hypothesis.
- Drafts are templates filled with sourced facts. Every email has four short paragraphs, so the contact gets an answer for each step:
  1. the problem, taken from the main signal (the job ad's success criteria, or the news),
  2. what usually happens at Framer in that situation,
  3. who you are (`--sender`, `--team`) and a matching customer result from `proof.json`,
  4. one question: a 20-minute chat.

  The LinkedIn note carries the same problem, result and ask in under 300 characters. If no customer story matches, the email says so and the brief flags it: pick one from framer.com/stories.
- A style check covers email length (80-140 words), subject, one question, the "what we usually see" line, a named customer, banned phrases and LinkedIn length.
- LinkedIn activity (engagement with competitors or adjacent tools) is not checked. Every live brief flags it for a manual look.

The three checks are vendored from my public repos:
[sitemap-page-counter](https://github.com/milanc17/sitemap-page-counter),
[website-stack-check](https://github.com/milanc17/website-stack-check),
[localisation-check](https://github.com/milanc17/localisation-check).

## Limits

- No headcount or country check. Confirm the company has 100+ employees in the US, EU or UK.
- Contacts come from search snippets and need confirming. No emails or phone numbers are found.
- Job boards read: Lever, Greenhouse, Ashby, Workable, Recruitee. Others (Workday, SmartRecruiters) are not.
- News dates from Firecrawl can be relative ("1 month ago") and are marked approximate.
- Sitemap dates can reflect republishing, not a real change. The subdomain scan uses crt.sh, which is often busy.
- Proof points come from `proof.json` (five customer stories). Otherwise a generic line is used.

## Nothing is ever sent

The tool writes files only. Review every draft and send it yourself.
