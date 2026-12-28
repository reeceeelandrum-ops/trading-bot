# CLAUDE.md — trading bot rulebook

Read this before changing anything. This repo runs a rule-based bot on an **Alpaca paper account**
via GitHub Actions (cron every 15 minutes plus 4 fixed weekday
market-hour runs; GitHub actually fires it only ~1–4 times a day, so check `gh run list` for in-session runs).
**Since 2026-12-12 the main driver is `session_keeper.py`** (`.github/workflows/session-keeper.yml`): one morning cron start
waits for the open, dispatches the bot every 30 min until the close (dispatched runs start at once, unlike cron), and hands
off to a fresh keeper before GitHub's 6-hour job limit. Alpaca reads in `bot.py` retry network errors (`retry`; never orders). It is public: never commit keys, account numbers, balances or
personal paths.

## What the bot does (source of truth: `config.json` + `bot.py`)
- **Stocks:** monthly momentum. Rank the `universe` by return over `momentum_lookback_days` to the end
  of last month; the top `max_positions` that pass the company check are the month's targets.
  Equal dollars per stock (`stock_dollars: "auto"`), top up below 80%, trim above 125%,
  sell stocks that leave the targets. Buys wait out earnings (`earnings_blackout_days`).
  The news buy-block (`news_block_buy_score`) is **off** (null) since 2026-11-19: it skipped stocks
  that then beat the average (`news_backtest.py`).
- **From 2026-12-01 — long-term mode** (a dated entry in `config.json` → `changes`, applied by `load_config`):
  top 15, ranked once a year in December (`rebalance_months: 12`, anchor `2026-12`), and the bot HOLDS in
  between: no trims, top-ups or new buys outside a rebalance month (`rebalance_schedule`). Very-bad-news sell
  and rebound buy-back still run any time. Sizing uses only what the bot manages (excludes hands_off and any
  other position the user bought). Chosen by the user from `backtest_longterm.py` (2026-11-20).
- **Crypto:** `crypto.symbols` on a daily SMA `short_window`/`long_window` trend with `buffer_pct`.
- **Idle cash (since 2026-12-27):** between rebalances, money from a bad-news sale that hasn't been bought back within `reentry_days` goes into
  `park_symbol` (SPY), and is sold back to cash in the next rebalance month (`parking_state`, `plan_parking`; orders tagged `park-`). It never
  touches SPY shares the user bought. Tested on 2016–2025: SPY beat cash by 9.3% on average (9 of 10 years), the next-ranked stock by only 4.9% (7 of 10).
- **Every run:** very-bad-news sell (`news_sell_score`, a rare safety valve with no proven edge), rebound buy-back (`reentry_*`), cash never below
  `min_cash` (0 since 2026-12-05 at the user's request: buys may use all cash, never margin; the backtests
  were always fully invested, so live now matches them), never touch positions outside the bot's lists or on the `hands_off` list (the user's
  own holdings, e.g. NVDA and MU; sizing leaves them out since 2026-12-01), at most one buy and one sell per
  symbol per day.

## How changes are made (the quant loop)
1. **State the hypothesis** and where it comes from (paper, book, observation).
2. **Backtest it** against the live rules and buy-and-hold SPY: `backtest.py`, `backtest_grid.py`,
   `backtest_volscale.py`, `news_backtest.py`. Signals use completed bars only; fills at next open;
   include slippage. Report return, worst drop, return/risk, trades, and both test periods.
3. **Count your trials.** Every variant tried is a draw from noise; prefer settings that work across
   neighbouring parameters and periods over the single best cell (Bailey & López de Prado, deflated
   Sharpe / probability of backtest overfitting). Record each experiment in the experiment log.
4. **Adopt only what holds up**, then paper-trade it and review; never tune on the last few weeks.
5. **Verify against the broker.** After any live change, confirm orders and positions via the Alpaca
   API, not just the bot's log.

