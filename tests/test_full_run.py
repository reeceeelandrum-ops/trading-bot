"""Whole-run tests: the real bot.main() against a fake broker, prices, news and company data.

Each case is a failure reproduced on 2026-12-27 by an adversarial bug hunt. No network is used.
"""
import contextlib
import io
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

import numpy as np
import pandas as pd

import bot

UNI = bot.load_config(datetime(2026, 12, 28).date())["universe"]  # fake ranking: UNI[0] strongest
DEC, FEB = datetime(2026, 12, 29, 16, tzinfo=timezone.utc), datetime(2027, 2, 10, 16, tzinfo=timezone.utc)
HELD = {s: 56 for s in UNI[:15]}


class Broker:
    def __init__(self, positions, cash, prices=None):
        self.pos, self.cash, self.px = dict(positions), cash, prices or {}
        self.orders, self.reject, self.fill, self.open = [], set(), True, [True]
        self.splits, self.alerts = {}, Path(tempfile.mkdtemp()) / "alerts.json"

    def price(self, s):
        return self.px.get(s, 100.0)

    def get_account(self):
        return NS(cash=self.cash, equity=self.cash + sum(q * self.price(s) for s, q in self.pos.items()), account_number="X")

    def get_clock(self):
        return NS(is_open=self.open.pop(0) if len(self.open) > 1 else self.open[0])

    def get_calendar(self, req):
        return [NS(date=d.date(), close=datetime(d.year, d.month, d.day, 16)) for d in pd.bdate_range(req.start, req.end)]

    def get_all_positions(self):
        return [NS(symbol=s, qty=q, market_value=q * self.price(s)) for s, q in self.pos.items() if q]

    def get_orders(self, req):  # Alpaca returns newest first
        return sorted((o for o in self.orders if o.submitted_at > req.after), key=lambda o: o.submitted_at, reverse=True)

    def submit(self, symbol, side, amount, tag):
        if symbol in self.reject:
            raise RuntimeError("rejected")
        p, now = self.price(symbol), self.now
        o = NS(symbol=symbol, side=side, client_order_id=f"{tag}-{symbol}-1", submitted_at=now,
               filled_at=now if self.fill else None, filled_avg_price=p if self.fill else None,
               filled_qty=amount if self.fill else 0, status="filled" if self.fill else "accepted")
        self.orders.append(o)
        if self.fill:
            sign = 1 if side == "buy" else -1
            self.pos[symbol] = self.pos.get(symbol, 0) + sign * amount
            self.cash -= sign * p * amount
        return o


def run(broker, now, news=None, company=None, gaps=(), crypto_error=None, conflicts=(), fallen=True, unread=()):
    """Run the bot once. Returns (orders sent this run, exit message or None, printed text)."""
    broker.now, before = now, len(broker.orders)
    company, news = company or {}, news or {}
    idx = pd.bdate_range(end=now.date(), periods=418)
    n = np.arange(418)[::-1]
    closes = pd.DataFrame({s: 100 * np.exp(-n * (0.0015 - 0.0001 * i)) for i, s in enumerate(UNI)}, index=idx)
    closes[list(gaps)] = np.nan
    if fallen:  # stocks with very bad news have dropped ~17% from these closes
        bad = [s for s, v in news.items() if v is not None and v <= -4 and s in closes]
        closes[bad] = closes[bad] * 1.2

    for s, events in broker.splits.items() if isinstance(broker.splits, dict) else ():
        for day, ratio in events:
            if day <= now.date():
                closes[s] /= ratio  # Yahoo restates history

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now

    def splits(symbols, since, today):
        if isinstance(broker.splits, Exception):
            raise broker.splits
        return {s: [e for e in ev if e[0] <= today] for s, ev in broker.splits.items() if any(e[0] <= today for e in ev)}

    class News:
        def __init__(self, days, since=None):
            self.cache, self.failed, self.since = {}, set(unread), since

        def score(self, sym):
            return (None if sym in unread else news.get(sym, 0)), []

    def coins(symbols, days):
        if crypto_error:
            raise crypto_error
        return pd.DataFrame({s: np.full(60, 100.0) for s in symbols}, index=pd.date_range(end=now.date(), periods=60))

    fakes = dict(recent_splits=splits, ALERTS=broker.alerts, ranking_conflicts=lambda *a: list(conflicts), datetime=Clock, load_dotenv=lambda *a: None, get_trading_client=lambda: broker, NewsScorer=News,
                 fetch_closes=lambda s, d: closes, company_check=lambda s, *a: (company.get(s, True), "fake"),
                 earnings_check=lambda s, d: (True, "fake"), crypto_daily_closes=coins,
                 latest_prices=lambda st, cr: {s: broker.price(s) for s in [*st, *cr] if broker.price(s)},
                 place_order=lambda c, sym, side, amt, tag, crypto=False: broker.submit(sym, side, amt, tag))
    out, code = io.StringIO(), None
    with mock.patch.multiple(bot, **fakes), mock.patch("sys.argv", ["bot.py"]), contextlib.redirect_stdout(out):
        try:
            bot.main()
        except SystemExit as e:
            code = e.code
    return [(o.side, o.symbol) for o in broker.orders[before:]], code, out.getvalue()


