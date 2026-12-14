# 📡 Long-Tail Radar

**An AI agent that watches Solana's long tail so you don't have to — and shows its work.**

Thousands of Solana tokens trade every day below the radar of every dashboard.
The interesting moves (and the traps) happen there first: volume quietly
accelerating 8x above the ecosystem median, a pool whose liquidity is 2% of
its FDV, a 7-day vertical that means late buyers are funding early exits.
No human can watch 250 coins and every new DEX pool. An agent can — if it
explains itself.

Long-Tail Radar scans live CoinGecko data in two layers, scores every
candidate for **signal** and **risk** with transparent deterministic rules,
and emits a cited brief: what moved, the evidence numbers behind every
claim, and an explicit list of what it could not verify.

## What it does

**Layer 1 — ecosystem scan (keyless, always live).** Pulls the top 250
Solana-ecosystem coins from CoinGecko `coins/markets`, builds a category
baseline (median 24h move, advancers vs decliners, median
volume/market-cap), and flags anomalies against that baseline: volume
running many multiples of the median, healthy momentum bands, 7-day trend
confirmation, long-tail market caps.

**Layer 2 — DEX pool deep-dive (onchain).** Pulls trending + freshly
created Solana pools from CoinGecko's onchain endpoints and scores what
only pool data can show: volume acceleration vs the hourly average,
buy/sell pressure, unique-trader breadth, liquidity-to-FDV ratio, turnover
(wash-trading smell test), pool age.

**Verdicts, not vibes.** Every candidate gets signal 0–100, risk 0–100,
and a verdict — `WATCH`, `CAUTION`, `AVOID`, or `NOISE` — with the
evidence lines that produced the score. When nothing clears the bar, it
says so. When it cannot verify holder concentration, mint authority, or
liquidity locks, it says that too, in the brief, every time.

Cross-layer corroboration happens naturally: in the sample run below, the
agent independently flagged **PUNCH** in the coin layer (signal 86) and
the **Punch/SOL pool** in the pool layer (signal 58) — same move, two
data sources, one story.

## Run it

Python 3 stdlib only. No dependencies, no build step.

```bash
python3 radar.py              # live data: brief to stdout, files to output/
python3 radar.py --offline    # bundled sample data (demo mode, always works)
python3 radar.py --top 5      # watch/avoid list size
python3 radar.py --json       # machine-readable output for other agents
```

Outputs: `output/brief.md` (the cited brief) and `output/dashboard.html`
(self-contained dashboard — open it in any browser, no server needed).

**API key:** Layer 1 works keyless. CoinGecko's onchain endpoints want an
API key; a free Demo key from coingecko.com/en/api unlocks live Layer 2:

```bash
COINGECKO_API_KEY=your-demo-key python3 radar.py
```

Without a key, Layer 2 falls back to cache, then to the bundled sample
capture — the demo never dies on a rate limit. Responses are cached for
120s to respect free-tier quotas.

## Sample output (live run, 2026-12-14)

```
# Long-Tail Radar brief — 2026-12-14 14:42 UTC

Scanned 233 Solana-ecosystem coins (layer 1) and 20 Solana DEX pools (layer 2).
Category baseline: median 24h move -0.05%, 105 advancers vs 128 decliners,
median volume/market-cap 0.119.

## Watch list — ecosystem coins

### Portal (PORTAL) — WATCH (signal 78/100, risk 4/100)
- volume/market-cap 0.91, 7.7x the ecosystem median ($12.06M traded on $13.28M cap)
- price +1.7% in 1h, +1.0% in 24h
- 7d trend +62.9% confirms the move is not a single candle

### Punch (PUNCH) — WATCH (signal 86/100, risk 34/100)
- volume/market-cap 1.75, 14.8x the ecosystem median
- price +11.2% in 1h, +33.9% in 24h
- risk: churn this high usually means distribution or wash flow
- risk: 7d move +920%

## Watch list — DEX pools

### JOB / SOL — WATCH (signal 61/100, risk 5/100)
- volume acceleration 1.8x the hourly average ($77,017 in 1h)
- buy pressure 58% (560 buys / 406 sells in 1h)
- 149 unique traders in the last hour

## What this agent could not verify
- holder concentration (top-10 wallets)
- mint / freeze authority status of the base token
- whether volume is wash trading — turnover is a smell test, not proof
- team, roadmap and social claims — the agent reads market data only
- whether liquidity is locked or can be pulled by the deployer
```

## Architecture

```
CoinGecko API ──► fetch layer ──► feature layer ──► scoring ──► brief.md
 (markets +       live→cache→     anomalies vs      signal/     dashboard.html
  onchain)        sample fallback  baseline          risk/verdict  --json
```

- **Fetch layer** — aggressive caching, retry, graceful degradation.
  The agent always produces a brief and always labels its data source.
- **Feature layer** — volume acceleration, buy pressure, trader breadth,
  liquidity ratio, turnover, momentum bands, pool age; coin features are
  measured against the live category baseline, not fixed thresholds.
- **Scoring** — deterministic weighted rules. Every point is traceable to
  an evidence line in the brief. No LLM in the loop, no black box:
  two runs on the same data give the same verdict, and a judge can audit
  any score by reading `score()` / `score_coin()` in `radar.py`.
- **Outputs** — human brief, visual dashboard, and `--json` so other
  agents can consume the radar as a tool.

## Honest limitations

- Scores are rules over market data, not predictions. A WATCH verdict
  means "this deserves a human look", never "buy this".
- Free-tier data has no holder distribution, authority flags, or
  liquidity-lock status — the brief lists these as unverified rather
  than guessing.
- Keyless onchain access is quota-limited and intermittent; a free
  Demo key makes Layer 2 reliably live.
- Trending pools skew toward already-moving tokens; the freshest
  launches need the new-pools endpoint (included, key permitting).

## Hackathon note

Built during the **CoinGecko × Superteam "Long Tail" hackathon**
(Dec 1–15, 2026), **AI Agents track**: an agent that researches,
monitors, and decides what deserves attention using live CoinGecko
market + onchain data on Solana. Read-only by design — no trading,
no wallet signing.

MIT licensed. Research tooling, not financial advice.
