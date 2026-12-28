"""Rule-based trading bot for an Alpaca PAPER account. Runs every 15 minutes.

STOCKS (config "universe", during regular market hours)
  Monthly momentum: rank the universe by return over the last momentum_lookback_days
  trading days, measured at the end of the previous month. The top max_positions are
  this month's targets, fixed for the whole month.
  BUY   targets not held, strongest first, that pass the earnings and company checks
        (see signals.py), while cash stays above min_cash. The news buy-block is off by
        default (news_block_buy_score: null) after a backtest showed it hurt.
  SELL  held universe stocks that are no longer targets.

CRYPTO (config "crypto", 24/7)
  Trend: hold crypto.dollars of each coin while its short daily moving average is more
  than buffer_pct above the long one; sell when it's more than buffer_pct below.

BOTH, every run
  NEWS SELL   sell a holding whose recent news score is news_sell_score or lower.
  REBOUND     within reentry_days of a news sell, buy it back if the price rises
              reentry_rebound_pct above the sale price, unless its rules now say no
              (stock no longer a target, or crypto in a clear downtrend).
  At most one buy and one sell per symbol per day. Positions outside the bot's lists
  are never touched.

    python bot.py            # check everything and trade if needed
    python bot.py --dry-run  # show the plan without connecting or trading
"""

import argparse
import json
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf
from dotenv import load_dotenv

from signals import NewsScorer, company_check, earnings_check

HERE = Path(__file__).resolve().parent
NY = ZoneInfo("America/New_York")
ALERTS = HERE / "alerts.json"  # problems already emailed; GitHub carries it from run to run (trading-bot.yml)
PUBLIC_LOG = bool(os.getenv("GITHUB_ACTIONS"))  # hide balances in public run logs


def load_config(today: date | None = None) -> dict:
    with open(HERE / "config.json") as f:
        cfg = json.load(f)
    # Dated changes switch on by themselves on their effective date (New York time), so a rule
    # change can be scheduled for a rebalance instead of applied mid-month.
    today = today or datetime.now(timezone.utc).astimezone(NY).date()
    for change in sorted(cfg.pop("changes", []), key=lambda c: c["effective"]):
        if date.fromisoformat(change["effective"]) <= today:
            cfg.update({k: v for k, v in change.items() if k not in ("effective", "why")})
    cfg.setdefault("rebalance_months", 1)
    cfg.setdefault("size_excludes_hands_off", False)
    if cfg["short_window"] >= cfg["long_window"]:
        sys.exit("config error: short_window must be smaller than long_window")
    # hands_off: the user's own positions. The bot never buys, sells, trims or sizes with them.
    cfg["hands_off"] = sorted({norm(s).upper() for s in cfg.get("hands_off", [])})
    cfg["universe"] = [s.upper() for s in cfg["universe"] if s.upper() not in cfg["hands_off"]]
    if cfg.get("park_symbol") in cfg["hands_off"]:
        cfg["park_symbol"] = None  # the user's own holding: the bot must not trade it
    cfg.setdefault("crypto", {"symbols": [], "dollars": 0})
    cfg["crypto"]["symbols"] = [s for s in cfg["crypto"]["symbols"] if norm(s).upper() not in cfg["hands_off"]]
    return cfg


def norm(sym: str) -> str:
    """Alpaca writes crypto as BTC/USD in orders and BTCUSD in positions."""
    return sym.replace("/", "")


# ---------- prices ----------

def fetch_closes(symbols: list[str], lookback_days: int) -> pd.DataFrame:
    """Daily closes (one column per symbol) for about the last `lookback_days` trading days."""
    start = date.today() - timedelta(days=int(lookback_days * 1.6) + 10)
    # threads=False: parallel downloads can clash on yfinance's cache ("database is locked").
    data = yf.download(symbols, start=start.isoformat(), interval="1d", auto_adjust=True,
                       progress=False, threads=False)
    if data.empty:
        sys.exit("No price data returned")
    closes = data["Close"]
    if isinstance(closes, pd.Series):
        closes = closes.to_frame(symbols[0])
    return closes.tail(lookback_days)


def trend_table(closes: pd.DataFrame, short: int, long: int) -> pd.DataFrame:
    """One row per symbol: latest close, both averages, gap %, and the date of the latest bar."""
    rows = {}
    for sym in closes.columns:
        c = closes[sym].dropna()
        if len(c) < long:
            continue
        s, l = c.rolling(short).mean().iloc[-1], c.rolling(long).mean().iloc[-1]
        rows[sym] = {"close": c.iloc[-1], "sma_short": s, "sma_long": l,
                     "gap_pct": (s - l) / l * 100, "bar_date": c.index[-1].date()}
    return pd.DataFrame.from_dict(rows, orient="index").sort_values("gap_pct", ascending=False)