class FullRun(unittest.TestCase):
    def test_news_sell_works_for_a_holding_that_left_the_targets(self):
        b = Broker(HELD, 3000.0)
        self.assertEqual(run(b, FEB, news={UNI[3]: -6}, company={UNI[3]: False})[:2], ([("sell", UNI[3])], None))

    def test_holds_quietly_when_targets_change_between_rebalances(self):
        self.assertEqual(run(Broker(HELD, 3000.0), FEB, company={UNI[3]: False})[:2], ([], None))

    def test_missing_data_pauses_the_rebalance(self):
        self.assertEqual(run(Broker(HELD, 2500.0), DEC, gaps=[UNI[0]])[0], [])        # price gap
        sent, _, text = run(Broker(HELD, 2500.0), DEC, company={UNI[0]: None})        # company data error
        self.assertEqual(sent, []); self.assertIn("Rebalancing paused", text)
        sent, _, _ = run(Broker(HELD, 2500.0), DEC, company={UNI[0]: False})          # a real failure still acts
        self.assertEqual(sent, [("sell", UNI[0]), ("buy", UNI[15])])

    def test_disagreeing_price_sources_pause_the_rebalance(self):
        sent, _, text = run(Broker(HELD, 2500.0), DEC, company={UNI[0]: False}, conflicts=[UNI[3]])
        self.assertEqual(sent, []); self.assertIn("Rebalancing paused", text)

    def test_bad_news_without_a_price_drop_does_not_sell(self):
        sent, code, text = run(Broker(HELD, 3000.0), FEB, news={UNI[3]: -8}, fallen=False)
        self.assertEqual((sent, code), ([], None)); self.assertIn("price hasn't fallen", text)

    def test_the_worst_news_is_sold_first(self):
        news = {**{s: -4 for s in UNI[:14]}, sorted(UNI[:15])[-1]: -9}
        self.assertEqual(run(Broker(HELD, 0.0), FEB, news=news)[0][0], ("sell", sorted(UNI[:15])[-1]))

    def test_unreadable_news_is_reported_and_blocks_a_rebound(self):
        b = Broker(HELD, 3000.0)
        run(b, FEB, news={UNI[3]: -6}); b.px[UNI[3]] = 110.0
        sent, code, _ = run(b, FEB + timedelta(days=1), unread=[UNI[3]])
        self.assertEqual(sent, []); self.assertIn("news could not be read", code)
        self.assertEqual(run(b, FEB + timedelta(days=1, minutes=30))[0], [("buy", UNI[3])])

    def test_news_window_reaches_over_a_long_weekend(self):
        days = [NS(date=d, close=datetime(d.year, d.month, d.day, 13 if d.day == 24 else 16)) for d in (datetime(2026, 12, 23).date(), datetime(2026, 12, 24).date(), datetime(2026, 12, 28).date())]
        close = bot.last_session_close(NS(get_calendar=lambda r: days), datetime(2026, 12, 28, 14, 32, tzinfo=timezone.utc))
        self.assertEqual(close, datetime(2026, 12, 24, 18, tzinfo=timezone.utc))
        from signals import NewsScorer
        with mock.patch.dict("os.environ", {"ALPACA_API_KEY": "", "ALPACA_SECRET_KEY": ""}):
            self.assertEqual(NewsScorer(3, since=datetime(2020, 1, 1, tzinfo=timezone.utc)).start.year, 2020)

    def test_an_order_that_expired_overnight_is_reported_once(self):
        b = Broker({s: q for s, q in HELD.items() if s != UNI[14]}, 9000.0); b.fill = False
        run(b, DEC); b.orders[0].status = "expired"; b.fill = True
        self.assertIn("expired by the broker", run(b, DEC + timedelta(days=1))[1])
        self.assertIsNone(run(b, DEC + timedelta(days=1, minutes=30))[1])

    def test_a_dead_ticker_that_blocks_the_rebalance_is_reported_once(self):
        b = Broker(HELD, 2500.0)
        self.assertIn("Rebalancing paused", run(b, DEC, gaps=[UNI[0]])[1])
        self.assertIsNone(run(b, DEC + timedelta(minutes=30), gaps=[UNI[0]])[1])

    def test_at_most_three_news_sells_a_day(self):
        b, bad = Broker(HELD, 0.0), {s: -5 for s in UNI}
        sent, code, _ = run(b, FEB, news=bad)
        self.assertEqual(len(sent), 3); self.assertIn("vetoed 12", code)
        self.assertEqual(run(b, FEB + timedelta(minutes=30), news=bad)[0], [])
        self.assertEqual(len(run(b, FEB + timedelta(days=1), news=bad)[0]), 3)

    def test_a_rejected_order_is_reported_once_and_retried(self):
        b = Broker({s: q for s, q in HELD.items() if s != UNI[14]}, 9000.0); b.fill = False
        run(b, DEC); b.orders[0].status = "rejected"; b.fill = True
        sent, code, _ = run(b, DEC + timedelta(minutes=30))
        self.assertEqual(sent, [("buy", UNI[14])]); self.assertIn("rejected by the broker", code)
        self.assertIsNone(run(b, DEC + timedelta(minutes=60))[1])

    def test_news_sell_survives_a_crash_or_a_missing_price(self):
        for price in (60.0, None):
            b = Broker(HELD, 0.0, {UNI[1]: price} if price else {})
            if price is None:
                b.price = lambda s: 0.0 if s == UNI[1] else 100.0
            self.assertEqual(run(b, FEB, news={UNI[1]: -6})[0], [("sell", UNI[1])])

    def test_crypto_failure_does_not_cancel_stock_orders(self):
        sent, code, _ = run(Broker(HELD, 0.0), FEB, news={UNI[1]: -6}, crypto_error=ValueError("no data"))
        self.assertEqual(sent, [("sell", UNI[1])]); self.assertIn("crypto skipped", code)

    def test_no_rebound_while_news_is_still_very_bad(self):
        b = Broker(HELD, 0.0)
        run(b, FEB, news={UNI[1]: -5}); b.px[UNI[1]] = 104.0
        self.assertEqual(run(b, FEB + timedelta(days=1), news={UNI[1]: -5})[0], [])
        self.assertEqual(run(b, FEB + timedelta(days=1))[0], [("buy", UNI[1])])        # news cleared: buy back

    def test_rebound_is_measured_from_the_latest_news_sale(self):
        b = Broker(HELD, 0.0)
        run(b, FEB, news={UNI[1]: -5}); b.px[UNI[1]] = 104.0
        run(b, FEB + timedelta(days=1)); run(b, FEB + timedelta(days=2), news={UNI[1]: -5})
        self.assertEqual(run(b, FEB + timedelta(days=2, hours=20))[0], [])             # 104 is 0% above the last sale

    def test_buy_is_skipped_when_its_funding_sale_fails(self):
        b = Broker({**HELD, UNI[0]: 20}, 0.0); b.pos[UNI[20]] = 56; b.reject = {UNI[20]}
        sent, code, _ = run(b, DEC)
        self.assertEqual(sent, []); self.assertIn("order failed", code); self.assertGreaterEqual(b.cash, 0)

    def test_open_orders_are_not_doubled(self):
        b = Broker({s: q for s, q in HELD.items() if s != UNI[14]}, 9000.0); b.fill = False
        self.assertEqual(run(b, DEC)[0], [("buy", UNI[14])])
        self.assertEqual(run(b, DEC + timedelta(days=1))[0], [])

    def test_nothing_is_sent_if_the_market_closes_mid_run(self):
        b = Broker({s: q for s, q in HELD.items() if s != UNI[14]}, 9000.0); b.open = [True, False]
        self.assertEqual(run(b, DEC)[0], [])


