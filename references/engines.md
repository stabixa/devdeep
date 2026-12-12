# Engines: setup, health checks and fixes

Read this when the telemetry tree lists a backend under `⚠️ Degraded:` or when installing devdeep on
a new machine. Everything here is free: local, self-hosted or keyless.

## Backends

The engine runs all of these in parallel. Rows marked *optional* are skipped and reported as degraded
when the tool is not installed; the keyless rows need only network access.

| Backend | What it adds | How the engine finds it | Health check |
|---|---|---|---|
| SearXNG *(optional)* | Metasearch, and the trusted worldwide sweep (`site:` queries against the registry) | `DEVDEEP_SEARXNG_URL`, default `http://127.0.0.1:8888`; JSON output must be enabled | `curl "<url>/search?q=test&format=json"` |
| Firecrawl, self-hosted *(optional)* | Full-page Markdown of JS-rendered pages | `DEVDEEP_FIRECRAWL_URL`, default `http://127.0.0.1:3002`; sent with `X-Firecrawl-Mode: local` | `curl <url>/` |
| last30days *(optional)* | Reddit, YouTube, HN, dev.to, GitHub from the last 30 days | `DEVDEEP_LAST30DAYS_SCRIPT`, default `~/.agents/skills/last30days/scripts/last30days.py` | `python <script> --preflight` |
| agent-reach *(optional)* | YouTube, Reddit, GitHub and web reads from the local IP | `agent-reach` on `PATH` | `agent-reach doctor` |
| argo-search *(optional)* | Multi-engine web and engineering-blog search | `argo-search` on `PATH` | `argo-search --version` |
| GitHub CLI *(optional)* | Stars, releases, issues, peer repos | `gh` on `PATH`, signed in | `gh auth status` |
| Hacker News, Stack Overflow, Lobste.rs | Engineering discussion and Q&A | keyless HTTPS | — |
| Registries and EOL | Latest versions and dates from npm, PyPI, crates.io, Go proxy, RubyGems, pub.dev, Packagist, Hex, deps.dev (NuGet, Maven); `endoflife.date` | keyless HTTPS | — |
| OSV.dev, FIRST EPSS, CISA KEV | Advisories per package version, exploit probability, known-exploited flag | keyless HTTPS | — |
| deps.dev | OpenSSF Scorecard per repo | keyless HTTPS | — |
| arXiv, OpenAlex | Papers | keyless HTTPS | — |
| Regional feeds | Qiita and Zenn (Japan), Juejin (China), Habr (Russian-language), programming.dev (Lemmy), GitLab, Stack Exchange sites, MDN, Baseline, Hugging Face, OpenRouter | keyless HTTPS | `python scripts/verify_sources.py --apis` |

With no optional backend installed the engine still returns versions, EOL, advisories, exploit
signals, HN, Stack Overflow, Lobste.rs, papers and the regional feeds. SearXNG is the one worth
adding first: without it there is no worldwide sweep.

## Output

Written to `~/Documents/DeepResearch` (or `DEVDEEP_SAVE_DIR`, or `--out-dir`):

- `<slug>-<date>-raw.md`: the evidence dossier to read
- `<slug>-<date>.json`: the same evidence, structured (`schema: devdeep.raw.v3`)
- `<slug>-<date>.html`: the report
- `index.html`: searchable library of every report in the folder

To confirm a run was free, read two fields of the JSON: `llm_calls_by_engine` is 0 and
`credentials_stripped` counts the secret environment variables removed from engine subprocesses.

## Fixes

- **Sweep returns few hits, or SearXNG reports `too many requests` or `CAPTCHA`.** Upstream search
  engines throttle bursts. The sweep already sends one query at a time with a pause; enable more
  upstream engines in SearXNG's `settings.yml` (brave, startpage, duckduckgo, bing, yahoo, mwmbl work
  without keys) and restart it.
- **Firecrawl scrapes time out.** The first scrape after a cold start can take 30 s; the engine waits
  60 s, then falls back to `agent-reach` and finally a direct fetch. Restart the Firecrawl Playwright
  service if every scrape times out.
- **agent-reach shows `RATE_LIMITED` or Reddit 403.** An upstream cooldown, not a local fault; the
  other backends still cover Reddit and the web. Retry after the time in the message.
- **arXiv or OpenAlex return nothing.** Correct for a topic with no academic literature; it is not
  flagged as degraded.
- **Stack Exchange feeds return nothing late in the day.** The keyless quota is 300 requests a day
  per IP; it resets at midnight UTC.
- **Windows.** Set `PYTHONUTF8=1`. Pass CLI JSON arguments as an argv list, not through a shell
  string.
