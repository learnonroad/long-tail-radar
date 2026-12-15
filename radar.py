#!/usr/bin/env python3
"""
Long-Tail Radar — an AI agent that watches Solana's long tail.

It pulls live CoinGecko data (onchain DEX pools on Solana + the
Solana-ecosystem market list for a category baseline), detects
anomalies in the pools nobody has time to watch, scores each one
for signal and risk with transparent deterministic rules, and emits
a cited brief: what moved, the evidence numbers behind every claim,
and an explicit list of what it could not verify.

Read-only. No trading, no wallet, no LLM API. Python stdlib only.

Usage:
    python3 radar.py              # live data, brief to stdout + files
    python3 radar.py --offline    # bundled sample data (demo mode)
    python3 radar.py --top 5      # show top 5 watch candidates
    python3 radar.py --json       # machine-readable output

Built during the CoinGecko x Superteam "Long Tail" hackathon
(Dec 2026), AI Agents track.
"""

import argparse
import html
import json
import math
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

API = "https://api.coingecko.com/api/v3"
POOLS_URL = API + "/onchain/networks/solana/trending_pools"
NEW_POOLS_URL = API + "/onchain/networks/solana/new_pools"
MARKETS_URL = (
    API + "/coins/markets?vs_currency=usd&category=solana-ecosystem"
    "&order=volume_desc&per_page=250&page=1"
    "&price_change_percentage=1h,24h,7d&sparkline=true"
)
HERE = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(HERE, ".cache")
SAMPLE_PATH = os.path.join(HERE, "sample_data.json")
CACHE_TTL = 120  # seconds; free tier is rate-limited, cache aggressively
STABLES = {"usdt", "usdc", "dai", "usds", "pyusd", "usde", "fdusd", "tusd"}
# Not long-tail crypto anomalies: tokenized securities (Ondo/xStock/
# PreStocks/Backpack) trade on equity-market plumbing, and wrapped or
# bridged assets just mirror another chain's price. Their volume/market-cap
# churn flagged as WATCH in live runs (2026-12-15), so they are excluded
# from candidates and from the category baseline.
EXCLUDED_NAME_MARKERS = ("tokenized", "xstock", "prestocks",
                         "backpack securities", "wrapped", "bridged")


def is_excluded(m):
    if (m.get("symbol") or "").lower() in STABLES:
        return True
    name = (m.get("name") or "").lower()
    return any(marker in name for marker in EXCLUDED_NAME_MARKERS)


# ---------------------------------------------------------------- data layer

def _fetch_json(url, timeout=20):
    headers = {"User-Agent": "long-tail-radar/1.0 (hackathon demo)"}
    # Optional free Demo API key (coingecko.com/en/api) raises rate limits
    # and unlocks the new-pools endpoint. Without it the keyless tier works
    # until its quota runs out, then the cache/sample fallback below keeps
    # the demo alive.
    api_key = os.environ.get("COINGECKO_API_KEY")
    if api_key:
        headers["x-cg-demo-api-key"] = api_key
    last_exc = None
    for attempt, backoff in enumerate((2, 6, 15)):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code == 401:
                raise RuntimeError(
                    "HTTP 401 — endpoint needs a CoinGecko API key "
                    "(free demo key: coingecko.com/en/api, set COINGECKO_API_KEY)"
                ) from exc
            if exc.code == 429 and attempt < 2:
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                wait = min(30, int(retry_after)) if str(retry_after).isdigit() else backoff
                print(f"[radar] rate limited (429), retrying in {wait}s",
                      file=sys.stderr)
                time.sleep(wait)
                continue
            if attempt < 2:
                time.sleep(backoff)
        except Exception as exc:
            last_exc = exc
            if attempt < 2:
                time.sleep(backoff)
    raise last_exc


def _cache_path(name):
    return os.path.join(CACHE_DIR, name + ".json")


def fetch(name, url, offline=False):
    """Returns (data, source).

    Live mode: live API -> cache (any age, labelled) -> bundled sample.
    Offline mode: bundled sample first, so demo runs are reproducible;
    cache only if the sample lacks the dataset.
    """
    if not offline:
        try:
            data = _fetch_json(url)
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(_cache_path(name), "w") as f:
                json.dump({"fetched_at": time.time(), "data": data}, f)
            return data, "live CoinGecko API"
        except Exception as exc:  # rate limit, network, anything
            print(f"[radar] live fetch failed for {name}: {exc}", file=sys.stderr)
        path = _cache_path(name)
        if os.path.exists(path):
            with open(path) as f:
                blob = json.load(f)
            age = time.time() - blob["fetched_at"]
            label = (f"cache ({int(age)}s old)" if age < CACHE_TTL
                     else f"stale cache ({int(age / 60)}m old, live fetch failed)")
            return blob["data"], label
    if os.path.exists(SAMPLE_PATH):
        with open(SAMPLE_PATH) as f:
            sample = json.load(f)
        if name in sample:
            return sample[name], "bundled sample data (captured " + sample.get(
                "captured_at", "unknown"
            ) + ")"
    path = _cache_path(name)
    if os.path.exists(path):
        with open(path) as f:
            blob = json.load(f)
        age = time.time() - blob["fetched_at"]
        return blob["data"], f"cache ({int(age)}s old)"
    raise RuntimeError(f"no data available for {name}")