class Splits(unittest.TestCase):
    """2026-12-27: paper accounts ignore splits, so the share count goes stale while the price changes."""
    S, DAY = UNI[2], date(2027, 2, 10)

    def split(self, ratio=4.0, price=25.0, day=DAY, cash=2000.0):
        b = Broker(HELD, cash, {self.S: price}); b.splits = {self.S: [(day, ratio)]}
        return b

    def test_emails_once_a_month_and_only_prints_after_that(self):
        b = self.split()
        sent, code, _ = run(b, FEB)
        self.assertEqual(sent, []); self.assertIn("split 4 for 1", code)
        sent, code, text = run(b, FEB + timedelta(minutes=30))
        self.assertEqual((sent, code), ([], None)); self.assertIn("split 4 for 1", text)
        self.assertIn("split 4 for 1", run(b, FEB + timedelta(days=28))[1])

    def test_never_blocks_the_bad_news_sell(self):
        for ratio, price in ((4.0, 25.0), (0.125, 800.0)):
            for now in (FEB, datetime(2027, 12, 1, 16, tzinfo=timezone.utc)):
                self.assertEqual(run(self.split(ratio, price), now, news={self.S: -6})[0], [("sell", self.S)])
        for where in ("recent_splits", "stale_after_split"):  # nor does a broken split check
            b = Broker(HELD, 2000.0)
            if where == "recent_splits":
                b.splits = ValueError("down")
            with mock.patch.object(bot, "stale_after_split", side_effect=TypeError):
                sent, code, _ = run(b, FEB, news={self.S: -6})
            self.assertEqual(sent, [("sell", self.S)]); self.assertIn("could not be checked", code)
        b = self.split(); b.alerts = Path("/nonexistent/alerts.json")  # nor an alert file that can't be written
        self.assertEqual(run(b, FEB, news={self.S: -6})[0], [("sell", self.S)])

    def test_december_leaves_the_stock_alone(self):
        dec = datetime(2026, 12, 29, 16, tzinfo=timezone.utc)
        for ratio, price in ((4.0, 25.0), (0.5, 200.0)):  # would top up / trim by the wrong count
            self.assertEqual(run(self.split(ratio, price, date(2026, 12, 29), 9000.0), dec)[0], [])
        b = self.split(day=date(2026, 12, 29)); b.pos[UNI[20]] = 56  # the rest of the rebalance goes on
        self.assertEqual(run(b, dec)[0], [("sell", UNI[20])])
        b = self.split(day=date(2026, 12, 29))  # no longer a target: still left alone, and no veto email each run
        run(b, dec, company={self.S: False})
        self.assertEqual(run(b, dec + timedelta(minutes=30), company={self.S: False})[1], None)

    def test_a_stale_count_does_not_resize_the_other_stocks(self):
        b = self.split(0.125, 800.0, date(2026, 12, 29), 9000.0)  # looks like $39k too much
        self.assertEqual(run(b, DEC)[0], [])

    def test_december_pauses_if_splits_cannot_be_checked(self):
        b = Broker({s: q for s, q in HELD.items() if s != UNI[14]}, 9000.0); b.splits = ValueError("down")
        self.assertEqual(run(b, DEC)[0], [])
        b.splits = {}
        self.assertEqual(run(b, DEC)[0], [("buy", UNI[14])])

    def test_rebound_price_follows_a_split(self):
        for ratio, flat, up in ((0.5, 200.0, 208.0), (4.0, 25.0, 26.0)):
            b = Broker(HELD, 2000.0); b.splits = {self.S: [(date(2027, 2, 11), ratio)]}
            run(b, FEB, news={self.S: -6}); b.px[self.S] = flat
            self.assertEqual(run(b, FEB + timedelta(days=1))[:2], ([], None))
            b.px[self.S] = up
            self.assertEqual(run(b, FEB + timedelta(days=1))[0], [("buy", self.S)])

    def test_only_a_stale_count_is_flagged(self):
        def order(side, qty, day):
            t = datetime(2027, *day, 16, tzinfo=timezone.utc)
            return NS(symbol="A", side=side, filled_qty=qty, filled_at=t, submitted_at=t)
        before, after, day = order("buy", 56, (2, 1)), order("buy", 56, (2, 10)), date(2027, 2, 10)
        stale = lambda orders, have, r=4.0: list(bot.stale_after_split({"A": [(day, r)]}, orders, {"A": have}))
        self.assertEqual(stale([before], 56), ["A"])
        self.assertEqual(stale([before], 224), [])                 # Alpaca support applied it
        self.assertEqual(stale([order("buy", 57, (2, 1))], 28, 0.5), [])  # applied, half share paid in cash
        self.assertEqual(stale([after], 56), [])                   # bought on the split day, at the new price
        self.assertEqual(stale([before, order("sell", 56, (2, 11)), order("buy", 200, (2, 12))], 200), [])  # closed and rebought
        self.assertEqual(stale([], 56), ["A"])                     # bought before the order history starts
        self.assertEqual(stale([before], 0), [])

    def test_alpaca_records_are_read(self):
        raw = {"forward_splits": [dict(symbol="WMT", ex_date="2024-02-26", new_rate=3, old_rate=1)],
               "reverse_splits": [dict(symbol="HON", ex_date="2026-06-29", new_rate=1, old_rate=2),
                                  dict(symbol="HON", ex_date="2027-06-29", new_rate=1, old_rate=2)]}
        with mock.patch.dict("os.environ", ALPACA_API_KEY="x", ALPACA_SECRET_KEY="x"), \
                mock.patch("alpaca.data.historical.corporate_actions.CorporateActionsClient.get_corporate_actions", return_value=raw):
            got = bot.recent_splits(["WMT", "HON"], date(2024, 1, 1), date(2026, 12, 28))
        self.assertEqual(got, {"WMT": [(date(2024, 2, 26), 3.0)], "HON": [(date(2026, 6, 29), 0.5)]})


