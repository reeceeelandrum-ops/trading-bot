"""Whole-run tests: the real bot.main() against a fake broker, prices, news and company data.

Each case is a failure reproduced on 2026-12-27 by an adversarial bug hunt. No network is used.
"""
import contextlib
import io
import unittest
from datetime import datetime, timedelta, timezone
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

    def price(self, s):
        return self.px.get(s, 100.0)

    def get_account(self):
        return NS(cash=self.cash, equity=self.cash + sum(q * self.price(s) for s, q in self.pos.items()), account_number="X")

    def get_clock(self):
        return NS(is_open=self.open.pop(0) if len(self.open) > 1 else self.open[0])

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


def run(broker, now, news=None, company=None, gaps=(), crypto_error=None, conflicts=()):
    """Run the bot once. Returns (orders sent this run, exit message or None, printed text)."""
    broker.now, before = now, len(broker.orders)
    company, news = company or {}, news or {}
    idx = pd.bdate_range(end=now.date(), periods=418)
    n = np.arange(418)[::-1]
    closes = pd.DataFrame({s: 100 * np.exp(-n * (0.0015 - 0.0001 * i)) for i, s in enumerate(UNI)}, index=idx)
    closes[list(gaps)] = np.nan

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now

    class News:
        def __init__(self, days):
            self.cache = {}

        def score(self, sym):
            return news.get(sym, 0), []

    def coins(symbols, days):
        if crypto_error:
            raise crypto_error
        return pd.DataFrame({s: np.full(60, 100.0) for s in symbols}, index=pd.date_range(end=now.date(), periods=60))

    fakes = dict(ranking_conflicts=lambda *a: list(conflicts), datetime=Clock, load_dotenv=lambda *a: None, get_trading_client=lambda: broker, NewsScorer=News,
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
