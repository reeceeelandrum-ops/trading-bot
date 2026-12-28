"""Is the momentum pick better than luck? Live rule vs random 15-stock picks from the same universe.

Every portfolio uses the live engine (equal weight, yearly, re-weight only when >25% off target,
next-open fills, 0.05% slippage). Random picks: N_RANDOM portfolios, a fresh random 15 each December.
Also two rules from the 2026-12-27 research sweep, defined before running and tested on all 12 anchor
months because the anchor alone moves yearly results by 3-4 pts (2026-12-12 lesson):
  - Risk-adjusted 12-1 momentum: (return from 252 to 21 days ago) / st.dev. of daily returns over it.
  - Low-vol then momentum: drop the 7 most volatile (756 days), rank the rest by 12-1 return.
All use today's universe, so absolute returns carry survivorship bias; the comparison is what matters.

    .venv/bin/python backtest_randompick.py
"""
import numpy as np
import pandas as pd

import backtest as bt
from bot import load_config

SLOTS, N_RANDOM = 15, 1000


def run(o, c, choose, anchor, start, slip=bt.SLIP):
    """o, c: price arrays; choose(i) -> column indexes to hold, using rows < i only."""
    days, (o, c) = c.index, (o.values, c.values)
    cash, q, curve = bt.CASH, np.zeros(c.shape[1]), []
    for i in range(start, len(days)):
        new_month = i == start or days[i].month != days[i - 1].month
        if new_month and (i == start or days[i].month == anchor):
            want = np.zeros(len(q), bool); want[choose(i)] = True
            out = (q > 0) & ~want
            cash += (q[out] * o[i][out]).sum() * (1 - slip); q[out] = 0
            target = (cash + (q * o[i]).sum()) / want.sum()
            diff = np.where(want, target - q * o[i], 0.0)
            diff[(np.abs(diff) <= target * 0.25) & (q > 0)] = 0
            q = q + diff / o[i]; cash -= diff.sum() + np.abs(diff).sum() * slip
        curve.append(cash + (q * c[i]).sum())
    return pd.Series(curve, index=days[start:])


def per_year(eq):
    return ((eq.iloc[-1] / eq.iloc[0]) ** (252 / (len(eq) - 1)) - 1) * 100


def main():
    uni = load_config()["universe"]
    bt.START = "2012-06-01"
    o, c = bt.download(uni + ["SPY"])
    spy, o, c = c["SPY"], o[uni], c[uni]
    r = c.pct_change()
    mom6 = (c / c.shift(126) - 1).shift(1).values
    m121 = (c.shift(21) / c.shift(252) - 1).shift(1)
    risk = (m121 / r.shift(21).rolling(231).std().shift(1)).values
    lowvol = m121.where(r.rolling(756, min_periods=250).std().shift(1).rank(axis=1, ascending=False) > 7).values

    def top(score):
        return lambda i: [k for k in np.argsort(-np.nan_to_num(score[i], nan=-9e9))[:SLOTS] if not np.isnan(score[i][k])]

    for first in ["2016-01-01", "2019-01-01"]:
        s = int(np.argmax(c.index >= first))
        base = spy.iloc[s:]
        print(f"\nFrom {c.index[s].date()} to {c.index[-1].date()}   SPY {per_year(base):+.1f}%/yr"
              f"   all {len(uni)} equal {per_year(run(o, c, lambda i: range(len(uni)), 12, s)):+.1f}%/yr")
        rows = {}
        for name, sc in [("6-month momentum (live)", mom6), ("Risk-adjusted 12-1", risk), ("Low-vol then 12-1", lowvol)]:
            eqs = {a: run(o, c, top(sc), a, s) for a in range(1, 13)}
            y = pd.Series({a: per_year(e) for a, e in eqs.items()})
            dd = (eqs[12] / eqs[12].cummax() - 1).min() * 100
            rows[name] = [y[12], dd, y.mean(), y.min(), y.max()]
        print(pd.DataFrame(rows, index=["Dec anchor", "worst drop", "avg 12 anchors", "min", "max"]).T.round(1).to_string())
        rng = np.random.default_rng(0)
        rnd = np.array([per_year(run(o, c, lambda i: rng.choice(len(uni), SLOTS, replace=False), 12, s)) for _ in range(N_RANDOM)])
        live = rows["6-month momentum (live)"]
        print(f"Random 15: median {np.median(rnd):+.1f}, 5-95% {np.percentile(rnd, 5):+.1f} to {np.percentile(rnd, 95):+.1f}; "
              f"live Dec beats {np.mean(rnd < live[0]):.0%}, live 12-anchor average beats {np.mean(rnd < live[2]):.0%}")


if __name__ == "__main__":
    main()