class RebalanceReview(unittest.TestCase):
    """2026-12-27: after December nothing said that a target was missed or only partly bought."""
    JAN = datetime(2027, 1, 4, 14, 35, tzinfo=timezone.utc)

    def test_reports_once_and_trades_nothing(self):
        b = Broker({**HELD, UNI[2]: 20, UNI[20]: 56}, 9000.0); del b.pos[UNI[14]]
        sent, code, _ = run(b, self.JAN)
        self.assertEqual(sent, [])
        for words in (f"{UNI[14]} never bought", f"{UNI[2]} only", f"{UNI[20]} never sold"):
            self.assertIn(words, code)
        self.assertEqual(run(b, self.JAN + timedelta(minutes=30))[:2], ([], None))

    def test_quiet_when_all_went_well(self):
        for now in (DEC, self.JAN, FEB):
            self.assertEqual(run(Broker(HELD, 2500.0), now)[:2], ([], None))
        self.assertIn("finished as planned", run(Broker(HELD, 2500.0), self.JAN)[2])

    def test_a_january_fall_or_a_news_sale_is_not_a_miss(self):
        self.assertIsNone(run(Broker(HELD, 2500.0, {UNI[2]: 60.0}), self.JAN)[1])
        b = Broker(HELD, 2500.0); run(b, DEC, news={UNI[2]: -6})
        self.assertIsNone(run(b, self.JAN)[1])

    def test_waits_for_missing_data_but_not_forever(self):
        b = Broker({s: q for s, q in HELD.items() if s != UNI[14]}, 9000.0)
        self.assertIsNone(run(b, self.JAN, company={UNI[20]: None, UNI[14]: None})[1])
        self.assertIn("no data for", run(b, self.JAN + timedelta(days=4), gaps=[UNI[20]])[1])

    def test_a_failing_review_never_stops_a_sale(self):
        with mock.patch.object(bot, "rebalance_misses", side_effect=ValueError):
            sent, code, _ = run(Broker(HELD, 0.0), self.JAN, news={UNI[2]: -6})
        self.assertEqual(sent, [("sell", UNI[2])]); self.assertIn("review failed", code)


