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

The demo is instant and offline. It shows the three reviewed case briefs (DiliTrust, Diabetes UK, AkzoNobel) with contacts named from public sources, and no contact details.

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

Set the repo variable `BRIEF_SENDER` (locally the env `BRIEF_SENDER`) for the sign-off name. Default: `[Your name]`.

## Options

```
./brief <domain> [--company NAME] [--contact "Full Name, Title"] [--peers a.com,b.com,c.com]
                 [--sender NAME] [--no-search] [--out DIR]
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

- Signals: strong = redesign, CMS migration, rebrand, documented website bottleneck. Medium = acquisition, new leader, web hiring, dated event. Weak never scores.
- Score: main signal 4 (strong, under 90 days), 3 (strong, 90 days to 6 months), 2 (medium, under 90 days), 1 (medium, older, or leadership only). Add 1 per extra independent event of a different type, max +2. One announcement counts once. Window: 6 months.
- Supporting signals never score alone: website complexity, disconnected infrastructure, localisation. Each is verified, absent, unverified or n/a, with the observation and a separate hypothesis.
- Drafts are templates filled with sourced facts. A style check covers word count, subject, one question, banned phrases and LinkedIn length.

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
- Proof points come from `proof.json` (two customer stories). Otherwise a generic line is used.

## Nothing is ever sent

The tool writes files only. Review every draft and send it yourself.