## Already tested — don't re-propose without new evidence
One-page summary of what is known, believed and unknown: `wiki/bot-brain.md` in the vault. Wiki technique pages are ideas, never evidence.
SPY golden-cross and 200-day regime filters; 15–25% trailing stops; 12-month and 12-1 momentum
(no better than 6-month); 5 vs 8 vs 10 vs 15 positions (10, then top-15 yearly from 2026-12-01); monthly vs quarterly vs yearly rebalancing (`backtest_longterm.py`); crypto 50/200 cross;
post-earnings drift on 658 companies (nothing after costs); S&P 500 top-15 momentum (2026-12-27: better than random, but failed its pass rules);
volatility-managed momentum (12–20% targets); keyword news buy-block (hurt); bigger crypto budget ($2,500 / $5,000 per coin: gain all from 2017–2021). Details in the experiment log.

## Lessons from other AI trading agents (2026-11 research)
- Live LLM trading contests (Alpha Arena season 1, LiveTradeBench) mostly lost money; the losers
  over-traded and over-leveraged, and benchmark-smart models were not better traders. Keep the LLM
  as researcher/engineer, keep decisions in tested rules.
- Multi-agent "trading firm" designs (TradingAgents) report strong short-window results that others
  question (look-ahead from pretraining). Useful idea: an independent risk check with veto power.

## Evidence status (keep honest)
- 2026-11-19 residual-edge-analyzer (`research/residual_edge_2026-11/`): top-10 momentum's alpha vs SPY
  +2.8%/yr, t=0.95; vs equal-weight Dow +0.7%/yr. Most of the backtest edge is market + Dow exposure.
  Treat the strategy as unproven until out-of-sample (live paper) data says otherwise.
- 2026-11-19: early-event scanner added as a **logging-only** experiment (`scanner_eval.py`); it has no
  influence on trades until it beats SPY on ≥30 graded predictions and passes a backtest + the user's OK.
- 2026-12-27 random-pick test (`backtest_randompick.py`): the live rule beat 65% (2016+) and 72% (2019+) of 1,000 random 15-stock picks from
  the same universe; averaged over all 12 anchor months, only 60% and 50%. That is what luck looks like: no demonstrated stock-picking skill.
  Two researched replacements (risk-adjusted 12-1; low-volatility then 12-1) were not reliably better. Not adopted.
- 2026-12-27 wider-list test (`research/upgrades_2026-12/`), the first without hindsight in the stock list: the bot's ranking applied to actual
  S&P 500 members made +17.0%/yr (average of 4 anchors, 2016+) vs +11.6% for all members and +14.5% for SPY, but it trailed SPY before mid-2021
  and leaned on a few huge winners. Today's-Dow universes flatter every older backtest here. `scoreboard.py` tracks it untraded; don't trade it before 2027-12-01.
- 2026-12-27 early-news study (`research/early_news_2026-12/`): SEC 8-Ks beat the bot's news feed by ~30 min on earnings, but the move is
  over by the next open, or within a minute in session. `early_news.py` alerts and logs only; `bot.py` must never read it.

## Lessons from my own mistakes (keep adding)
- **2026-11-19 — churned on day one.** Changed the rules (5 → 10 positions) hours after the first buys,
  so the bot trimmed fresh positions at a small loss (−$54). Rule changes take effect at the next
  monthly rebalance unless they fix a bug or a risk problem; decide the full setup before first trades.
- **2026-11-19 — promised data I hadn't checked.** Said Alpaca news went back to 2015; on this plan it
  covers ~7 months. Probe a data source's range before planning a test around it.
- **2026-11-19 — bugs caught by hand, late** (dry-run crash on unlimited cash, misleading crypto cash
  message, event-study counting). Every rule now has a test in `tests/test_rules.py`, and GitHub runs
  them before each trading run; a failing test blocks trading. Add a test with every rule change.
- **2026-11-19 — a protection caused churn.** Excluding hands-off holdings from sizing made the
  user's $15k NVDA buy shrink every bot target, so all 10 positions sat at the trim line. Caught by
  simulating the next day before the open. Simulate the next session after ANY change, including
  changes made to protect something.