class PriceCheck(unittest.TestCase):
    def test_an_unadjusted_split_is_caught(self):
        idx = pd.bdate_range(end="2026-12-28", periods=200)
        closes = pd.DataFrame({"A": 100.0, "B": 100.0, "C": 100.0}, index=idx)
        rank = pd.Series({"A": -75.0, "B": 1.0, "C": 2.0})
        with mock.patch.object(bot, "alpaca_momentum", return_value={"A": 0.0, "B": 1.4}):
            self.assertEqual(bot.ranking_conflicts(closes, rank, 126, datetime(2026, 12, 1).date()), ["A", "C"])


class IdleCash(unittest.TestCase):
    """Money from a bad-news sale goes into SPY after the rebound period, and comes back in December."""

    def sold(self, extra=None):
        b = Broker({**HELD, **(extra or {})}, 2000.0)  # 2,000 is the crypto budget: parking must leave it
        self.assertEqual(run(b, FEB, news={UNI[1]: -6})[0], [("sell", UNI[1])])
        return b

    def test_waits_for_a_rebound_then_parks_once(self):
        b = self.sold()
        self.assertEqual(run(b, FEB + timedelta(days=4))[0], [])
        self.assertEqual(run(b, FEB + timedelta(days=6))[0], [("buy", "SPY")])
        self.assertEqual(b.pos["SPY"], 56); self.assertEqual(b.cash, 2000.0)
        for d in (6.1, 7, 30, 200):
            self.assertEqual(run(b, FEB + timedelta(days=d))[0], [])

    def test_a_bought_back_stock_is_not_parked(self):
        b = self.sold(); b.px[UNI[1]] = 104.0
        self.assertEqual(run(b, FEB + timedelta(days=1))[0], [("buy", UNI[1])])
        self.assertEqual(run(b, FEB + timedelta(days=7))[0], [])

    def test_december_sells_only_the_parked_shares(self):
        b = self.sold(extra={"SPY": 10})  # the user's own 10 shares
        run(b, FEB + timedelta(days=6)); self.assertEqual(b.pos["SPY"], 66)
        sent = run(b, datetime(2027, 12, 1, 16, tzinfo=timezone.utc))[0]
        self.assertEqual(sent, [("sell", "SPY"), ("buy", UNI[1])])
        self.assertEqual(b.pos["SPY"], 10); self.assertGreaterEqual(b.cash, 2000.0)
        self.assertEqual(run(b, datetime(2027, 12, 2, 16, tzinfo=timezone.utc))[0], [])

    def test_the_users_own_fund_shares_are_never_touched(self):
        b = Broker({**HELD, "SPY": 10}, 2500.0)
        for now in (DEC, FEB, datetime(2027, 12, 1, 16, tzinfo=timezone.utc)):
            self.assertNotIn("SPY", [s for _, s in run(b, now)[0]])

    def test_ordinary_cash_is_not_parked(self):
        self.assertEqual(run(Broker(HELD, 9000.0), FEB)[0], [])


