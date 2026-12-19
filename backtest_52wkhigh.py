"""52-week-high momentum: does nearness to the 52-week high improve the bot's momentum ranking?

Queue idea "Skip stocks near their 52-week high vs not" (weekly routine 2026-12-19).
Evidence: George & Hwang (J. Finance 2004): nearness to the 52-week high (price / 52-week high)
predicts returns better than past returns, all NYSE/AMEX/Nasdaq 1963-2001. Later work is mixed:
Lobao & Fernandes (2017) positive 1980-2000 but negative 2001-2014; Blau, Griffith, Whitby &
Woodward (J. Behavioral Finance 2025) find stocks far below their high revert back toward it
next month (the opposite tilt). So both directions are tested.

Same engine as backtest_rebalfreq.py: live universe, next-open fills, 0.05% slippage, equal
weight, re-weight a holding only when >25% off target, signals from completed closes only.
Live setup: top 15 by 126-day return, rebalanced each December. 52-week high uses the highest
CLOSE of the last 252 completed days (intraday highs aren't in the cached data).

Variants (each one counts as a trial):
  52wk    rank on price / 52-week high only (George & Hwang)
  blend   average of the momentum rank and the 52-week-high rank
  near K  shortlist the top K by momentum, keep the N nearest their 52-week high
  far K   shortlist the top K by momentum, keep the N farthest below it (anchor reversion)
Run for top 15 yearly (live) and top 10 monthly (the pre-December setup), 2016+ and 2019+.

    .venv/bin/python backtest_52wkhigh.py
"""
import numpy as np
import pandas as pd

import backtest as bt
from backtest_rebalfreq import measure
from bot import load_config


def scores(closes, lookback=126):
    """Signals known before each day's open: momentum and nearness to the 52-week closing high."""
    mom = (closes / closes.shift(lookback) - 1).shift(1)
    near = (closes / closes.rolling(252, min_periods=252).max()).shift(1)
    return mom, near


def pick(mom_row, near_row, slots, method, shortlist=None):
    ok = mom_row.dropna().index.intersection(near_row.dropna().index)
    m, h = mom_row[ok], near_row[ok]
    if method == "mom":
        return list(m.sort_values(ascending=False).index[:slots])
    if method == "52wk":
        return list(h.sort_values(ascending=False).index[:slots])
    if method == "blend":
        r = (m.rank(ascending=False) + h.rank(ascending=False)) / 2
        return list(r.sort_values(kind="stable").index[:slots])
    short = m.sort_values(ascending=False).index[:shortlist]
    keep = h[short].sort_values(ascending=(method == "far"))
    return list(keep.index[:slots])


def run(opens, closes, slots, method="mom", shortlist=None, every_months=12, anchor_month=12, log=None):
    mom, near = scores(closes)
    cash, held, trades = bt.CASH, {}, 0
    curve, last_m = [], None
    days = closes.index[253:]
    for day in days:
        due = day.month != last_m and ((day.month - anchor_month) % every_months == 0 or not held)
        last_m = day.month
        if due:
            o = opens.loc[day]
            chosen = [s for s in pick(mom.loc[day], near.loc[day], slots, method, shortlist) if not np.isnan(o[s])]
            if log is not None:
                log.append((day, chosen))
            for s in list(held):
                if s not in chosen:
                    cash += held.pop(s) * o[s] * (1 - bt.SLIP); trades += 1
            value = cash + sum(q * o[k] for k, q in held.items())
            target = value / len(chosen)
            for s in chosen:
                diff = target - held.get(s, 0) * o[s]
                if abs(diff) > target * 0.25 or s not in held:
                    held[s] = held.get(s, 0) + diff / o[s]
                    cash -= diff + abs(diff) * bt.SLIP; trades += 1
        curve.append(cash + sum(q * closes.loc[day, k] for k, q in held.items()))
    return pd.Series(curve, index=days), trades


SETUPS = [
    ("Top 15 yearly: momentum (live)", 15, 12, "mom", None),
    ("Top 15 yearly: 52-week high only", 15, 12, "52wk", None),
    ("Top 15 yearly: blend mom + 52wk", 15, 12, "blend", None),
    ("Top 15 yearly: top 18 mom, 15 nearest high", 15, 12, "near", 18),
    ("Top 15 yearly: top 20 mom, 15 nearest high", 15, 12, "near", 20),
    ("Top 15 yearly: top 22 mom, 15 nearest high", 15, 12, "near", 22),
    ("Top 15 yearly: top 18 mom, 15 farthest below", 15, 12, "far", 18),
    ("Top 15 yearly: top 20 mom, 15 farthest below", 15, 12, "far", 20),
    ("Top 15 yearly: top 22 mom, 15 farthest below", 15, 12, "far", 22),
    ("Top 10 monthly: momentum", 10, 1, "mom", None),
    ("Top 10 monthly: 52-week high only", 10, 1, "52wk", None),
    ("Top 10 monthly: blend mom + 52wk", 10, 1, "blend", None),
    ("Top 10 monthly: top 14 mom, 10 nearest high", 10, 1, "near", 14),
    ("Top 10 monthly: top 14 mom, 10 farthest below", 10, 1, "far", 14),
]


def main():
    uni = load_config()["universe"]
    rows, spread = [], []
    for start in ["2016-01-01", "2019-01-01"]:
        bt.START = start
        o, c = bt.download(uni + ["SPY"])
        o, c = o[uni + ["SPY"]], c[uni + ["SPY"]]
        for name, slots, every, method, short in SETUPS:
            eq, tr = run(o[uni], c[uni], slots, method, short, every_months=every)
            s = bt.stats(name, measure(eq, c), tr, None); s["From"] = start[:4]
            rows.append(s)
        spy = c["SPY"].reindex(eq.index)
        s = bt.stats("Buy and hold SPY", measure(spy, c), 1, None); s["From"] = start[:4]
        rows.append(s)
        # timing luck: every anchor month for the yearly top-15 variants
        for method, short in [("mom", None), ("52wk", None), ("blend", None), ("near", 20), ("far", 18), ("far", 20), ("far", 22)]:
            res = []
            for a in range(1, 13):
                eq, tr = run(o[uni], c[uni], 15, method, short, every_months=12, anchor_month=a)
                e = measure(eq, c)
                yrs = (e.index[-1] - e.index[0]).days / 365.25
                res.append(((e.iloc[-1] / e.iloc[0]) ** (1 / yrs) - 1) * 100)
            spread.append({"From": start[:4], "Variant": f"{method}{short or ''}",
                           "CAGR min": f"{min(res):+.1f}%", "median": f"{np.median(res):+.1f}%",
                           "max": f"{max(res):+.1f}%"})
    print(pd.DataFrame(rows)[["From", "Strategy", "Per year", "Worst drop", "Return/risk", "Trades"]].to_string(index=False))
    print()
    print(pd.DataFrame(spread).to_string(index=False))


if __name__ == "__main__":
    main()