def fnum(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


# ------------------------------------------------------------- feature layer

def pool_features(pool, now):
    a = pool["attributes"]
    vol = a.get("volume_usd") or {}
    chg = a.get("price_change_percentage") or {}
    tx = a.get("transactions") or {}
    h1_tx = tx.get("h1") or {}
    reserve = fnum(a.get("reserve_in_usd"))
    fdv = fnum(a.get("fdv_usd"))
    h1_vol = fnum(vol.get("h1"))
    h24_vol = fnum(vol.get("h24"))
    buys, sells = fnum(h1_tx.get("buys")), fnum(h1_tx.get("sells"))
    created = a.get("pool_created_at")
    age_hours = None
    if created:
        try:
            born = datetime.fromisoformat(created.replace("Z", "+00:00"))
            age_hours = max(0.0, (now - born).total_seconds() / 3600)
        except ValueError:
            pass
    name = a.get("name", "?")
    return {
        "name": name,
        "base_symbol": name.split("/")[0].strip().lower(),
        "address": a.get("address", ""),
        "price_usd": fnum(a.get("base_token_price_usd")),
        "reserve_usd": reserve,
        "fdv_usd": fdv,
        "liq_ratio": (reserve / fdv) if fdv > 0 else 0.0,
        "h1_vol": h1_vol,
        "h24_vol": h24_vol,
        "vol_accel": (h1_vol / (h24_vol / 24)) if h24_vol > 0 else 0.0,
        "turnover": (h24_vol / reserve) if reserve > 0 else 0.0,
        "buy_pressure": (buys / (buys + sells)) if (buys + sells) > 0 else 0.5,
        "h1_buys": int(buys),
        "h1_sells": int(sells),
        "unique_traders_h1": int(fnum(h1_tx.get("unique_traders"))),
        "chg_h1": fnum(chg.get("h1")),
        "chg_h6": fnum(chg.get("h6")),
        "chg_h24": fnum(chg.get("h24")),
        "age_hours": age_hours,
    }


def category_baseline(markets):
    """Median behaviour of the Solana ecosystem list, stables excluded."""
    rows = [
        m for m in markets
        if not is_excluded(m) and m.get("market_cap")
    ]
    if not rows:
        return None
    chg24 = [m["price_change_percentage_24h"] for m in rows
             if m.get("price_change_percentage_24h") is not None]
    vol_mcap = [m["total_volume"] / m["market_cap"] for m in rows
                if m.get("total_volume") and m.get("market_cap")]
    return {
        "coins": len(rows),
        "median_chg24": statistics.median(chg24) if chg24 else 0.0,
        "median_vol_mcap": statistics.median(vol_mcap) if vol_mcap else 0.0,
        "advancers": sum(1 for c in chg24 if c > 0),
        "decliners": sum(1 for c in chg24 if c < 0),
    }


# -------------------------------------------------------------- scoring layer
# Transparent rules. Every point is traceable to an evidence line.

def _clamp(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


def _verdict(signal, risk, cap=None):
    """cap='CAUTION' forbids a clean WATCH (vertical-extension guard)."""
    if risk >= 70:
        return "AVOID"
    if signal >= 55 and risk < 55:
        return "CAUTION" if cap == "CAUTION" else "WATCH"
    if signal >= 55:
        return "CAUTION"
    return "NOISE"


def score(f):
    signal_parts, risk_parts = [], []

    # --- signal (0-100) ---
    accel_pts = 30 * _clamp(math.log10(f["vol_accel"] + 1) / math.log10(11))
    signal_parts.append((accel_pts,
        f"volume acceleration {f['vol_accel']:.1f}x the hourly average "
        f"(${f['h1_vol']:,.0f} in 1h vs ${f['h24_vol']:,.0f} in 24h)"))

    pressure_pts = 20 * _clamp((f["buy_pressure"] - 0.5) * 2)
    signal_parts.append((pressure_pts,
        f"buy pressure {f['buy_pressure']:.0%} "
        f"({f['h1_buys']} buys / {f['h1_sells']} sells in 1h)"))

    breadth_pts = 20 * _clamp(math.log10(f["unique_traders_h1"] + 1) / 2.5)
    signal_parts.append((breadth_pts,
        f"{f['unique_traders_h1']} unique traders in the last hour"))

    # healthy momentum band: +2%..+40% in 1h scores best; vertical moves don't
    m = f["chg_h1"]
    if 2 <= m <= 40:
        momentum_pts = 15.0
    elif 0 < m < 2:
        momentum_pts = 15 * m / 2
    elif m > 40:
        momentum_pts = max(0.0, 15 - (m - 40) / 10)
    else:
        momentum_pts = 0.0
    signal_parts.append((momentum_pts, f"price {m:+.1f}% in 1h, {f['chg_h24']:+.1f}% in 24h"))

    depth_pts = 15 * _clamp(math.log10(f["reserve_usd"] + 1) / 6)
    signal_parts.append((depth_pts,
        f"${f['reserve_usd']:,.0f} pool liquidity against ${f['fdv_usd']:,.0f} FDV"))

    # --- risk (0-100) ---
    thin_pts = 30 * _clamp(1 - f["liq_ratio"] / 0.10)
    risk_parts.append((thin_pts,
        f"liquidity is {f['liq_ratio']:.1%} of FDV "
        f"({'thin: exits move price hard' if f['liq_ratio'] < 0.05 else 'workable depth'})"))

    extreme_pts = 25 * _clamp(abs(f["chg_h24"]) / 200)
    risk_parts.append((extreme_pts,
        f"24h move {f['chg_h24']:+.0f}%"
        + (" — vertical moves mean late buyers fund early exits"
           if abs(f["chg_h24"]) > 150 else "")))

    age = f["age_hours"]
    age_pts = 20 * _clamp(1 - (age or 999) / 72) if age is not None else 10
    risk_parts.append((age_pts,
        f"pool age {age:.0f}h" if age is not None else "pool age unknown"))

    wash_pts = 15 * _clamp((f["turnover"] - 5) / 20)
    risk_parts.append((wash_pts,
        f"24h volume is {f['turnover']:.1f}x pool liquidity"
        + (" — wash-trading smell" if f["turnover"] > 10 else "")))

    sell_pts = 10 * _clamp((0.5 - f["buy_pressure"]) * 2)
    risk_parts.append((sell_pts,
        f"sell pressure {1 - f['buy_pressure']:.0%} of 1h trades"))

    signal = round(sum(p for p, _ in signal_parts))
    risk = round(sum(p for p, _ in risk_parts))
    # A pool already up >75% in 24h never earns a clean WATCH, however
    # healthy its microstructure looks: the move has largely happened.
    # (Was +150%; a +92%/24h pool still scored a clean WATCH at risk
    # 11/100 in the 2026-12-15 live check, so the bar came down.)
    cap = "CAUTION" if f["chg_h24"] > 75 else None
    if cap and signal >= 55 and risk < 55:
        risk_parts.append((0,
            "extension cap: +75% in 24h — verdict held at CAUTION"))
    return {
        "signal": signal, "risk": risk, "verdict": _verdict(signal, risk, cap),
        "signal_evidence": [t for p, t in signal_parts if p >= 3],
        "risk_evidence": [t for p, t in risk_parts if p >= 3 or t.startswith("extension cap")],
    }


def coin_features(m):
    # 7d sparkline (hourly prices, same markets call) gives extension:
    # how far price has run above its own 7d median, and where it sits
    # in the 7d range. Absent in older sample captures -> None, and the
    # scorer simply skips those terms.
    spark = (m.get("sparkline_in_7d") or {}).get("price") or []
    ext = range_pos = None
    if len(spark) > 24 and spark[-1] > 0:
        med = statistics.median(spark)
        if med > 0:
            ext = spark[-1] / med - 1
        lo, hi = min(spark), max(spark)
        if hi > lo:
            range_pos = (spark[-1] - lo) / (hi - lo)
    return {
        "name": f"{m.get('name','?')} ({(m.get('symbol') or '').upper()})",
        "symbol": (m.get("symbol") or "").lower(),
        "mcap": fnum(m.get("market_cap")),
        "volume": fnum(m.get("total_volume")),
        "vol_mcap": (fnum(m.get("total_volume")) / fnum(m.get("market_cap")))
                    if fnum(m.get("market_cap")) > 0 else 0.0,
        "chg_h1": fnum(m.get("price_change_percentage_1h_in_currency")),
        "chg_h24": fnum(m.get("price_change_percentage_24h_in_currency"),
                        fnum(m.get("price_change_percentage_24h"))),
        "chg_7d": fnum(m.get("price_change_percentage_7d_in_currency")),
        "ath_change": fnum(m.get("ath_change_percentage")),
        "ext_vs_median": ext,
        "range_pos": range_pos,
    }


def score_coin(f, baseline):
    """Layer 1: keyless ecosystem scan. Same verdict language as pools.

    Calibrated 2026-12-14 against live data: v1 risk was too lenient
    (median risk 1/100 across 233 coins; a +920% 7d mover scored
    WATCH at risk 34). Extension terms and hard caps below are the fix;
    see README "Calibration check".
    """
    signal_parts, risk_parts = [], []
    median_vm = (baseline or {}).get("median_vol_mcap") or 0.1
    ratio = f["vol_mcap"] / median_vm if median_vm > 0 else 0
    signal_parts.append((35 * _clamp(math.log10(ratio + 1) / math.log10(21)),
        f"volume/market-cap {f['vol_mcap']:.2f}, {ratio:.1f}x the ecosystem "
        f"median ({money(f['volume'])} traded on {money(f['mcap'])} cap)"))
    m = f["chg_h1"]
    mom = 25.0 if 1 <= m <= 25 else (25 * m if 0 < m < 1 else
          max(0.0, 25 - (m - 25) / 5) if m > 25 else 0.0)
    signal_parts.append((mom, f"price {m:+.1f}% in 1h, {f['chg_h24']:+.1f}% in 24h"))
    signal_parts.append((15 * _clamp(1 - math.log10(f["mcap"] + 1) / 9),
        f"market cap {money(f['mcap'])} — long-tail territory, "
        "below the radar of most dashboards"))
    # Trend confirmation, but it stops rewarding verticals: past +150%
    # in 7d the points decay, because that is extension, not confirmation.
    if f["chg_7d"] <= 0:
        trend = 0.0
    elif f["chg_7d"] <= 150:
        trend = 25 * _clamp(f["chg_7d"] / 50)
    else:
        trend = max(5.0, 25 - (f["chg_7d"] - 150) / 30)
    signal_parts.append((trend, f"7d trend {f['chg_7d']:+.1f}%"
        + (" confirms the move is not a single candle" if f["chg_7d"] <= 150
           else " — too vertical to count as confirmation")))

    risk_parts.append((30 * _clamp(abs(f["chg_h24"]) / 120),
        f"24h move {f['chg_h24']:+.0f}%"
        + (" — vertical; late buyers fund early exits"
           if abs(f["chg_h24"]) > 100 else "")))
    risk_parts.append((25 * _clamp((f["vol_mcap"] - 0.8) / 2.2),
        f"volume/market-cap {f['vol_mcap']:.2f}"
        + (" — churn this high usually means distribution or wash flow"
           if f["vol_mcap"] > 1 else "")))
    risk_parts.append((25 * _clamp(1 - math.log10(f["mcap"] + 1) / 7),
        f"market cap {money(f['mcap'])}"
        + (" — thin book, exits are expensive" if f["mcap"] < 5e6 else "")))
    # Extension: 7d move and distance above the 7d median price (sparkline).
    # Take the worse of the two; both are reported when available.
    ext = f.get("ext_vs_median")
    ext_pts = 20 * _clamp(f["chg_7d"] / 150) if f["chg_7d"] > 0 else 0.0
    if ext is not None and ext > 0:
        ext_pts = max(ext_pts, 20 * _clamp(ext / 1.0))
    ath = f["ath_change"]
    ath_note = ""
    if -99 < ath <= -10:
        ath_note = f", {abs(ath):.0f}% below ATH"
    elif -10 < ath < 0:
        ath_note = f", near ATH ({ath:.0f}%) — overhead resistance is close"
    ext_note = (f", {ext:+.0%} vs its 7d median price"
                if ext is not None else "")
    risk_parts.append((ext_pts,
        f"7d move {f['chg_7d']:+.0f}%{ext_note}{ath_note}"))

    signal = round(sum(p for p, _ in signal_parts))
    risk = round(sum(p for p, _ in risk_parts))

    notes = []
    # Volume without price confirmation is distribution until proven
    # otherwise: cap signal below the flag bar.
    if f["chg_h1"] <= 0 and f["chg_h24"] <= 0 and signal >= 55:
        signal = 54
        notes.append("volume anomaly without price confirmation "
                     "(1h and 24h both red) — signal capped below the flag bar")
    # Vertical extension never earns a clean WATCH.
    cap = None
    # Heavy churn into a falling price is distribution, not accumulation:
    # volume above the whole market cap with 24h down >5% caps at CAUTION
    # even if the last hour bounced (live check 2026-12-15 flagged a
    # -9%/24h, 2.67x churn coin as a clean WATCH).
    if f["vol_mcap"] > 1 and f["chg_h24"] <= -5:
        cap = "CAUTION"
        if signal >= 55 and risk < 55:
            notes.append("distribution cap: volume/market-cap above 1 "
                         "with 24h price down — verdict held at CAUTION")
    if f["chg_7d"] > 300 or (ext is not None and ext > 2.0):
        cap = "CAUTION"
        if signal >= 55 and risk < 55:
            notes.append("extension cap: move is already vertical "
                     "(7d > +300% or > +200% above 7d median) — "
                     "verdict held at CAUTION")
    return {
        "signal": signal, "risk": risk,
        "verdict": _verdict(signal, risk, cap),
        "signal_evidence": [t for p, t in signal_parts if p >= 3],
        "risk_evidence": [t for p, t in risk_parts if p >= 3] + notes,
        "features": f, "kind": "coin",
    }


def corroborate(coins, pools, same_capture=True):
    """Cross-layer check: same token flagged by both data sources.

    CoinGecko's markets list and its onchain pool feed are independent
    pipelines; when both flag the same symbol, that is stronger evidence
    than either alone — and when the coin layer sees vertical extension
    the pool payload cannot see, the pool verdict inherits the caution.

    Only valid when both layers describe the same moment. When one layer
    is live and the other fell back to the bundled sample, the two can
    flatly contradict each other (2026-12-15: live coin layer had PUNCH
    -30%/24h while the sample pool still showed +30%), so a match is
    noted as stale and never counted as corroboration or inherited risk.
    """
    by_symbol = {}
    for c in coins:
        sym = c["features"].get("symbol")
        if sym:
            by_symbol.setdefault(sym, c)
    for p in pools:
        coin = by_symbol.get(p["features"].get("base_symbol", ""))
        if not coin:
            continue
        p["coin_match"] = coin["features"]["name"]
        coin.setdefault("pool_match", p["features"]["name"])
        if not same_capture:
            if coin["verdict"] in ("WATCH", "CAUTION") and \
                    p["verdict"] in ("WATCH", "CAUTION"):
                note = ("cross-layer match exists, but the two layers are "
                        "from different captures (see Data line) — not "
                        "counted as corroboration")
                p["signal_evidence"].append(note)
                coin["signal_evidence"].append(note)
            continue
        cf = coin["features"]
        ext = cf.get("ext_vs_median")
        if cf["chg_7d"] > 300 or (ext is not None and ext > 2.0):
            if p["verdict"] == "WATCH":
                p["verdict"] = "CAUTION"
            p["risk_evidence"].append(
                f"cross-layer: coin layer sees 7d {cf['chg_7d']:+.0f}% "
                "extension the pool payload cannot — verdict held at CAUTION")
        if coin["verdict"] in ("WATCH", "CAUTION") and \
                p["verdict"] in ("WATCH", "CAUTION"):
            p["corroborated"] = coin["corroborated"] = True
            p["signal_evidence"].append(
                f"cross-layer: also flagged in the coin layer "
                f"({coin['verdict']}, signal {coin['signal']}) — "
                "two CoinGecko pipelines, same move")
            coin["signal_evidence"].append(
                f"cross-layer: its DEX pool is also flagged "
                f"({p['verdict']}, signal {p['signal']}) — "
                "two CoinGecko pipelines, same move")


# ------------------------------------------------------- run-to-run memory

def load_state(out_dir):
    path = os.path.join(out_dir, "state.json")
    try:
        with open(path) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def save_state(out_dir, coins, pools, sources):
    state = {
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "sources": sources,
        "verdicts": {s["features"]["name"]: s["verdict"]
                     for s in coins + pools},
    }
    with open(os.path.join(out_dir, "state.json"), "w") as fh:
        json.dump(state, fh, indent=1)


def diff_changes(prev, coins, pools):
    """Flag-level changes vs the previous run; None on first run."""
    if not prev or "verdicts" not in prev:
        return None
    old = prev["verdicts"]
    new = {s["features"]["name"]: s["verdict"] for s in coins + pools}
    flagged = ("WATCH", "CAUTION", "AVOID")
    changes = []
    for name, verdict in new.items():
        before = old.get(name)
        if verdict in flagged and before not in flagged:
            changes.append(f"new flag: {name} → {verdict}")
        elif verdict in flagged and before in flagged and before != verdict:
            changes.append(f"verdict change: {name} {before} → {verdict}")
    for name, verdict in old.items():
        if verdict in flagged and new.get(name) not in flagged:
            changes.append(f"flag cleared: {name} (was {verdict})")
    return {"since": prev.get("ts", "previous run"),
            "prev_sources": prev.get("sources", ""), "changes": changes}


# ------------------------------------------------------------------ outputs

UNVERIFIED = [
    "holder concentration (top-10 wallets) — not in the free-tier pool payload",
    "mint / freeze authority status of the base token",
    "whether volume is wash trading — turnover is a smell test, not proof",
    "team, roadmap and social claims — the agent reads market data only",
    "whether liquidity is locked or can be pulled by the deployer",
]


def money(x):
    if x >= 1e9:
        return f"${x/1e9:.2f}B"
    if x >= 1e6:
        return f"${x/1e6:.2f}M"
    if x >= 1e3:
        return f"${x/1e3:.1f}K"
    return f"${x:.2f}"


def _brief_section(lines, title, items, empty_msg):
    lines += ["", f"## {title} ({len(items)})"]
    if not items:
        lines.append(empty_msg)
    for s in items:
        f = s["features"]
        mark = " ⇄ both layers" if s.get("corroborated") else ""
        lines.append(
            f"\n### {f['name']} — {s['verdict']}{mark} "
            f"(signal {s['signal']}/100, risk {s['risk']}/100)"
        )
        for ev in s["signal_evidence"]:
            lines.append(f"- {ev}")
        for ev in s["risk_evidence"]:
            lines.append(f"- risk: {ev}")
        if f.get("address"):
            lines.append(f"- pool: `{f['address']}`")


def build_brief(coins, pools, baseline, sources, top, changes=None,
                excluded=0, mixed_capture=False, pools_stale=False,
                markets_stale=False):
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    counts = {v: sum(1 for s in coins + pools if s["verdict"] == v)
              for v in ("WATCH", "CAUTION", "AVOID")}
    lines = [
        f"# Long-Tail Radar brief — {now}",
        "",
        f"**Verdicts: {counts['WATCH']} WATCH · {counts['CAUTION']} CAUTION · "
        f"{counts['AVOID']} AVOID** across {len(coins) + len(pools)} candidates.",
        "",
        f"Scanned {len(coins)} Solana-ecosystem coins (layer 1, keyless) and "
        f"{len(pools)} Solana DEX pools (layer 2, onchain)"
        + (f"; {excluded} stables / wrapped / bridged / tokenized "
           "securities excluded." if excluded else "."),
        f"Data: {sources}.",
    ]
    if mixed_capture:
        lines.append(
            "⚠️ Mixed capture: the two layers are from different moments "
            "(one live, one fallback), so cross-layer matches are noted "
            "but not counted as corroboration.")
    if baseline:
        lines.append(
            f"Category baseline ({baseline['coins']} coins, exclusions applied): "
            f"median 24h move {baseline['median_chg24']:+.2f}%, "
            f"{baseline['advancers']} advancers vs {baseline['decliners']} decliners, "
            f"median volume/market-cap {baseline['median_vol_mcap']:.3f}."
        )
    if changes:
        lines += ["", f"## Changes since last run ({changes['since']})"]
        if changes["changes"]:
            lines += [f"- {c}" for c in changes["changes"]]
        else:
            lines.append("- No flag changes. The long tail is quiet, "
                         "or the same names still deserve attention.")
    for title, items, empty in (
        ("Watch list — ecosystem coins"
         + (" (sample capture, not live)" if markets_stale else ""),
         [s for s in coins if s["verdict"] in ("WATCH", "CAUTION")],
         "Nothing clears the signal bar right now. That is a valid answer."),
        ("Watch list — DEX pools"
         + (" (sample capture, not live)" if pools_stale else ""),
         [s for s in pools if s["verdict"] in ("WATCH", "CAUTION")],
         "No pool clears the signal bar right now."),
        ("Avoid list",
         [s for s in coins + pools if s["verdict"] == "AVOID"],
         "Nothing trips the risk ceiling right now."),
    ):
        _brief_section(lines, title, items[:top], empty)
        if len(items) > top:
            lines.append(f"\n(+{len(items) - top} more flagged beyond "
                         f"--top {top}; full list in --json / dashboard)")
    lines += ["", "## What this agent could not verify"]
    lines += [f"- {u}" for u in UNVERIFIED]
    lines += [
        "",
        "Scores are deterministic rules over CoinGecko data, not predictions. "
        "This brief is research tooling, not financial advice.",
    ]
    return "\n".join(lines)


def build_dashboard(coins, pools, baseline, sources, changes=None):
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    badge = {"WATCH": "#2ea043", "CAUTION": "#d29922",
             "AVOID": "#f85149", "NOISE": "#8b949e"}
    counts = {v: sum(1 for s in coins + pools if s["verdict"] == v)
              for v in ("WATCH", "CAUTION", "AVOID")}
    summary = "".join(
        f'<span class="pill" style="border-color:{badge[v]}">'
        f'<b style="color:{badge[v]}">{counts[v]}</b> {v}</span>'
        for v in ("WATCH", "CAUTION", "AVOID"))
    summary += (f'<span class="pill">{len(coins) + len(pools)} candidates '
                f'scanned</span>')
    # Cards are the flagged names only — a NOISE coin must never headline
    # the dashboard just because few names cleared the bar.
    combined = sorted(
        [s for s in coins + pools
         if s["verdict"] in ("WATCH", "CAUTION", "AVOID")],
        key=lambda s: s["signal"] - s["risk"], reverse=True)
    cards = []
    if not combined:
        cards.append('<div class="card">Nothing clears the signal bar '
                     'right now. That is a valid answer.</div>')
    for s in combined[:6]:
        f = s["features"]
        ev = "".join(f"<li>{html.escape(e)}</li>" for e in s["signal_evidence"][:3])
        if s["risk_evidence"]:
            ev += (f'<li class="risk">risk: '
                   f'{html.escape(s["risk_evidence"][0])}</li>')
        corr = ('<span class="badge" style="background:#1f6feb">⇄ both layers</span>'
                if s.get("corroborated") else "")
        if s.get("kind") == "coin":
            meta = (f"cap {money(f['mcap'])} · vol/cap {f['vol_mcap']:.2f} · "
                    f"1h {f['chg_h1']:+.1f}% · 24h {f['chg_h24']:+.1f}%")
        else:
            meta = (f"liq {money(f['reserve_usd'])} · FDV {money(f['fdv_usd'])} · "
                    f"1h {f['chg_h1']:+.1f}% · 24h {f['chg_h24']:+.1f}%")
        cards.append(f"""
        <div class="card">
          <div class="card-head"><span class="name">{html.escape(f['name'])}</span>
          <span>{corr} <span class="badge" style="background:{badge[s['verdict']]}">{s['verdict']}</span></span></div>
          <div class="scores">signal <b>{s['signal']}</b>/100 · risk <b>{s['risk']}</b>/100</div>
          <div class="bar"><div style="width:{s['signal']}%;background:#2ea043"></div></div>
          <div class="bar"><div style="width:{s['risk']}%;background:#f85149"></div></div>
          <ul>{ev}</ul>
          <div class="meta">{meta}</div>
        </div>""")
    coin_rows = []
    for s in coins[:25]:
        f = s["features"]
        coin_rows.append(
            f"<tr><td>{html.escape(f['name'])}</td>"
            f"<td><span class='badge' style='background:{badge[s['verdict']]}'>"
            f"{s['verdict']}</span></td>"
            f"<td>{s['signal']}</td><td>{s['risk']}</td>"
            f"<td>{money(f['mcap'])}</td><td>{f['vol_mcap']:.2f}</td>"
            f"<td>{f['chg_h1']:+.1f}%</td><td>{f['chg_h24']:+.1f}%</td>"
            f"<td>{f['chg_7d']:+.1f}%</td></tr>"
        )
    rows = []
    for s in pools:
        f = s["features"]
        rows.append(
            f"<tr><td>{html.escape(f['name'])}</td>"
            f"<td><span class='badge' style='background:{badge[s['verdict']]}'>"
            f"{s['verdict']}</span></td>"
            f"<td>{s['signal']}</td><td>{s['risk']}</td>"
            f"<td>{f['vol_accel']:.1f}x</td><td>{f['buy_pressure']:.0%}</td>"
            f"<td>{f['unique_traders_h1']}</td>"
            f"<td>{money(f['reserve_usd'])}</td>"
            f"<td>{f['liq_ratio']:.1%}</td>"
            f"<td>{f['chg_h1']:+.1f}%</td><td>{f['chg_h24']:+.1f}%</td></tr>"
        )
    base = ""
    if baseline:
        base = (f"Solana ecosystem baseline ({baseline['coins']} coins, exclusions applied): "
                f"median 24h {baseline['median_chg24']:+.2f}% · "
                f"{baseline['advancers']} up / {baseline['decliners']} down")
    unverified = "".join(f"<li>{html.escape(u)}</li>" for u in UNVERIFIED)
    changes_html = ""
    if changes:
        items = "".join(f"<li>{html.escape(c)}</li>"
                        for c in changes["changes"]) or \
            "<li>No flag changes since the last run.</li>"
        changes_html = (f'<h2 style="font-size:17px;margin-top:28px">'
                        f'Changes since last run ({html.escape(changes["since"])})</h2>'
                        f'<ul class="changes">{items}</ul>')
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Long-Tail Radar — Solana long-tail anomaly agent</title>
<style>
body{{background:#0d1117;color:#e6edf3;font-family:-apple-system,Segoe UI,Roboto,sans-serif;
margin:0;padding:24px;max-width:1100px;margin-inline:auto}}
h1{{font-size:26px;margin:0 0 4px}} .sub{{color:#8b949e;margin-bottom:20px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:14px}}
.card{{background:#161b22;border:1px solid #30363d;border-radius:10px;padding:14px}}
.card-head{{display:flex;justify-content:space-between;align-items:center}}
.name{{font-weight:700}} .badge{{color:#fff;font-size:11px;font-weight:700;
padding:2px 8px;border-radius:20px}}
.scores{{color:#8b949e;font-size:13px;margin:8px 0 4px}}
.bar{{height:6px;background:#21262d;border-radius:3px;margin:3px 0;overflow:hidden}}
.bar div{{height:100%}} ul{{margin:8px 0;padding-left:18px;font-size:13px;color:#c9d1d9}}
.meta{{font-size:12px;color:#8b949e}}
.pills{{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:18px}}
.pill{{border:1px solid #30363d;border-radius:20px;padding:3px 12px;font-size:13px;color:#c9d1d9}}
li.risk{{color:#f0883e}} ul.changes{{font-size:14px;color:#c9d1d9;line-height:1.6}}
table{{width:100%;border-collapse:collapse;margin-top:24px;font-size:13px}}
th,td{{text-align:right;padding:6px 8px;border-bottom:1px solid #21262d}}
th:first-child,td:first-child{{text-align:left}} th{{color:#8b949e}}
footer{{color:#8b949e;font-size:13px;margin-top:28px;line-height:1.5}}
</style></head><body>
<h1>📡 Long-Tail Radar</h1>
<div class="sub">Solana long-tail anomaly agent · {now} · data: {html.escape(sources)}<br>{html.escape(base)}</div>
<div class="pills">{summary}</div>
<div class="grid">{''.join(cards)}</div>
{changes_html}
<h2 style="font-size:17px;margin-top:28px">Layer 1 — ecosystem coins (top 25 by signal − risk)</h2>
<table><tr><th>Coin</th><th>Verdict</th><th>Signal</th><th>Risk</th><th>Market cap</th>
<th>Vol/cap</th><th>1h</th><th>24h</th><th>7d</th></tr>
{''.join(coin_rows)}</table>
<h2 style="font-size:17px;margin-top:28px">Layer 2 — DEX pools</h2>
<table><tr><th>Pool</th><th>Verdict</th><th>Signal</th><th>Risk</th><th>Vol accel</th>
<th>Buy %</th><th>Traders 1h</th><th>Liquidity</th><th>Liq/FDV</th><th>1h</th><th>24h</th></tr>
{''.join(rows)}</table>
<footer><b>What this agent could not verify:</b><ul>{unverified}</ul>
Scores are deterministic rules over CoinGecko data, not predictions.
Research tooling, not financial advice. Built during the CoinGecko × Superteam
Long Tail hackathon (AI Agents track).</footer>
</body></html>"""


# ---------------------------------------------------------------------- main

def main():
    ap = argparse.ArgumentParser(description="Long-Tail Radar")
    ap.add_argument("--offline", action="store_true",
                    help="use bundled sample data instead of the live API")
    ap.add_argument("--top", type=int, default=5, help="watch/avoid list size")
    ap.add_argument("--out", default=os.path.join(HERE, "output"),
                    help="directory for brief.md and dashboard.html")
    ap.add_argument("--json", action="store_true", help="print JSON instead of brief")
    args = ap.parse_args()

    pools_data, pools_src = fetch("trending_pools", POOLS_URL, args.offline)
    try:
        new_data, new_src = fetch("new_pools", NEW_POOLS_URL, args.offline)
    except RuntimeError:
        new_data, new_src = {"data": []}, "unavailable"
    markets_data, markets_src = fetch("markets", MARKETS_URL, args.offline)
    sources = f"pools: {pools_src} + {new_src}; markets: {markets_src}"

    # merge trending + freshly created pools, dedupe by address
    merged, seen = [], set()
    for pool in pools_data.get("data", []) + new_data.get("data", []):
        addr = pool.get("attributes", {}).get("address")
        if addr and addr not in seen:
            seen.add(addr)
            merged.append(pool)

    now = datetime.now(timezone.utc)
    baseline = category_baseline(markets_data)

    coins, excluded = [], 0
    for m in markets_data:
        if is_excluded(m) or not m.get("market_cap"):
            excluded += 1
            continue
        coins.append(score_coin(coin_features(m), baseline))
    coins.sort(key=lambda s: (s["signal"] - s["risk"]), reverse=True)

    pools = []
    for pool in merged:
        feats = pool_features(pool, now)
        result = score(feats)
        result["features"] = feats
        result["kind"] = "pool"
        pools.append(result)
    pools.sort(key=lambda s: (s["signal"] - s["risk"]), reverse=True)
    # Corroboration is only meaningful within one capture moment: both
    # layers live, or both from the bundled sample (offline demo).
    def _capture_class(src):
        if src.startswith("live"):
            return "live"
        if src.startswith("bundled sample"):
            return "sample"
        return "cache"
    same_capture = _capture_class(pools_src) == _capture_class(markets_src) \
        and _capture_class(pools_src) in ("live", "sample")
    corroborate(coins, pools, same_capture=same_capture)
    # corroboration can change verdicts; keep ordering honest
    coins.sort(key=lambda s: (s["signal"] - s["risk"]), reverse=True)
    pools.sort(key=lambda s: (s["signal"] - s["risk"]), reverse=True)

    os.makedirs(args.out, exist_ok=True)
    changes = diff_changes(load_state(args.out), coins, pools)
    brief = build_brief(
        coins, pools, baseline, sources, args.top, changes,
        excluded=excluded, mixed_capture=not same_capture,
        pools_stale=_capture_class(pools_src) != "live",
        markets_stale=_capture_class(markets_src) != "live")
    with open(os.path.join(args.out, "brief.md"), "w") as fh:
        fh.write(brief + "\n")
    with open(os.path.join(args.out, "dashboard.html"), "w") as fh:
        fh.write(build_dashboard(coins, pools, baseline, sources, changes))
    save_state(args.out, coins, pools, sources)

    if args.json:
        print(json.dumps({"sources": sources, "baseline": baseline,
                          "changes": changes,
                          "coins": coins, "pools": pools},
                         indent=2, default=str))
    else:
        print(brief)
        print(f"\n[radar] wrote {args.out}/brief.md and {args.out}/dashboard.html")


if __name__ == "__main__":
    main()