class CompanyData(unittest.TestCase):
    def test_unreadable_data_is_not_a_pass(self):
        from signals import company_check
        with mock.patch("signals.yf.Ticker", side_effect=RuntimeError("429")):
            self.assertIsNone(company_check("AAPL", True, 0)[0])
        with mock.patch("signals.yf.Ticker", return_value=NS(info={})):
            self.assertIsNone(company_check("AAPL", True, 0)[0])


class EarlyNews(unittest.TestCase):
    def test_parse_keeps_new_important_filings_only(self):
        from early_news import parse
        rec = {"form": ["8-K", "4", "8-K", "8-K"], "items": ["2.02,9.01", "", "5.07", "5.02"],
               "acceptanceDateTime": [f"2026-12-2{d}T21:30:00.000Z" for d in (4, 3, 2, 1)],
               "accessionNumber": ["0-26-4", "0-26-3", "0-26-2", "0-26-1"], "primaryDocument": ["d.htm"] * 4}
        subs = {"cik": "0000320193", "filings": {"recent": rec}}
        got = parse("AAPL", subs, datetime(2026, 12, 21, 22, tzinfo=timezone.utc))
        self.assertEqual([(f["id"], f["kind"]) for f in got], [("0-26-4", "earnings")])

    def test_alerts_once_for_a_held_stock_after_a_quiet_first_check(self):
        import tempfile
        from pathlib import Path
        import early_news as en
        f = dict(id="0-26-9", symbol="AAPL", accepted_utc="2026-12-28T21:30:00Z", kind="earnings", url="u")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(en, "STATE", Path(d)), \
                mock.patch.object(en, "held_symbols", lambda: {"AAPL"}), mock.patch("sys.argv", ["early_news.py"]), \
                mock.patch.object(en, "fetch", side_effect=[([], []), ([f], []), ([f], [])]), \
                mock.patch.object(en.subprocess, "run") as alert, contextlib.redirect_stdout(io.StringIO()):
            en.main(); alert.assert_not_called()
            en.main(); alert.assert_called_once()
            en.main(); alert.assert_called_once()
            self.assertEqual(len((Path(d) / "early_news.csv").read_text().splitlines()), 2)

    def test_the_bot_never_reads_it(self):
        self.assertNotIn("early_news", (bot.HERE / "bot.py").read_text())


if __name__ == "__main__":
    unittest.main()