- **2026-11-20 — a protection silently changed the strategy.** Putting NVDA on `hands_off` also removed it from
  the investable universe, so the bot can never pick it and every backtest since ran on 29 stocks (live-rule
  backtest fell from +18.5%/yr to +15.5%/yr, 2016+). Spotted only because two runs disagreed. Any config change
  must state its effect on the universe and be re-backtested; a test now pins the universe size.
- **2026-11-20 — a report printed the wrong number.** The daily Obsidian note's "Top of the bot's ranking"
  shows each stock's SMA trend gap (`gap_pct`), not its 6-month momentum (`momentum_pct`), so MRK
  (−0.62%) appeared to out-rank TRV (+3.83%). Order was right, numbers were not; no trading effect.
  Spot-check every report number against the field it claims to show.
- **2026-11-27 — the docs promised a schedule GitHub doesn't keep.** CLAUDE.md and the skill say the bot runs every 15
  minutes; the run list shows GitHub fires the cron about once an hour (3 runs inside the 3.5-hour half-day session).
  No trade was missed today, but a news sell or rebound can lag ~1 hour. Check claimed cadences against `gh run list`.
- **2026-11-28 — a backtest ran on a smaller universe without saying so.** yfinance returned no data for UNH, so the
  sector-cap test's 2019+ rows ran on 28 stocks (live rule +13.3%/yr instead of +14.3%). Caught from the download warning, re-run.
  `backtest.download` now stops when any symbol is missing (test in `tests/test_rules.py`). Read every warning in backtest output.
- **2026-12-01 — I under-rated a known risk.** On 11-27 I wrote that GitHub's ~hourly cron meant "no trade missed, a news
  sell can lag ~1 hour". From Nov 28 the cron fell to 2–4 runs a day and fired zero times inside the Nov 30 and Dec 1 sessions,
  so the dated Dec 1 long-term switch (16 trades) did not happen. December stays a rebalance window, so it runs at the next
  in-session run, but it could slip out of December. GitHub gives no timing guarantee and no alert for skipped runs: check
  for in-session runs every day, and confirm any dated switch at the broker the same day.
- **2026-12-02 — a log section was mislabelled and I read past it.** `bot.py` prints every stock's news lines straight after
  the `Crypto checks:` heading (no heading of their own), so AMGN/JNJ/PG/HD/JPM headlines look like crypto checks. No trading
  effect. I had read these logs daily since Nov 19 without noticing. Read section headings in logs as claims to check, like numbers.
- **2026-12-03 — my news scorer blames the wrong company.** Alpaca tags a broker's research notes with the broker's ticker,
  so "JPMorgan Chase Downgrades Moog" scored −1 for JPM, and the keyword "fraud" scored "Visa Reports Holiday Fraud Prevention
  Data" −1 for V. The live very-bad-news sell and the 11-19 news test both count these. No trade effect (a sell needs −4 in 3 days).
  Before trusting a headline score, check which company the headline is about.
  Fixed 2026-12-05: `is_broker_note` drops JPM/GS notes about other companies, and only fraud accusations score
  (tests in `NewsAttribution`). Over 14 days this changed 4 scores (AXP, GS, JPM, V), all false negatives/positives.
- **2026-12-07 — my backup trigger has the same weak spot as the thing it backs up.** The Mac timer added Dec 5 (`com.tradingbot.kick`, weekdays
  7:20 and 11:50 PT, starts a live run) worked at 7:21, but at 11:50 the lid was closed, the Mac was only half-awake and GitHub was
  unreachable, so nothing ran and nothing alerted. GitHub's own cron fired once in the session, so there were no runs after 11:22 ET.
  Today's pre-market briefing died the same way. A laptop timer is a bonus, not a guarantee: check `kick.log` and `gh run list` daily.
