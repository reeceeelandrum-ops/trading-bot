"""Crypto budget: $1,000 (live) vs $2,500 vs $5,000 per coin, judged on the WHOLE account.

Queue idea "Crypto budget" (weekly routine 2026-12-26). Evidence is mostly from firms that sell
crypto products (CoinShares, WisdomTree 2026: a 1-5% bitcoin sleeve raised Sharpe with a slightly
deeper worst drop); peer-reviewed work is cooler (Schmitz & Hoffmann 2020: crypto plays no
significant role in most optimal portfolios 2014-2019). None of them tests this bot's rule.

One account, stepped through every calendar day (crypto trades at weekends):
  Stocks: top 15 by 126-day return, rebalanced each December (backtest_rebalfreq.py rules), sized
          from equity minus the crypto budget, like bot.stock_dollars. Whole shares; buys never exceed cash.
  Crypto: BTC and ETH daily SMA short/long with a +/-1% buffer, signal from the last completed UTC
          close, fill at the next UTC open. A buy spends the budget; no top-ups or trims; skipped if
          cash is short, like bot.plan_crypto. Costs: 0.05% slippage + Alpaca's 0.25% taker fee.
Two sizings: fixed dollars (what config.json does; shrinks as a share when the account grows) and a
fixed share of equity at each buy (1% / 2.5% / 5%, i.e. the same budgets on a $100k account).
The live rule doesn't hold cash back for crypto: stocks inside the 80-125% band aren't trimmed, so the
cash is often gone and the coin buy is skipped ("coin-days short of cash"). "funded" variants set the
budget aside each December (selling stock pro rata if needed), which isolates the effect of size.
Robustness: a post-boom period (2022+), neighbouring crypto averages, and every rebalance month.
Curves are sampled on stock trading days; crypto is valued at the UTC close (a few hours later).
Not replayed: news sells and earnings waits. BTC and ETH were chosen knowing they survived.

    .venv/bin/python backtest_cryptobudget.py
"""
import numpy as np
import pandas as pd

import backtest as bt
from bot import load_config

COINS = ["BTC-USD", "ETH-USD"]
FEE = 0.0025 + bt.SLIP
PERIODS = [("2016+", "2016-01-01"), ("2019+", "2019-01-01"), ("2022+", "2021-01-01")]  # first year is warm-up


def crypto_gaps(cc, short, long):
    """Trend gap in %, known before each UTC open (last completed close)."""
    s, l = cc.rolling(short).mean(), cc.rolling(long).mean()
    return ((s - l) / l * 100).shift(1)


