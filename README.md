# devdeep

Deep research for software and technology topics, as an [Agent Skill](https://agentskills.io).
One engine run gathers evidence from every free research backend on your machine and from trusted
developer sources on every continent; the model you are already using reads that evidence and writes
a responsive HTML report. The engine makes no model calls, so it works with any model, agent or
provider.

## What a run collects

| Layer | Sources |
|---|---|
| Update-sensitive facts | npm, PyPI, crates.io, Go, RubyGems, pub.dev, Packagist, Hex, NuGet, Maven; endoflife.date; OSV advisories with EPSS exploit probability and CISA KEV flags; OpenSSF Scorecards |
| Code | GitHub repositories, releases and peer projects (`gh`) |
| Communities | Hacker News, Stack Overflow and Stack Exchange, Lobste.rs, Reddit, YouTube, programming.dev |
| Regional communities | Qiita and Zenn (Japan), Juejin (China), Habr (Russian-language), read in their own language and labelled for translation |
| Trusted sweep | A trust-ranked registry of 401 sites, swept with `site:` filters a few dozen per run, regions taken in turn: Europe 79, Asia 58, Africa 44, Oceania 18, Latin America 17, Middle East and North Africa 15, global standards bodies 66, North America 104 |
| Reference | MDN, Web Platform Baseline, Hugging Face, OpenRouter, OpenAlex, arXiv |
| Your library | Earlier reports on related topics, so new research builds on old |

Every backend is local, self-hosted or keyless. Missing backends are reported as degraded and the
run still finishes.

## Install

Copy or clone this repository into your agent's skills folder as `devdeep`:

```
git clone https://github.com/stabixa/devdeep ~/.agents/skills/devdeep
```

Requirements: Python 3.10+ (standard library only). Optional, each auto-detected: a
[SearXNG](https://docs.searxng.org) instance (needed for the trusted sweep), a self-hosted
[Firecrawl](https://github.com/firecrawl/firecrawl), and the `gh`, `last30days`, `agent-reach` and
`argo-search` CLIs. Endpoints and paths are set with environment variables listed in
[references/engines.md](references/engines.md).

## Use

Ask your agent for "deep research" on a technical topic, or run the engine yourself:

```
python scripts/devdeep_engine.py --topic "Postgres connection pooling" --packages "npm:pg" --products "postgresql" --depth standard --model "<your model>"
```

The agent's instructions are in [SKILL.md](SKILL.md).

## Make it yours

```
python scripts/build_profile.py     # learn your focus areas from local agent chat history (stays on your machine)
python scripts/verify_sources.py    # probe every registry site and feed, one by one
python -m unittest discover -s tests
```

The registry of trusted sites is [scripts/sources.json](scripts/sources.json); how to add a site, a
region or a topic pack is in [references/sources.md](references/sources.md). The focus profile holds
only pack names, weights and community names, and is never committed
([profile.example.json](profile.example.json) shows the format).

## Licence

MIT
