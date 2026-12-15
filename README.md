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
Solana-ecosystem coins from CoinGecko `coins/markets`, excludes stables,
wrapped/bridged assets and tokenized securities (Ondo/xStock/PreStocks —
equity-market plumbing, not long-tail crypto), builds a category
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

**Cross-layer corroboration.** CoinGecko's markets list and its onchain
pool feed are independent pipelines. When both flag the same token, the
brief marks it `⇄ both layers` — and when the coin layer sees vertical
extension the pool payload cannot see (in the 2026-12-14 capture, PUNCH
was +920% in 7d), the pool verdict inherits the caution instead of
issuing a clean WATCH. Corroboration only counts within one capture
moment: if one layer is live and the other fell back to the sample, the
brief says so and does not count the match.

**Memory.** The agent remembers its last run's verdicts
(`output/state.json`) and opens each brief with what changed: new flags,
cleared flags, verdict flips. A monitor that cannot say what changed
since yesterday is just a snapshot.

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

**API key:** Layer 1 works keyless. Layer 2's trending-pools endpoint
answers keyless until its quota runs out (then HTTP 401), and the
new-pools endpoint wants a key; a free Demo key from
coingecko.com/en/api makes Layer 2 reliably live:

```bash
COINGECKO_API_KEY=your-demo-key python3 radar.py
```

Without a key, Layer 2 falls back to cache, then to the bundled sample
capture — the demo never dies on a rate limit, and the brief always
labels which source each layer actually used.

## Sample output (bundled capture, 2026-12-14)