- **2026-12-07 — my daily return numbers came from the wrong prices.** Replaying every fill against official closes gives +0.68% for Nov 27
  (I logged +1.08%) and −0.69% for Dec 1 (I logged −0.49%). Also, Alpaca's `unrealized_intraday_pl` counts shares bought today as if held
  since yesterday's close, so it is wrong on any day with buys. Compute daily P/L from fills and official closes, not broker fields.
- **2026-12-08 — the backup trigger tries once and gives up.** The 11:50 PT Mac trigger failed for the second day running: the lid had closed at
  11:22, the job fired at 11:53 during a 2-second background wake, GitHub was unreachable, and `kick.sh` has no retry and no alert. The 7:20 PT
  trigger got through, but also during a 2-second wake, so that success was partly luck. No runs after 12:01 ET; no trade missed. A trigger
  needs retries and an alert on failure; one success doesn't show it is reliable. Fixed 2026-12-12: `kick.sh` tries 6 times
  5 min apart and shows a Mac notification if all fail; the session keeper is now the main driver, the Mac a bonus.
- **2026-12-12 — the backtest behind a decision didn't match the live schedule.** `backtest_longterm.py`, which the user's 11-20 choice
  of yearly rebalancing rests on, started its yearly cycle in the first month after the lookback (July), while live rebalances in
  December. Re-run in `backtest_rebalfreq.py`: only 0.2–0.3 pts/yr apart, so the decision stands, but the anchor month alone moves
  yearly results by 3–4 pts/yr. When a backtest backs a live rule, check that its dates and schedule match the config (test in `RebalanceAnchor`).
