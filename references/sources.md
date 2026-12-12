# Trusted sources: registry, packs and your focus profile

Read this when changing which sites devdeep trusts, when a topic lands in the wrong source pack, or
when setting up the focus profile.

## How a topic reaches sources

1. **Classify.** The topic's words are matched against each pack's `kw` list in
   `scripts/sources.json`. Up to three packs win; multi-word keywords weigh more. A topic that names
   no technology falls back to the focus profile's packs, then to `general`.
2. **Angle and communities.** The first pack sets the technical search qualifier (`angle`); all
   chosen packs together set the subreddits and the Stack Exchange sites for the run.
3. **Sweep.** Tier 1-2 registry sites in the chosen packs are grouped four per query, regions taken
   in turn (Europe, Asia, Africa, Oceania, Latin America, Middle East, global, North America), and
   searched through SearXNG with `site:` filters, one query at a time. Budget: 6 queries on `quick`,
   8 on `standard`, 14 on `deep`. A result is kept when it is on a registry site and shares two topic
   terms.
4. **Feeds.** Tier 3 communities are read through their own keyless APIs (see
   [engines.md](engines.md)), in their own language.
5. **Rank.** Every web result is annotated with its registry tier and region; tier 1-2 pages are the
   first candidates for full-page extraction.

## Registry schema (`scripts/sources.json`)

```json
{"d": "kotlinlang.org", "n": "Kotlin", "r": "eu", "c": "CZ", "t": 1, "p": ["mobile", "systems"], "l": "en"}
```

| Key | Meaning |
|---|---|
| `d` | Domain. A lookup matches the most specific suffix, so `blog.example.com` can differ from `example.com`. |
| `n` | Display name. |
| `r` | Region: `global` (standards bodies, open foundations), `na`, `eu`, `asia`, `africa`, `oceania`, `latam`, `mena`. It is where the organisation is based, not where its readers are. |
| `c` | Optional ISO country code. |
| `t` | Tier: `1` primary (official docs, standards, regulators, national CERTs), `2` respected engineering blogs and editorial, `3` community. |
| `p` | Packs the site belongs to. |
| `l` | Optional language code when not English. |

Packs: `web`, `ai`, `backend`, `cloud`, `security`, `data`, `mobile`, `tv`, `payments`, `obs`,
`systems`, `design`, `general`. Each pack has `label`, `kw`, `subs`, `se` and `angle`.

## Adding or removing a site

Add one line to `sites` (keep the list grouped by region), then run both checks:

```
python scripts/verify_sources.py --sites --region <region>
python -m unittest discover -s tests
```

A site qualifies when it is the primary source for something (a spec, a product's docs, an agency's
advisories) or an engineering team writing about systems it runs, and it answers from the open
internet. Content farms, paywalled-only sites and aggregators that rewrite other sources stay out.
Remove a site when `verify_sources.py` reports it `DEAD` on two different days.

## Focus profile (private)

```
python scripts/build_profile.py            # writes ~/.config/devdeep/profile.json
python scripts/build_profile.py --dry-run  # print only
```

The script reads your local agent chat histories (Claude Code, Codex, Gemini CLI, opencode; add more
with `--history "<glob>"`), counts sessions per pack, and stores only pack names, weights and
subreddit names. Prompts, project names and paths are never written, and the profile is never part of
this repository. Set `DEVDEEP_PROFILE` to keep it elsewhere.

| Profile key | Effect |
|---|---|
| `focus_packs` | Packs used when a topic names no technology. |
| `pack_weights` | Share of your sessions per pack; the last tie-breaker, after match strength and the order packs appear in the topic. |
| `subreddits` | Communities searched when the topic's packs suggest none. |
| `extra_sites` | Your own trusted sites, same schema as the registry; merged in at load. Their domains go out as `site:` filters to your SearXNG instance and its upstream search engines, so list public sites only. |

`profile.example.json` at the repository root shows the format.