```
# Long-Tail Radar brief — (sample capture 2026-12-14 14:46 UTC)

Verdicts: 5 WATCH · 7 CAUTION · 1 AVOID across 207 candidates.

Scanned 187 Solana-ecosystem coins (layer 1, keyless) and 20 Solana DEX pools (layer 2, onchain);
63 stables / wrapped / bridged / tokenized securities excluded.
Category baseline (187 coins, exclusions applied): median 24h move -0.14%,
79 advancers vs 108 decliners, median volume/market-cap 0.122.

## Watch list — ecosystem coins (sample capture, not live)

### Portal (PORTAL) — WATCH (signal 78/100, risk 10/100)
- volume/market-cap 0.90, 7.4x the ecosystem median ($11.98M traded on $13.23M cap)
- price +1.7% in 1h, +0.9% in 24h
- 7d trend +62.9% confirms the move is not a single candle
- risk: 7d move +63%, -12% vs its 7d median price

### Nietzschean Penguin (PENGUIN) — CAUTION (signal 61/100, risk 25/100)
- volume/market-cap 0.60, 4.9x the ecosystem median
- 7d trend +580.7% — too vertical to count as confirmation
- risk: 7d move +581%, +479% vs its 7d median price
- risk: extension cap: move is already vertical (7d > +300% or > +200%
  above 7d median) — verdict held at CAUTION

## Watch list — DEX pools (sample capture, not live)

### Punch / SOL — CAUTION ⇄ both layers (signal 58/100, risk 7/100)
- volume acceleration 1.0x the hourly average ($106,520 in 1h)
- 435 unique traders in the last hour
- cross-layer: also flagged in the coin layer (CAUTION, signal 66)
- risk: cross-layer: coin layer sees 7d +920% extension the pool
  payload cannot — verdict held at CAUTION

## Avoid list

### snowball (SNOWBALL) — AVOID (signal 45/100, risk 72/100)
- risk: 24h move +1439% — vertical; late buyers fund early exits
- risk: 7d move +1317%, +1328% vs its 7d median price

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
- **Outputs** — human brief, visual dashboard, `--json` so other
  agents can consume the radar as a tool, and `output/state.json`
  verdict memory for run-to-run diffs.

## Calibration check (2026-12-14, live data)

V1's risk model was too lenient, and we checked instead of guessing.
Across 233 ecosystem coins, median risk was 1/100 and the p90 was 4;
a token up +920% in 7 days (PUNCH) scored WATCH at risk 34, and
nothing reached AVOID — not even a +1,473% 24h mover. Using the 7d
sparkline in the same markets call, flagged coins sat at a median
+27% above their own 7d median price (unflagged: −1%), i.e. flags
skewed late, driven by a vertical tail.

Fixes, all in `score_coin()` / `score()` and auditable there:
extension risk from 7d move *and* distance above the 7d median price;
trend-confirmation points decay past +150%/7d instead of rewarding
verticals; a hard cap — 7d > +300% can never earn a clean WATCH;
volume anomalies with both 1h and 24h red are capped below the flag bar
(distribution until proven otherwise).
Same capture after the fix: 6 WATCH · 3 CAUTION · 1 AVOID in the coin
layer (was 9 · 1 · 0), PUNCH and PENGUIN held at CAUTION, SNOWBALL
correctly AVOID.

A second live check on 2026-12-15 found four more real faults, all fixed
and re-verified the same day: tokenized securities (an Ondo-tokenized
ETF, OpenAI PreStocks) were flagging as long-tail WATCHes — now excluded
with wrapped/bridged assets; a coin churning 2.67x its market cap while
down 9–11% in 24h scored a clean WATCH — heavy churn into a falling
price now caps at CAUTION; a pool up +92%/24h scored WATCH at risk
11/100 — the pool extension cap came down from +150% to +75%/24h; and
with Layer 2 on sample fallback, cross-layer "corroboration" compared
live coin data against yesterday's pools (PUNCH −30% live vs +30% in the
sample, same brief) — matches across different captures are now labelled
stale and never counted. On the bundled capture the coin layer now reads
4 WATCH · 4 CAUTION · 1 AVOID. This is a sanity check on live
distributions, not a backtest — the agent has no track record yet and
claims none.

## Honest limitations

- Scores are rules over market data, not predictions. A WATCH verdict
  means "this deserves a human look", never "buy this".
- Free-tier data has no holder distribution, authority flags, or
  liquidity-lock status — the brief lists these as unverified rather
  than guessing.
- Keyless onchain access is quota-limited and intermittent (trending
  pools answered, then 401'd, in the same evening); a free Demo key
  makes Layer 2 reliably live. Fallbacks are labelled in the brief.
- Trending pools skew toward already-moving tokens; the freshest
  launches need the new-pools endpoint (included, key permitting).

## Screenshots

Frames from the demo video (sample capture, 2026-12-14 — labelled as
such, not live data):

![Two layers scored against the ecosystem baseline](docs/screenshots/two-layers.png)

![Cross-layer caution: a vertical move never gets a clean WATCH](docs/screenshots/cross-layer-caution.png)

![Verdict cards from the self-contained dashboard](docs/screenshots/dashboard.png)

## How CoinGecko API is used

CoinGecko data is the product's only input, in two independent layers:

- **Layer 1** calls `GET /api/v3/coins/markets?vs_currency=usd&category=solana-ecosystem`
  (top 250, with 1h/24h/7d price change and 7d sparkline). It runs
  keyless and drives the category baseline every coin is scored against.
- **Layer 2** calls the onchain endpoints
  `GET /api/v3/onchain/networks/solana/trending_pools` and
  `GET /api/v3/onchain/networks/solana/new_pools` for pool volume,
  transactions, unique traders, liquidity and FDV. A free Demo key
  (see `.env.example`) makes this layer reliably live; without one it
  degrades to cache, then to the bundled sample capture, and the brief
  labels the source each layer actually used.

Every number in the brief and dashboard is traceable to one of these
responses. Data by [CoinGecko](https://www.coingecko.com).

## How Solana is used

The agent monitors Solana specifically: the Layer 1 universe is
CoinGecko's `solana-ecosystem` category, and Layer 2 reads Solana DEX
pools (`onchain/networks/solana/...`) — pool age, buy/sell pressure,
unique-trader breadth and liquidity-to-FDV on Solana venues. It is
read-only by design: no wallet connection, no signing, no trading.

## Hackathon note

Built during the **CoinGecko × Superteam "Long Tail" hackathon**
(Dec 1–15, 2026), **AI Agents track**: an agent that researches,
monitors, and decides what deserves attention using live CoinGecko
market + onchain data on Solana. Read-only by design — no trading,
no wallet signing.

MIT licensed. Research tooling, not financial advice.