def rebalance_schedule(cfg: dict, today: date) -> tuple[date, bool]:
    """(month the targets are ranked as of, whether this month is a rebalance month).
    Monthly mode: every month. Every-N-months mode: targets are fixed from the most recent
    rebalance month (anchor + k*N) until the next one, and the bot only trims, tops up or
    buys new targets during a rebalance month."""
    n = int(cfg.get("rebalance_months", 1))
    anchor = cfg.get("rebalance_anchor")
    if n <= 1 or not anchor:
        return today.replace(day=1), True
    ay, am = (int(x) for x in anchor.split("-"))
    months = (today.year * 12 + today.month - 1) - (ay * 12 + am - 1)
    if months < 0:
        return today.replace(day=1), True
    k = months // n
    m = ay * 12 + am - 1 + k * n
    return date(m // 12, m % 12 + 1, 1), months % n == 0


def momentum_ranking(closes: pd.DataFrame, lookback: int, as_of: date) -> pd.Series:
    """Return % over `lookback` trading days, ending on the last trading day before the
    month that `as_of` is in. Fixed for the whole month."""
    idx = closes.index.tz_localize(None) if closes.index.tz is not None else closes.index
    hist = closes[idx < pd.Timestamp(as_of.replace(day=1))]
    if len(hist) <= lookback:
        sys.exit(f"Not enough history for {lookback}-day momentum")
    end, start = hist.iloc[-1], hist.iloc[-1 - lookback]
    return ((end / start - 1) * 100).dropna().sort_values(ascending=False)


def ranking_gaps(closes: pd.DataFrame, lookback: int, as_of: date) -> list[str]:
    """Symbols momentum_ranking would silently drop because a price is missing at either end."""
    idx = closes.index.tz_localize(None) if closes.index.tz is not None else closes.index
    hist = closes[idx < pd.Timestamp(as_of.replace(day=1))]
    return [s for s in closes.columns if pd.isna(hist[s].iloc[-1]) or pd.isna(hist[s].iloc[-1 - lookback])]


def alpaca_momentum(symbols: list[str], start: date, end: date) -> dict[str, float]:
    """Return % between two past closes, from Alpaca (split- and dividend-adjusted)."""
    from alpaca.data.enums import Adjustment
    from alpaca.data.historical.stock import StockHistoricalDataClient
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame

    data = StockHistoricalDataClient(os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"])

    def closes_on(day):
        t = datetime(day.year, day.month, day.day, tzinfo=NY)
        return data.get_stock_bars(StockBarsRequest(symbol_or_symbols=symbols, timeframe=TimeFrame.Day, start=t,
                                                    end=t + timedelta(hours=23), adjustment=Adjustment.ALL)).df.close.droplevel(1)
    return ((closes_on(end) / closes_on(start) - 1) * 100).to_dict()


def ranking_conflicts(closes: pd.DataFrame, rank: pd.Series, lookback: int, as_of: date, tolerance: float = 5.0) -> list[str]:
    """Symbols whose Yahoo momentum differs from Alpaca's by more than `tolerance` points, or can't be compared.
    A single wrong price (e.g. an unadjusted split) would otherwise swap a whole position."""
    idx = closes.index.tz_localize(None) if closes.index.tz is not None else closes.index
    hist = closes[idx < pd.Timestamp(as_of.replace(day=1))]
    other = retry(alpaca_momentum, list(rank.index), hist.index[-1 - lookback].date(), hist.index[-1].date())
    return [s for s in rank.index if not abs(rank[s] - other.get(s, float("nan"))) <= tolerance]


def recent_splits(symbols: list[str], since: date, today: date) -> dict[str, list[tuple[date, float]]]:
    """{symbol: [(first day at the new price, new shares per old share)]}, from Alpaca."""
    from alpaca.data.historical.corporate_actions import CorporateActionsClient
    from alpaca.data.requests import CorporateActionsRequest

    client = CorporateActionsClient(os.environ["ALPACA_API_KEY"], os.environ["ALPACA_SECRET_KEY"], raw_data=True)
    raw = client.get_corporate_actions(CorporateActionsRequest(symbols=symbols, start=since, end=today))
    out = {}
    for x in raw.get("forward_splits", []) + raw.get("reverse_splits", []):
        day = date.fromisoformat(x["ex_date"])
        if day <= today and x["symbol"] in symbols:
            out.setdefault(x["symbol"], []).append((day, float(x["new_rate"]) / float(x["old_rate"])))
    return out


def crypto_daily_closes(symbols: list[str], days: int) -> pd.DataFrame:
    """Completed daily (UTC) closes for crypto pairs, one column per symbol."""
    from alpaca.data.historical.crypto import CryptoHistoricalDataClient
    from alpaca.data.requests import CryptoBarsRequest
    from alpaca.data.timeframe import TimeFrame

    start = datetime.now(timezone.utc) - timedelta(days=days + 5)
    df = CryptoHistoricalDataClient().get_crypto_bars(
        CryptoBarsRequest(symbol_or_symbols=symbols, timeframe=TimeFrame.Day, start=start)).df
    closes = df["close"].unstack(level=0)
    today_utc = pd.Timestamp(datetime.now(timezone.utc).date(), tz="UTC")
    return closes[closes.index < today_utc]  # drop today's unfinished bar


def latest_prices(stocks: list[str], cryptos: list[str]) -> dict[str, float]:
    from alpaca.data.enums import DataFeed
    from alpaca.data.historical.crypto import CryptoHistoricalDataClient
    from alpaca.data.historical.stock import StockHistoricalDataClient
    from alpaca.data.requests import CryptoLatestTradeRequest, StockLatestTradeRequest

    out = {}
    try:
        if stocks:
            s = StockHistoricalDataClient(os.getenv("ALPACA_API_KEY"), os.getenv("ALPACA_SECRET_KEY"))
            out.update({k: float(v.price) for k, v in s.get_stock_latest_trade(
                StockLatestTradeRequest(symbol_or_symbols=stocks, feed=DataFeed.IEX)).items()})
        if cryptos:
            out.update({k: float(v.price) for k, v in CryptoHistoricalDataClient().get_crypto_latest_trade(
                CryptoLatestTradeRequest(symbol_or_symbols=cryptos)).items()})
    except Exception as e:
        print(f"  could not read latest prices: {e}")
    return out


def last_session_close(client, now: datetime) -> datetime:
    """When the last session before today ended. News since then hasn't been acted on yet, even after a long weekend."""
    from alpaca.trading.requests import GetCalendarRequest
    today = now.astimezone(NY).date()
    try:
        days = [d for d in retry(client.get_calendar, GetCalendarRequest(start=today - timedelta(days=10), end=today)) if d.date < today]
        close = max(days, key=lambda d: d.date).close
        return close if close.tzinfo else close.replace(tzinfo=NY)
    except Exception as e:
        print(f"  could not read the market calendar ({type(e).__name__}): reading 5 days of news")
        return now - timedelta(days=5)


# ---------- decisions (pure functions, no network) ----------

def price_has_fallen(price: float | None, recent_closes: list[float], cfg: dict) -> bool:
    """A second opinion on a bad-news sale: a real disaster moves the price, a misread headline doesn't.
    True when the price can't be read, so a halted stock can still be sold."""
    return not price or not recent_closes or price <= max(recent_closes) * (1 - cfg.get("news_sell_min_drop_pct", 0) / 100)


def ny_day(t: datetime) -> date:
    return t.astimezone(NY).date()


def stale_after_split(splits: dict, orders: list, held: dict[str, float]) -> dict[str, float]:
    """{symbol: new shares per old} for holdings whose share count the broker did not change for a split.

    Paper accounts ignore splits. Replays our orders with and without the split and sees which one the broker's
    count matches, so a count that was corrected clears by itself. A holding older than our orders counts as stale."""
    out = {}
    for sym, events in splits.items():
        have, plain, adjusted, ratio_all = held.get(sym, 0.0), 0.0, 0.0, 1.0
        steps = [(day, 0, i, ratio) for i, (day, ratio) in enumerate(sorted(events))]
        fills = [o for o in sorted(orders, key=lambda o: o.submitted_at) if norm(o.symbol) == sym and float(o.filled_qty or 0) > 0]
        steps += [(ny_day(o.filled_at or o.submitted_at), 1, i,
                   float(o.filled_qty) * (1 if getattr(o.side, "value", o.side) == "buy" else -1)) for i, o in enumerate(fills)]
        for _, is_fill, _, x in sorted(steps):
            if not is_fill:
                adjusted, ratio_all = adjusted * x, ratio_all * x
                continue
            plain, adjusted = plain + x, adjusted + x
            if plain <= 1e-6:  # position closed: whatever comes next starts clean
                plain = adjusted = 0.0
        unexplained = have > max(plain, adjusted) + 1
        if have > 0 and (unexplained or (abs(plain - adjusted) > 1e-6 and abs(have - plain) < abs(have - adjusted))):
            out[sym] = ratio_all if unexplained else adjusted / plain
    return out


def rebalance_misses(targets: list[str], universe: list[str], held: dict[str, float], prices: dict[str, float],
                     dollars: float, news_sales: set[str]) -> list[str]:
    """What a finished rebalance left undone. Stocks sold on bad news since then are gone on purpose."""
    out = []
    for sym in targets:
        have = held.get(sym, 0.0)
        if have <= 0 and sym not in news_sales:
            out.append(f"{sym} never bought")
        elif have > 0 and prices.get(sym) and have * prices[sym] < dollars * 0.8:  # the bot's own top-up line
            out.append(f"{sym} only {have * prices[sym] / dollars * 100:.0f}% of its size")
    return out + [f"{s} never sold" for s in universe if held.get(s, 0.0) > 0 and s not in targets]


def blocks_buy(score, cfg: dict) -> bool:
    """News buy-block. Off when news_block_buy_score is null: a test on 9,348 headlines
    (Apr-Nov 2026, news_backtest.py) found blocked stocks went on to beat the average."""
    limit = cfg.get("news_block_buy_score")
    return limit is not None and score is not None and score <= limit

def stock_dollars(cfg: dict, equity: float) -> float:
    """Dollars per stock. "auto" splits what's left after the cash floor and the crypto
    budget equally across max_positions; a number is used as is."""
    v = cfg["stock_dollars"]
    if v != "auto":
        return float(v)
    crypto = cfg["crypto"]["dollars"] * len(cfg["crypto"]["symbols"])
    return max(0.0, (equity - cfg["min_cash"] - crypto) / cfg["max_positions"])


def plan_stocks(targets: list[str], universe: set[str], held: dict[str, float], prices: dict[str, float],
                cash: float, cfg: dict, buy_check, news_score, news_sold: dict[str, float],
                equity: float = 100_000.0, rebalance_window: bool = True, has_fallen=lambda s: True, frozen=()) -> list[tuple]:
    """Outside a rebalance window the bot just holds: no trims, top-ups or new target buys.
    The very-bad-news sell and the rebound buy-back still work at any time.
    `frozen` stocks have a wrong share count (an ignored split): only the very-bad-news sell may trade them."""
    trades = []
    dollars = stock_dollars(cfg, equity)
    # Sizing sets the crypto budget aside, so stock buys must leave it too (2026-12-26 lesson).
    reserve = cfg["crypto"]["dollars"] * sum(held.get(norm(s), 0) <= 0 for s in cfg["crypto"]["symbols"])

    def shares_for(price, have=0.0):
        """Whole shares to bring a position up to about `dollars` worth."""
        return max(0, int(dollars // price) - int(have))

    bot_held = {s for s, q in held.items() if q > 0 and s in universe}

    # Worst news first, because only max_news_sells go out in a day.
    for sym in sorted(bot_held, key=lambda s: (news_score(s) or 0, s)):
        score = news_score(sym)
        if score is not None and score <= cfg["news_sell_score"]:  # first: it applies to every holding, any time
            if sym in frozen or has_fallen(sym):  # around a split the price history can't be trusted
                trades.append(("sell", sym, held[sym], f"bad news, score {score:+d}"))
                continue
            print(f"  {sym}: very bad news (score {score:+d}) but the price hasn't fallen, so not sold")
        if sym in frozen:
            continue
        if sym not in targets:
            if rebalance_window:
                trades.append(("sell", sym, held[sym], "no longer a top-momentum stock this month"))
            continue  # otherwise hold it until the next rebalance
        price = prices.get(sym)
        if rebalance_window and price and held[sym] * price > dollars * 1.25:  # grown well past its share: trim
            extra = int(held[sym]) - int(dollars // price)
            if extra > 0:
                trades.append(("sell", sym, extra, f"trim to target size (${held[sym]*price:,.0f} vs ${dollars:,.0f})"))
    selling = {t[1] for t in trades if not t[3].startswith("trim")}
    # Sales go out before buys in the same run, so count their proceeds as available cash.
    cash += sum(q * prices.get(s, 0.0) for side, s, q, _ in trades if side == "sell")

    # Between rebalances the only buys are rebounds of stocks the bot itself sold on news.
    for sym in targets if rebalance_window else [s for s in news_sold if s in universe]:
        if sym in selling or sym in frozen:
            continue
        price = prices.get(sym)
        if price is None:
            print(f"  {sym}: skipped, no current price")
            continue
        have = held.get(sym, 0.0) if sym in bot_held else 0.0
        if have and have * price >= dollars * 0.8:
            continue  # already close enough to the target size
        qty = shares_for(price, have)
        if qty == 0:
            if not have:
                print(f"  {sym}: skipped, one share (${price:,.2f}) is more than ${dollars:,} per stock")
            continue
        # Never let a buy take cash below the floor: shrink it to fit.
        room = cash - cfg["min_cash"] - reserve
        if room != float("inf"):  # dry runs have no account, so cash is unlimited
            qty = min(qty, int(max(0.0, room) // price))
        if qty == 0:
            print(f"  {sym}: skipped, buying would take cash below ${cfg['min_cash'] + reserve:,}"
                  f"{' (includes the unspent crypto budget)' if reserve else ''}")
            continue
        top_up = f"top-up from {have:g} shares; " if have else ""
        if sym in news_sold:
            sold_at = news_sold[sym]
            score = news_score(sym)
            if score is None or score <= cfg["news_sell_score"]:
                print(f"  {sym}: rebound skipped, news {'could not be read' if score is None else f'is still very bad (score {score:+d})'}")
            elif price >= sold_at * (1 + cfg["reentry_rebound_pct"] / 100):
                trades.append(("buy", sym, qty, f"rebound: {price:.2f} is {price/sold_at*100-100:+.1f}% above news-sale price {sold_at:.2f}"))
                cash -= price * qty
            else:
                print(f"  {sym}: sold on bad news at {sold_at:.2f}; waiting for a {cfg['reentry_rebound_pct']}% rebound (now {price:.2f})")
            continue
        ok, note = buy_check(sym)
        if not ok:
            print(f"  {sym}: skipped, {note}")
            continue
        score = news_score(sym)
        if blocks_buy(score, cfg):
            print(f"  {sym}: skipped, negative news (score {score:+d})")
            continue
        trades.append(("buy", sym, qty, f"{top_up}top-momentum target, ~${qty*price:,.0f}; {note}; news {'n/a' if score is None else f'{score:+d}'}"))
        cash -= price * qty
    return trades


def plan_crypto(table: pd.DataFrame, held: dict[str, float], prices: dict[str, float], cash: float,
                cfg: dict, news_score, news_sold: dict[str, float]) -> list[tuple]:
    trades, buf, dollars = [], cfg["buffer_pct"], cfg["crypto"]["dollars"]
    for sym, row in table.iterrows():
        qty = held.get(norm(sym), 0)
        gap, score = row.gap_pct, news_score(sym)
        if qty > 0:
            if gap < -buf:
                trades.append(("sell", sym, qty, f"downtrend, gap {gap:+.2f}%"))
            elif score is not None and score <= cfg["news_sell_score"]:
                trades.append(("sell", sym, qty, f"bad news, score {score:+d}"))
            continue
        price = prices.get(sym)
        wants = (gap > buf) or (norm(sym) in news_sold and gap >= -buf)
        if wants and cash - dollars < cfg["min_cash"]:
            print(f"  {sym}: skipped, buying would take cash below ${cfg['min_cash']:,}")
            continue
        if norm(sym) in news_sold:
            sold_at = news_sold[norm(sym)]
            if gap >= -buf and price and price >= sold_at * (1 + cfg["reentry_rebound_pct"] / 100):
                trades.append(("buy", sym, dollars, f"rebound: {price/sold_at*100-100:+.1f}% above news-sale price"))
                cash -= dollars
            continue
        if gap > buf:
            if blocks_buy(score, cfg):
                print(f"  {sym}: skipped, negative news (score {score:+d})")
                continue
            trades.append(("buy", sym, dollars, f"uptrend, gap {gap:+.2f}%"))
            cash -= dollars
    return trades


# ---------- independent risk check ----------

def parking_state(orders: list, held: dict[str, float], since: datetime, now: datetime, cfg: dict) -> tuple[float, float]:
    """(shares of the index fund the bot itself parked, idle dollars still to park).

    Idle dollars come from bad-news sales since the last rebalance whose rebound period has passed
    without the stock being bought back. Only `park-` orders count as the bot's fund shares, so
    shares the user bought themselves are never sold."""
    shares, idle, parked = 0.0, {}, 0.0
    for o in sorted(orders, key=lambda o: o.submitted_at):
        qty = float(getattr(o, "filled_qty", None) or 0)
        if not o.filled_at or not o.filled_avg_price or qty <= 0:
            continue
        sym, side, tag = norm(o.symbol), getattr(o.side, "value", o.side), (o.client_order_id or "").split("-")[0]
        usd = qty * float(o.filled_avg_price)
        if tag == "park":
            shares += qty if side == "buy" else -qty
            if side == "buy" and o.filled_at >= since:
                parked += usd
        elif sym in cfg["universe"] and o.filled_at >= since:
            if tag == "news" and side == "sell":
                idle[sym] = (o.filled_at, usd)
            elif side == "buy":
                idle.pop(sym, None)
    old = now - timedelta(days=cfg["reentry_days"])
    due = sum(usd for sym, (t, usd) in idle.items() if t < old and held.get(sym, 0) <= 0)
    return max(0.0, shares), max(0.0, due - parked)


def plan_parking(shares: float, idle: float, held: dict[str, float], price: float | None, cash: float, cfg: dict,
                 rebalance_window: bool) -> list[tuple]:
    """Between rebalances put idle news-sale money in the index fund; in a rebalance month take it out."""
    fund = cfg.get("park_symbol")
    if not fund or not price:
        return []
    if rebalance_window:
        qty = min(shares, held.get(fund, 0.0))
        return [("sell", fund, qty, "park: back to cash for the rebalance")] if qty > 0 else []
    reserve = cfg["crypto"]["dollars"] * sum(held.get(norm(s), 0) <= 0 for s in cfg["crypto"]["symbols"])
    qty = int(max(0.0, min(idle, cash - cfg["min_cash"] - reserve)) // price)
    return [("buy", fund, qty, "park: idle money from a bad-news sale, until the next rebalance")] if qty else []


RISK_DEFAULTS = {"max_order_pct": 20, "max_stock_orders": 40, "max_price_gap_pct": 25, "max_news_sells": 3}


def risk_check(trades: list[tuple], held: dict[str, float], prices: dict[str, float], ref_close: dict[str, float],
               cash: float, equity: float, cfg: dict, rebalance_window: bool,
               news_sells_today: int = 0) -> tuple[list[tuple], list[tuple]]:
    """A second, separate look at the plan before any order goes out, with power to veto.

    It re-checks the plan against hard limits instead of trusting the planner, so a bug or bad
    price data can't turn into a large or unintended order (idea from multi-agent trading designs:
    an independent risk desk with veto power). Returns (approved, vetoed) where vetoed items are
    (trade, reason). `trades` items are (side, symbol, amount, reason, is_crypto)."""
    r = {**RISK_DEFAULTS, **cfg.get("risk", {})}
    stocks_ok = set(cfg["universe"]) - set(cfg.get("hands_off", []))
    coins_ok = {norm(s) for s in cfg["crypto"]["symbols"]}
    approved, vetoed = [], []
    stock_orders = [t for t in trades if not t[4]]
    if len(stock_orders) > r["max_stock_orders"]:  # kill switch: something is badly wrong
        why = f"{len(stock_orders)} stock orders in one run (limit {r['max_stock_orders']}): ALL stock orders stopped"
        vetoed += [(t, why) for t in stock_orders]
        trades = [t for t in trades if t[4]]
    for t in trades:
        side, sym, amt, why, is_c = t
        s = norm(sym)
        price = prices.get(sym) or prices.get(s)
        value = amt if (is_c and side == "buy") else amt * (price or 0.0)
        reason = None
        parking = not is_c and s == cfg.get("park_symbol") and why.startswith("park")
        if not parking and s not in (coins_ok if is_c else stocks_ok):
            reason = "not on the bot's own lists (or on hands_off)"
        elif amt <= 0:
            reason = "zero or negative amount"
        elif side == "sell" and amt > held.get(s, 0.0) + 1e-9:
            reason = f"sell of {amt:g} is more than the {held.get(s, 0.0):g} held (would go short)"
        elif not is_c and side == "sell" and why.startswith("bad news") and news_sells_today >= r["max_news_sells"]:
            reason = f"already {news_sells_today} bad-news sells today (limit {r['max_news_sells']}): faulty scores, or a crash to look at by hand"
        elif not is_c and side == "sell" and why.startswith("bad news"):
            news_sells_today += 1  # an emergency exit of shares we hold: a crash or a missing price must not block it
        elif not price:
            reason = "no current price to value the order"
        elif value > equity * r["max_order_pct"] / 100:
            reason = f"${value:,.0f} is over {r['max_order_pct']}% of the ${equity:,.0f} the bot manages"
        elif (not is_c and not rebalance_window
              and not (why.startswith("bad news") or why.startswith("rebound") or parking)):
            reason = "outside a rebalance window only news sells and rebound buy-backs are allowed"
        elif not is_c and ref_close.get(s) and abs(price / ref_close[s] - 1) * 100 > r["max_price_gap_pct"]:
            reason = f"price {price:,.2f} is {price/ref_close[s]*100-100:+.0f}% from the last close {ref_close[s]:,.2f}: bad data?"
        (vetoed.append((t, reason)) if reason else approved.append(t))
    # Never spend more than the cash on hand plus what today's approved sells bring in (no margin).
    room = cash + sum(t[2] * (prices.get(t[1]) or prices.get(norm(t[1])) or 0.0)
                      for t in approved if t[0] == "sell")
    final = []
    for t in sorted(approved, key=lambda t: t[0] != "sell"):
        if t[0] == "buy":
            price = prices.get(t[1]) or prices.get(norm(t[1])) or 0.0
            cost = t[2] if t[4] else t[2] * price
            if cost > room + 0.01:
                vetoed.append((t, f"buy of ${cost:,.0f} would need margin (only ${max(room, 0):,.0f} cash left)"))
                continue
            room -= cost
        final.append(t)
    return final, vetoed


# ---------- account ----------

def get_trading_client():
    from alpaca.trading.client import TradingClient

    load_dotenv(HERE / ".env")
    key, secret = os.getenv("ALPACA_API_KEY"), os.getenv("ALPACA_SECRET_KEY")
    if not key or not secret or key.startswith("your_"):
        sys.exit("Add your Alpaca paper API keys to the .env file first")
    return TradingClient(key, secret, paper=True)  # paper=True: never touches real money


def retry(fn, *args, tries: int = 3, wait: float = 20.0):
    """Retry a READ from Alpaca on network errors (2026-12-12: one connect timeout failed a whole run).
    Never wrap order submission in this: a retried order could be placed twice."""
    import requests
    for attempt in range(1, tries + 1):
        try:
            return fn(*args)
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
            if attempt == tries:
                raise
            print(f"  network error ({type(e).__name__}), retrying in {wait:.0f}s ({attempt}/{tries - 1})")
            time.sleep(wait)


def held_positions(client) -> dict[str, float]:
    return {norm(p.symbol): float(p.qty) for p in client.get_all_positions()}


def recent_orders(client, since: datetime):
    from alpaca.trading.enums import QueryOrderStatus
    from alpaca.trading.requests import GetOrdersRequest
    return client.get_orders(GetOrdersRequest(status=QueryOrderStatus.ALL, after=since, limit=500))


def place_order(client, symbol: str, side: str, amount: float, tag: str, crypto: bool = False):
    """Stocks: `amount` is shares. Crypto: buys take dollars, sells take quantity."""
    from alpaca.trading.enums import OrderSide, TimeInForce
    from alpaca.trading.requests import MarketOrderRequest

    kw = {"symbol": symbol, "side": OrderSide.BUY if side == "buy" else OrderSide.SELL,
          "time_in_force": TimeInForce.GTC if crypto else TimeInForce.DAY,
          "client_order_id": f"{tag}-{norm(symbol)}-{int(time.time())}"}
    if crypto and side == "buy":
        kw["notional"] = round(amount, 2)
    else:
        kw["qty"] = amount
    return client.submit_order(MarketOrderRequest(**kw))


# ---------- main ----------

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="don't connect or place orders")
    args = parser.parse_args()
    cfg = load_config()
    load_dotenv(HERE / ".env")  # keys are also used for read-only news and prices in dry runs
    now = datetime.now(timezone.utc)
    cryptos = cfg["crypto"]["symbols"]

    client, held, cash, market_open, equity = None, {}, float("inf"), True, 100_000.0
    news_sells_today, recent_fail = 0, now - timedelta(days=4)  # over a long weekend; tell_once emails each only once
    news_sold, done_today, open_symbols, bot_order_open = {}, set(), set(), False
    orders, fund_shares = [], 0.0
    problems = []  # things that went wrong but shouldn't stop the rest of the run
    splits, frozen, split_gap, review = {}, {}, [], None

    def tell_once(key, text):
        """Fail the run (= an email) the first time only; later runs just print it."""
        print(f"::warning::{text}")
        try:
            told = json.loads(ALERTS.read_text())
        except (OSError, ValueError):
            told = []
        if key not in told:
            problems.append(text)
            try:
                ALERTS.write_text(json.dumps([*told, key]))
            except OSError as e:  # worst case it emails again; it must never stop a sale
                print(f"  could not save {ALERTS.name}: {e}")
    if not args.dry_run:
        client = get_trading_client()
        account, clock = retry(client.get_account), retry(client.get_clock)
        cash, market_open, equity = float(account.cash), clock.is_open, float(account.equity)
        print("Connected to paper account." if PUBLIC_LOG else
              f"Connected to paper account {account.account_number} (cash ${cash:,.2f}).")
        print(f"Stock market open: {market_open}")
        positions = retry(client.get_all_positions)
        held = {norm(p.symbol): float(p.qty) for p in positions if norm(p.symbol) not in cfg["hands_off"]}
        # Monthly mode sizes from the whole account: subtracting hands-off holdings mid-month made a
        # manual purchase shrink every target and trigger trims (2026-11-19 lesson). Long-term mode
        # (from 2026-12-01) sizes without them, applied at the yearly rebalance, so the bot never
        # plans positions with money that sits in the user's own stocks.
        if cfg["size_excludes_hands_off"]:
            # Leave out every holding the bot doesn't manage: hands_off ones and anything else the
            # user bought themselves (e.g. a CRWV trade on 2026-11-24 outside the bot's lists).
            managed = set(cfg["universe"]) | {norm(s) for s in cfg["crypto"]["symbols"]}
            equity -= sum(float(p.market_value) for p in positions if norm(p.symbol) not in managed)
        midnight = now.astimezone(NY).replace(hour=0, minute=0, second=0, microsecond=0)
        # Newest 500 orders from the last 13 months: enough to cover a whole yearly cycle.
        orders = retry(recent_orders, client, now - timedelta(days=400))
        if market_open:
            try:
                mine = [*cfg["universe"], *([cfg["park_symbol"]] if cfg.get("park_symbol") else [])]
                splits = retry(recent_splits, mine, ny_day(now - timedelta(days=400)), ny_day(now))
                frozen = stale_after_split(splits, orders, held)
            except Exception as e:  # never a reason to skip a bad-news sell
                splits, frozen, split_gap = {}, {}, ["the Alpaca split check"]
                tell_once(f"split check {ny_day(now):%Y-%m}", f"stock splits could not be checked ({type(e).__name__})")
            for sym, ratio in frozen.items():  # a reminder each month until the count is right
                tell_once(f"split {sym} {ny_day(now):%Y-%m}", f"{sym} split {ratio:g} for 1 but the paper account still shows the old "
                          "share count. The bot won't trade it, except to sell on very bad news. Ask Alpaca support to apply the split")
        for o in sorted(orders, key=lambda o: o.submitted_at):  # oldest first, so the latest news sale wins
            st = getattr(o.status, "value", o.status)
            ours = (o.client_order_id or "").startswith(("bot-", "news-", "rebound-", "park-"))
            if st in ("canceled", "rejected", "expired"):
                if ours and o.submitted_at >= recent_fail:  # day orders expire hours after they were sent
                    part = f" after filling {float(o.filled_qty):g} shares" if float(o.filled_qty or 0) > 0 else ""
                    tell_once(f"order {o.client_order_id}", f"{getattr(o.side, 'value', o.side)} {o.symbol} was {st} by the broker{part}")
                continue
            side = getattr(o.side, "value", o.side)
            if st not in ("filled", "replaced", "done_for_day"):  # still working: don't order on top of it
                open_symbols.add(norm(o.symbol))
                bot_order_open |= ours
            if o.submitted_at >= midnight:
                news_sells_today += side == "sell" and "/" not in o.symbol and (o.client_order_id or "").startswith("news-")
                done_today.add((norm(o.symbol), side))
            if (side == "sell" and (o.client_order_id or "").startswith("news-") and o.filled_avg_price
                    and o.filled_at and o.filled_at >= now - timedelta(days=cfg["reentry_days"])):
                sold_at = float(o.filled_avg_price)
                for day, ratio in splits.get(norm(o.symbol), []):
                    if day > ny_day(o.filled_at):  # compare the rebound in today's shares
                        sold_at /= ratio
                news_sold[norm(o.symbol)] = sold_at

    news = NewsScorer(cfg["news_lookback_days"], since=last_session_close(client, now) if client and market_open else None)
    trades = []  # (side, symbol, amount, reason, is_crypto)
    start_cash, window, all_prices, ref_close = cash, True, {}, {}  # for the independent risk check

    # ----- stocks -----
    if market_open:
        today = now.astimezone(NY).date()
        as_of, window = rebalance_schedule(cfg, today)
        in_month = window
        # enough history to rank as of the last rebalance month (up to a year back)
        closes = fetch_closes(cfg["universe"], cfg["momentum_lookback_days"] + 40 + 21 * int(cfg["rebalance_months"]))
        rank = momentum_ranking(closes, cfg["momentum_lookback_days"], as_of)
        print(f"Rebalance: every {cfg['rebalance_months']} month(s); targets ranked as of {as_of:%B %Y}; "
              f"{'REBALANCE WINDOW — trims, top-ups and new buys allowed' if window else 'holding until the next rebalance'}")
        # Targets: the strongest stocks that pass the company check (a lasting test, so a
        # failing stock gives its slot to the next one). Earnings and news are short-lived,
        # so they only delay a buy.
        targets, company_notes = [], {}
        unknown = ranking_gaps(closes, cfg["momentum_lookback_days"], as_of)
        for sym in rank.index:
            if len(targets) >= cfg["max_positions"]:
                break
            ok, note = company_check(sym, cfg["require_profitable"], cfg["min_revenue_growth_pct"])
            if ok:
                targets.append(sym)
                company_notes[sym] = note
            else:
                print(f"  {sym}: left out of targets, {note}")
                if ok is None:
                    unknown.append(sym)
        if window:
            unknown += split_gap
            try:
                unknown += ranking_conflicts(closes, rank, cfg["momentum_lookback_days"], as_of)
            except Exception as e:
                unknown.append(f"the Alpaca price check ({type(e).__name__})")
        if window and unknown:
            # One bad Yahoo response must not swap whole positions; a later run will have the data.
            window = False
            # A dead ticker would otherwise pause every run and cancel the year's rebalance in silence.
            tell_once(f"paused {today:%Y-%m} {', '.join(sorted(unknown))}",
                      f"Rebalancing paused this run, data missing or in conflict for {', '.join(unknown)}")
        print(f"\nMomentum ranking as of {as_of:%B %Y} ({cfg['momentum_lookback_days']} trading days to the end of the month before):")
        for i, (sym, r) in enumerate(rank.items(), 1):
            tag = "TARGET" if sym in targets else ""
            print(f"  {i:2d}. {sym:6s} {r:+7.2f}%  {tag}{'  held' if held.get(sym, 0) > 0 else ''}")
        fund = cfg.get("park_symbol")
        since = datetime(as_of.year, as_of.month, as_of.day, tzinfo=NY)
        fund_shares, idle = parking_state(orders, held, since, now, cfg) if fund else (0.0, 0.0)
        fund_price = latest_prices([fund], []).get(fund) if fund_shares or idle else None
        if fund_price:
            all_prices[fund] = fund_price
            if cfg["size_excludes_hands_off"]:
                equity += fund_shares * fund_price  # the bot's own money, though not on its stock list
        need = [s for s in set(targets) | {s for s in [*held, *news_sold] if s in cfg['universe']}]
        prices = latest_prices(need, [])
        all_prices.update(prices)
        # Size the other stocks from what a stale holding is really worth, not from the wrong share count.
        equity += sum(held[s] * prices.get(s, 0.0) * (ratio - 1) for s, ratio in frozen.items() if s in cfg["universe"])
        ref_close.update({s: float(closes[s].dropna().iloc[-1]) for s in need if s in closes and closes[s].notna().any()})

        def buy_check(sym):
            ok, e_note = earnings_check(sym, cfg["earnings_blackout_days"])
            return ok, e_note if not ok else f"{company_notes.get(sym, '')}, {e_note}"

        print("\nStock checks:")
        # `window` is off when data is missing, but parked money only moves on the calendar's say-so.
        parking = plan_parking(fund_shares, idle, held, fund_price, cash, cfg, window) if (window or not in_month) and fund not in frozen else []
        for side, sym, amt, why in parking:
            trades.append((side, sym, amt, why, False))
            cash += (amt if side == "sell" else -amt) * fund_price
        for side, sym, amt, why in plan_stocks(targets, set(cfg["universe"]), held, prices, cash, cfg,
                                               buy_check, lambda s: news.score(s)[0], news_sold, equity,
                                               rebalance_window=window, frozen=frozen, has_fallen=lambda s: price_has_fallen(
                                                   prices.get(s), list(closes[s].dropna().iloc[-5:]) if s in closes else [], cfg)):
            trades.append((side, sym, amt, why, False))
            cash += (amt if side == "sell" else -amt) * prices.get(sym, 0)

        def review():
            """In the first days after a rebalance month, report once what it left undone."""
            if in_month or not client or today.day > 12 or (today.year - as_of.year) * 12 + today.month - as_of.month != 1:
                return
            if unknown and today.day < 8:  # give a bad Yahoo response a few days to clear
                return
            idx = closes.index.tz_localize(None) if closes.index.tz is not None else closes.index
            then = closes[idx < pd.Timestamp(today.replace(day=1))].iloc[-1].dropna().to_dict()  # January moves don't count
            size = stock_dollars(cfg, equity + sum(q * (then[s] - prices[s]) for s, q in held.items() if s in then and s in prices))
            news_sales = {norm(o.symbol) for o in orders if (o.client_order_id or "").startswith("news-")
                          and float(o.filled_qty or 0) > 0 and o.submitted_at >= since}
            misses = rebalance_misses(targets, cfg["universe"], held, then, size, news_sales)
            if misses:
                tell_once(f"rebalance {as_of:%Y-%m}", f"the {as_of:%B %Y} rebalance ended incomplete: {', '.join(misses)}"
                          + (f" (no data for {', '.join(unknown)})" if unknown else "") + ". The bot holds until the next one")
            else:
                print(f"The {as_of:%B %Y} rebalance finished as planned.")
    else:
        print("Stock market closed: skipping stocks this run.")

    # ----- crypto -----
    try:
        ctable = trend_table(retry(crypto_daily_closes, cryptos, cfg["long_window"] + 10),
                             cfg["short_window"], cfg["long_window"]) if cryptos else None
    except Exception as e:  # a crypto data problem must not cancel the stock orders
        ctable = None
        problems.append(f"crypto skipped, no trend data ({type(e).__name__})")
        print(f"\n{problems[-1]}")
    if ctable is not None:
        print(f"\nCrypto trend (daily SMA{cfg['short_window']} vs SMA{cfg['long_window']}, buffer ±{cfg['buffer_pct']}%):")
        for sym, r in ctable.iterrows():
            print(f"  {sym:8s} close {r.close:12,.2f}  gap {r.gap_pct:+6.2f}%{'  held' if held.get(norm(sym), 0) > 0 else ''}")
        cprices = latest_prices([], cryptos)
        all_prices.update(cprices)
        print("\nCrypto checks:")
        for side, sym, amt, why in plan_crypto(ctable, held, cprices, cash, cfg, lambda s: news.score(s)[0], news_sold):
            trades.append((side, sym, amt, why, True))

    if failed := getattr(news, "failed", None):
        problems.append(f"news could not be read for {len(failed)} stock(s), so a bad-news sale could be missed")
    if any(lines for _, lines in news.cache.values()):
        print("\nNews behind the scores (stocks and crypto):")
    for sym, (score, lines) in news.cache.items():
        if lines:
            print(f"  {sym} news {score:+d}:")
            for line in lines[:5]:
                print(f"     {line[:110]}")

    def finish():
        if review:  # after the orders, so it can't affect one
            try:
                review()
            except Exception as e:
                problems.append(f"rebalance review failed ({type(e).__name__})")
        if problems:  # fail the run so GitHub emails
            sys.exit("Problems this run: " + "; ".join(problems))

    if not trades:
        print("\nNo trades needed this run.")
        return finish()
    print("\nPlan:")
    for side, sym, amt, why, is_c in trades:
        amount = f"${amt:,.0f} of" if (is_c and side == "buy") else f"{amt:g}"
        print(f"  {side.upper():4s} {amount} {sym} ({why})")
    # Drop what can't be sent before counting cash, so buys never rely on a sale that won't happen.
    ready = []
    for t in trades:
        s = norm(t[1])
        if (s, t[0]) in done_today:
            print(f"  {t[1]}: already placed a {t[0]} today, skipped")
        elif s in open_symbols:
            print(f"  {t[1]}: an earlier order is still open, skipped")
        elif t[0] == "buy" and bot_order_open:
            print(f"  {t[1]}: buy waits until the bot's earlier orders have filled")
        else:
            ready.append(t)
    trades, vetoed = risk_check(ready, held, all_prices, ref_close, start_cash, equity, cfg, window, news_sells_today)
    print(f"\nRisk check: {len(trades)} approved, {len(vetoed)} vetoed")
    for (side, sym, amt, _, _), why in vetoed:
        print(f"  VETO {side} {amt:g} {sym}: {why}")
    if args.dry_run:
        print("Dry run (assumes nothing held): no orders placed.")
        return

    trades.sort(key=lambda t: t[0] != "sell")  # sells first, so their cash funds the buys
    if any(not t[4] for t in trades) and not retry(client.get_clock).is_open:
        print("  The market closed during this run: stock orders not sent")
        trades = [t for t in trades if t[4]]
    room = start_cash  # grows only when a sell is really accepted
    for side, sym, amt, why, is_c in trades:
        value = amt if (is_c and side == "buy") else amt * (all_prices.get(sym) or 0.0)
        if side == "buy" and value > room + 0.01:
            problems.append(f"{sym} buy skipped, a sale that was to fund it failed")
            print(f"  {problems[-1]}")
            continue
        tag = "news" if why.startswith("bad news") else "rebound" if why.startswith("rebound") else "park" if why.startswith("park") else "bot"
        try:
            o = place_order(client, sym, side, amt, tag, crypto=is_c)
            print(f"  Submitted {side} {sym}: status={getattr(o.status, 'value', o.status)}")
            room += value if side == "sell" else -value
        except Exception as e:  # one failed order shouldn't stop the rest
            print(f"  FAILED {side} {sym}: {e}")
            problems.append(f"{side} {sym} order failed")
            if side == "buy":
                room -= value  # a timed-out order may still be live
    if vetoed:  # a veto means the planner and the risk check disagree
        problems.append(f"risk check vetoed {len(vetoed)} order(s)")
    finish()


if __name__ == "__main__":
    main()