- **2026-12-14 — the fix for unreliable cron was started by cron.** The session keeper's first live day: none of its 5 cron starts
  fired, so it never ran (GitHub fired the bot's own cron once, before the open). The bot ran in-session only twice, both from the Mac
  (10:31 and 15:02 ET); no trade missed. The only test before go-live was a manual weekend dispatch, which never exercised the cron
  start. A fix for an unreliable trigger must not start from that same trigger: test the real start path before relying on it.
- **2026-12-15 — "never fired" was really "fired about 20 hours late".** Yesterday I wrote that none of the session keeper's 5 cron starts fired; this morning's plan then said "a cron start fired at 08:34 UTC". The first cron is 11:11 UTC, so the 08:34 and 10:18 starts can only be Monday's; all five fit Monday's times 20–22 h late. Today's full coverage (14 keeper runs, 09:32–15:55 ET) was therefore luck. A start landing between the close and midnight New York time just stops, and Monday has no Sunday cron to arrive late. Compare each run's start time with its cron time before saying a schedule worked or failed. Fixed 2026-12-27: starts added at 03:17 and 05:17 UTC, since delays are typically 6–9 h. A ~21 h delay still misses the open.
- **2026-12-19 — a lesson and its test sat uncommitted for a week.** The 2026-12-12 lesson (backtest anchor month) and its
  `RebalanceAnchor` test were written to `CLAUDE.md` and `tests/test_rules.py` but never committed, while later lessons were. So GitHub
  never ran that test before trading. Found from `git status` during the Dec 19 weekly review. A lesson isn't recorded until it is committed:
  check `git status` at the end of every routine that edits the repo, and list anything left uncommitted in its report.
- **2026-12-21 — "6 tries, 5 minutes apart" was really 3 tries over 5 hours.** The Dec 12 fix says `kick.sh` retries 6 times 5 min apart.
  Its `sleep 300` pauses while the Mac sleeps, so today's 11:50 PT trigger tried at 11:55, 13:14 (both: GitHub unreachable) and 17:03 PT,
  after the close; it was still waiting to try again hours later and no alert had fired. With the keeper's first start 9 h late (20:11 UTC),
  the bot had no run from 10:58 to 15:12 ET; no trade was missed. Describe a retry by when it actually fires, not by its sleep value, and give
  a trigger a deadline (stop at the close). Fix proposed to the user, not applied.
- **2026-12-22 — the news scorer counts a different company with a similar name.** Both of MRK's scored headlines today (+1 and −1) were about Merck KGaA, a separate German company. They cancelled out, so no trade effect, but the Dec 5 fix (`is_broker_note`) only covers JPM and GS broker notes, so real bad news at Merck KGaA would push MRK toward the −4 sell. After fixing one wrong-company case, look for the others. `test_merck_kgaa_is_not_merck` records it as an expected failure (a plain failing test would block trading); remove that marker in the same commit as the fix, or the suite fails. Fixed 2026-12-27: now in `signals.OTHER_COMPANY` (add other same-name companies there).
- **2026-12-23 — the scanner grader trusts Yahoo to have every trading day.** Yahoo returned no Dec 22 row for any symbol I tried, though it had one last night. `scanner_eval.grade` counts sessions from Yahoo's rows, so a missing day makes it exit a day late, or enter a day late if the gap is the entry day, with no warning. Nothing has been graded yet, so no result is wrong, but both open predictions' data can be affected. Compare price data with the Alpaca calendar before counting days. `test_grade_refuses_a_missing_session` records it as an expected failure (remove that marker in the same commit as the fix). Fixed 2026-12-27: `grade` counts sessions from the NYSE calendar and refuses to grade across a gap.
- **2026-12-24 — "committed" isn't "running on GitHub".** The Dec 19 lesson says a lesson isn't recorded until it is committed, because GitHub never
  ran the uncommitted `RebalanceAnchor` test. I then committed that test (Dec 21) but it was never pushed, so GitHub still runs 37 tests and this
  Mac 40. All three missing ones (`RebalanceAnchor`, Merck KGaA, missing session) sit in 3 unpushed commits. No trade effect. A test protects
  trading only once it is on `origin/main`: check `git status -sb` for "ahead", and compare the test count in the latest run log with the local one.
  Pushing needs the user's OK.
- **2026-12-26 — the crypto budget is not actually set aside.** `stock_dollars` subtracts the $2,000 crypto budget when sizing, but stock buys may spend cash down to `min_cash` (0 since Dec 5), and holdings inside the 80–125% band aren't trimmed, so a rebalance can leave no cash for the coins and the buy is "skipped". In `backtest_cryptobudget.py` the live $1,000 rule wanted a coin but lacked the cash on 1,670 coin-days (2016+). No live effect yet: both coins are in downtrends and cash is above $2,000. My first run also showed 0 crypto trades at $1,000, and that zero is what exposed it: check the trade count of every backtest row before reading its return. `test_stock_buys_leave_the_crypto_budget` records it as an expected failure (remove that marker in the same commit as the fix). Fixed 2026-12-27: stock buys leave the unspent crypto budget alone.
- **2026-12-27 — the safety check could block the emergency exit.** `risk_check` (Dec 12) vetoed a very-bad-news sell when the stock had crashed 25%+
  or had no price, the very cases it exists for, and a holding that dropped out of the live targets lost its news sell altogether. An
  adversarial bug hunt found seven such faults (also: one bad Yahoo response swapping whole positions in December, crypto data errors
  cancelling stock orders, rebounds while news is still bad, buys funded by sales that failed, doubled open orders). None had fired live.
  My tests covered single functions, not whole runs: `tests/test_full_run.py` now drives `bot.main()` against a fake broker. For every guard, test what it must let through.
- **2026-12-27 — I compared the bot with SPY from different starting prices.** I priced SPY at the Nov 19 close (715.87) though the bot bought
  around 13:07 ET, with SPY near 721–722, so I overstated the bot's lag: about $1,260, not $2,090. Benchmark each buy from the minute it filled.
- **2026-12-27 — the news score mostly counted noise.** On unseen headlines the old keyword scorer reached the -4 sell line on 27 stock-days, mostly from
  small price-target trims and repeated law-firm adverts; 9 separate needless sales in 7 months. I had fixed misreads one at a time for five weeks
  without reading a whole sample. When a second misread turns up, read 100. Rebuilt (`signals.classify`, `combine`): a topic counts once, only severe
  news counts twice, the headline must name the company. Every new stock in the universe needs an entry in `signals.COMPANY` (test in `NewsScorerRebuild`).
- **2026-12-27 — I graded my own homework.** I said the rebuilt news scorer caught disasters "5 of 5", using five I wrote myself. A helper told to break it did so within minutes:
  it sold on other companies' disasters and missed a fleet grounding. The tests had passed. Have a separate attacker try new inputs before calling a guard safe.
- **2026-12-27 — I promised an email I hadn't seen arrive.** I said GitHub would email about filings; keeper-started runs belong to `github-actions[bot]`, so it may not. I also blamed the
  Mac's battery for a stuck timer; launchd was holding back interval timers, and calendar times are the fix being tried. Call an alert working only after it has arrived.
- **Judge results against the market, not zero.** A red day when SPY is −2% is not a strategy failure;
  compare to SPY over months, not days.

## Safety limits added 2026-12-27 (from comparing with other bots)
- At most 3 bad-news sells a day (`max_news_sells`): 15 at once means faulty scores, or a crash a person should look at.
- A rebalance pauses if Yahoo's and Alpaca's 6-month returns differ by over 5 points for any stock (`ranking_conflicts`).
- A bot order the broker rejected, expired or canceled fails the next run once, so GitHub emails; the bot then retries.
- Library versions are pinned in `requirements.txt`. Yahoo changes can break an old `yfinance`: update it, run the tests, dry-run, then push.
- A bad-news sell also needs the price `news_sell_min_drop_pct` (5) below its highest close of the last 5 sessions (`price_has_fallen`); a missing price or an ignored split
  doesn't block it. The 5 is a judgement, untested: no news sale has ever happened. If news can't be read, the run fails (= alert) and rebounds wait.
- Paper accounts ignore stock splits (Alpaca staff forum replies). `stale_after_split` spots it: the bot then won't trim, top up or buy back that stock, still sells it on
  very bad news, and alerts monthly until support fixes the count. Not detected: spin-offs, mergers, renames, stock dividends.
- `rebalance_misses` reports on January 1-12 what December left undone. A stock with missing data that pauses the rebalance is alerted once a month.
- `alerts.json` (GitHub cache) remembers which alerts were sent. If it is lost, alerts repeat; they never go silent.

## Monitoring
- `scoreboard.py` (run by `obsidian_sync.py`, daily): the bot vs SPY, an equal split of its list and SPMO, same dollars at the same minutes.
  The pass marks in it were fixed on 2026-12-28 and are judged on 2027-12-01. Never loosen them after seeing results.
- `watchdog.py` (Mac, weekdays 7:35, 9:35, 11:35 PT): alerts and runs `kick.sh` if the bot hasn't run. Useless while the Mac sleeps.
- A failed bot run opens a GitHub issue mentioning the owner (last step of `trading-bot.yml`), or comments on the open one: GitHub's own failure emails may not reach the owner for keeper-started runs.
- `early_news.py --cloud` (GitHub, after every bot run, looks back 4 days): opens one issue per filing, only if a held company files a bankruptcy, unreliable-accounts or
  cyberattack 8-K. It runs after trading and can't affect it.
- `office_page.py` + `office_template.html`: the private "corner office" dashboard page, written to `dashboard_data/` (gitignored: it shows balances).
- `scoreboard.LEADERS` (Berkshire, GVIP, GURU, NANC, GOP, ARKK): copying famous investors, tracked from 2026-12-24 and never traded. Copying was rejected in #11 and #12.
- `news_brief.py`: ranked overnight filings and headlines for the pre-market routine. Read-only.
- `early_news.py` (Mac, every 10 minutes): SEC filing alerts. Logs in `~/.trading-bot/`.

## Safety
- GitHub disables scheduled workflows on a public repo after 60 days with no commits. In long-term mode
  commits can stop: keep at least one commit a month (e.g. the experiment log) or the bot silently stops.
- `TradingClient(..., paper=True)` only. Never switch to a live account.
- Third-party skills or scripts that touch keys must be read in full before use.
- Commit with the GitHub no-reply identity configured in this repo.