def run(so, sc, co, cc, budget, scaled=False, short=20, long=50, buffer=1.0, slots=15, anchor_month=12, lookback=126, funded=False):
    """budget: dollars per coin, or a fraction of equity when scaled. Returns (curve, stock trades, crypto trades, coin-days short of cash)."""
    mom = (sc / sc.shift(lookback) - 1).shift(1).to_numpy()
    days = sc.index[lookback + 1:]
    row = {d: i for i, d in enumerate(sc.index)}
    crow = {d: i for i, d in enumerate(cc.index)}
    O, C, CO, CC = (x.to_numpy() for x in (so, sc, co, cc))
    G = crypto_gaps(cc, short, long).to_numpy()
    cash, q, cq = bt.CASH, np.zeros(sc.shape[1]), np.zeros(cc.shape[1])
    curve, st, ct, short_days, last_m, last_px = [], 0, 0, 0, None, np.zeros(sc.shape[1])
    first = set(days)
    for day in pd.date_range(days[0], days[-1]):
        j = crow.get(day)
        due, i = False, row.get(day) if day in first else None
        if i is not None:
            due = day.month != last_m and (day.month == anchor_month or not q.any())
            last_m = day.month
            last_px = O[i]
        cpx = np.nan_to_num(CO[j]) if j is not None else np.zeros(len(cq))

        def equity():
            return cash + q @ last_px + cq @ cpx
        if j is not None and budget:
            for k in range(len(cq)):  # sells first
                if cq[k] and G[j, k] < -buffer:
                    cash += cq[k] * cpx[k] * (1 - FEE); cq[k] = 0; ct += 1
        if due:
            per_coin = budget * equity() if scaled else budget
            n = int(np.sum(cpx > 0)) if budget else 0
            order = [k for k in np.argsort(-np.nan_to_num(mom[i], nan=-9)) if not np.isnan(mom[i, k])][:slots]
            for k in np.flatnonzero(q):
                if k not in order:
                    cash += q[k] * O[i, k] * (1 - bt.SLIP); q[k] = 0; st += 1
            target = (equity() - n * per_coin) / len(order)
            for k in order:  # trims first, whole shares, same 125% / 80% bands as bot.plan_stocks
                if q[k] * O[i, k] > target * 1.25:
                    cut = q[k] - target // O[i, k]
                    q[k] -= cut; cash += cut * O[i, k] * (1 - bt.SLIP); st += 1
            reserve = 0.0
            if funded and budget:  # hold back cash for coins not owned yet, selling stock pro rata if needed
                reserve = per_coin * int(np.sum((cpx > 0) & (cq == 0)))
                gap, val = reserve - cash, q @ O[i]
                if gap > 0 and val > 0:
                    f = min(1.0, gap / (val * (1 - bt.SLIP)))
                    cash += f * val * (1 - bt.SLIP); q *= 1 - f; st += int(np.sum(q > 0))
            for k in order:
                if q[k] * O[i, k] < target * 0.8:
                    px = O[i, k] * (1 + bt.SLIP)
                    add = min(target // O[i, k] - q[k], max(0, cash - reserve) // px)
                    if add > 0:
                        q[k] += add; cash -= add * px; st += 1
        if j is not None and budget:
            for k in range(len(cq)):
                if not cq[k] and G[j, k] > buffer and cpx[k] > 0:
                    spend = budget * equity() if scaled else budget
                    if funded:
                        spend = min(spend, max(0.0, cash))
                    if cash >= spend > 0:
                        cq[k] = spend * (1 - FEE) / cpx[k]; cash -= spend; ct += 1
                    else:
                        short_days += 1  # wanted a coin, not enough cash (live prints "skipped")
        if i is not None:
            last_px = C[i]
            curve.append(cash + q @ C[i] + (cq @ np.nan_to_num(CC[j]) if j is not None else 0))
    return pd.Series(curve, index=days), st, ct, short_days


def summary(eq, start_day):
    e = eq[eq.index >= start_day]
    r = e.pct_change().dropna()
    yrs = (e.index[-1] - e.index[0]).days / 365.25
    return dict(cagr=((e.iloc[-1] / e.iloc[0]) ** (1 / yrs) - 1) * 100, dd=(e / e.cummax() - 1).min() * 100,
                rr=r.mean() / r.std() * np.sqrt(252), r=r)


def main():
    uni = load_config()["universe"]
    bt.START = "2016-01-01"
    o, c = bt.download(uni + ["SPY"])
    co, cc = bt.download(COINS)
    done = cc.index < pd.Timestamp.now("UTC").tz_localize(None).normalize()  # completed UTC days only
    co, cc = co.loc[done, COINS], cc.loc[done, COINS]
    print(f"{len(uni)} stocks, {c.index[0].date()} to {c.index[-1].date()}; crypto from "
          f"{', '.join(f'{s} {cc[s].first_valid_index().date()}' for s in COINS)}")
    rows, spread, years = [], [], []
    sizes = [("No crypto", 0, False), ("$1,000 per coin (live)", 1000, False), ("$2,500 per coin", 2500, False),
             ("$5,000 per coin", 5000, False), ("1% of equity per coin", .01, True),
             ("2.5% of equity per coin", .025, True), ("5% of equity per coin", .05, True)]
    for label, start in PERIODS:
        so, sc = o.loc[start:, uni], c.loc[start:, uni]
        d0 = sc.index[260]
        co_, cc_ = co.loc[start:], cc.loc[start:]
        base = None

        def add(name, eq, st, ct, short_days=0):
            s = summary(eq, d0)
            d = s["r"] - base["r"] if base else None
            t = d.mean() / d.std() * np.sqrt(len(d)) if d is not None and d.std() > 0 else np.nan
            rows.append({"From": label, "Setup": name, "Per year": f"{s['cagr']:+.2f}%", "Worst drop": f"{s['dd']:.1f}%",
                         "Return/risk": f"{s['rr']:.3f}", "t vs none": "" if np.isnan(t) else f"{t:.2f}",
                         "Stock trades": st, "Crypto trades": ct, "Coin-days short of cash": short_days})
            return s
        for name, b, sca in sizes:
            s = add(name, *run(so, sc, co_, cc_, b, sca))
            base = base or s
        for name, b, sca in sizes[4:]:
            s = add(f"{name}, funded", *run(so, sc, co_, cc_, b, sca, funded=True))
            if b in (.025, .05):
                yr = lambda x: (1 + x["r"]).groupby(x["r"].index.year).prod() * 100
                years.append((yr(s) - yr(base)).rename(f"{label} {b:.1%} funded"))
        for sh, lo in [(10, 40), (30, 60)]:
            for name, b, sca in sizes[4:]:
                add(f"{name}, SMA {sh}/{lo}", *run(so, sc, co_, cc_, b, sca, sh, lo))
        add("Buy and hold SPY", c.loc[start:, "SPY"], 1, 0)
        res = {b: [summary(run(so, sc, co_, cc_, b, True, anchor_month=a)[0], d0) for a in range(1, 13)]
               for b in (0, .01, .025, .05)}
        res.update({f"{b:.1%} funded": [summary(run(so, sc, co_, cc_, b, True, anchor_month=a, funded=True)[0], d0)
                                        for a in range(1, 13)] for b in (.01, .025, .05)})
        for b, v in res.items():
            z = res[0]
            spread.append({"From": label, "Per coin": b if isinstance(b, str) else f"{b:.1%}", "CAGR median": f"{np.median([x['cagr'] for x in v]):+.2f}%",
                           "Return/risk median": f"{np.median([x['rr'] for x in v]):.3f}",
                           "Worst drop median": f"{np.median([x['dd'] for x in v]):.1f}%",
                           "anchors with better return/risk than none": f"{sum(x['rr'] > y['rr'] for x, y in zip(v, z))}/12",
                           "gain vs none, pts/yr": f"{min(x['cagr']-y['cagr'] for x, y in zip(v, z)):+.2f} to "
                                                   f"{max(x['cagr']-y['cagr'] for x, y in zip(v, z)):+.2f}"})
    print(pd.DataFrame(rows).to_string(index=False))
    print("\nGain vs no crypto by calendar year, points")
    print(pd.concat(years, axis=1).T.round(1).to_string())
    print("\nEvery rebalance month (share-of-equity sizing)")
    print(pd.DataFrame(spread).to_string(index=False))


if __name__ == "__main__":
    main()
