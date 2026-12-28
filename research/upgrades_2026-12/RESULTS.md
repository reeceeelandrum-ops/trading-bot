# Results, 2026-12-27 (rules fixed beforehand in PLAN.md)

Run from the repo root: members, prices, wide, filings, drift, idle (`fetch.py` of the early-news study first).

**A. Wider list: NOT ADOPTED.** Passed: beat equal-weight members by 5.4 points a year, and random picks. Failed: only 1.7 points better than the
live rule (needed 2), 4.4 points a year WORSE before June 2021, and a drop 5.5 points deeper than SPY's (limit 5). Note the live 29-stock list is
made of companies that are in the Dow today, so its past results are flattered; the wide list has no such help. Tracked, not traded, in `scoreboard.py`.
Known data faults: some spin-offs are not adjusted (WRK, AA, DLPH, DWDP, ARNC, RTX, TGNA). Company checks were left out: no historical data.

**B. Earnings drift: REJECTED.** On 658 companies not looked at before, buying after 3%+ upward gaps made -0.06% a month after costs (t = -0.2).
The +0.76% seen earlier in 50 companies was luck.

**C. Idle cash: SPY adopted** (`park_symbol`).

```
ALL (%/yr by anchor month; cohorts 38 )
                 03    06    09    12   avg
top15          19.8  14.2  17.3  16.8  17.0
top30          16.7  12.8  14.1  12.6  14.0
top50          15.2  13.4  11.8  12.3  13.2
members EW     10.9  12.0  12.0  11.4  11.6
live 29 top15  15.3  13.8  15.8  16.2  15.3
live 29 all    14.5  14.9  15.8  15.3  15.1
SPY            13.9  15.0  14.9  14.3  14.5

start before Jun 2021 (%/yr by anchor month; cohorts 19 )
                 03    06    09    12   avg
top15          14.2  12.9  12.2  21.8  15.3
top30          14.1  11.9  13.7  16.4  14.0
top50          15.3  11.1  12.9  16.7  14.0
members EW     12.1  15.6  14.9  13.9  14.1
live 29 top15  18.5  18.2  21.4  20.7  19.7
live 29 all    15.9  20.1  20.4  18.7  18.8
SPY            14.5  16.7  17.6  17.7  16.6

start Jun 2021 or later (%/yr by anchor month; cohorts 19 )
                 03    06    09    12   avg
top15          27.1  15.2  22.7  12.0  19.3
top30          20.1  13.5  14.4   8.8  14.2
top50          15.0  15.3  10.7   8.1  12.3
members EW      9.3   9.2   9.3   8.9   9.2
live 29 top15  11.5  10.4  10.6  12.0  11.1
live 29 all    12.9  10.9  11.3  12.0  11.8
SPY            13.1  13.6  12.3  11.0  12.5

worst drop, average of anchors:
  top15            -39.4  (worst -46.1)
  top30            -34.8  (worst -39.7)
  top50            -34.2  (worst -35.9)
  members EW       -39.2  (worst -39.9)
  live 29 top15    -31.6  (worst -33.1)
  live 29 all      -32.6  (worst -33.4)
  SPY              -33.9  (worst -34.3)
anchor 03 random 15 median 10.6 | top15 beats 100 %
anchor 06 random 15 median 11.7 | top15 beats 80 %
anchor 09 random 15 median 11.6 | top15 beats 97 %
anchor 12 random 15 median 11.0 | top15 beats 98 %

Dec cohorts, top15 minus members EW, pts: {'2016': 6.0, '2017': -7.0, '2018': -6.0, '2019': 33.0, '2020': 19.0, '2021': -22.0, '2022': 1.0, '2023': 19.0, '2024': 5.0, '2025': 24.0}


events 18430 companies 665 2016-09-01 2026-11-25
PRIMARY up gaps >3%, after costs: n= 3237  -0.06% per 21 days  t=-0.2  days=2569
  before Jun 2021: n= 3237  -0.46% per 21 days  t=-0.9  days=1178
  from Jun 2021:  n= 3237  +0.28% per 21 days  t=+0.6  days=1391
secondary: up >2% n= 4546  -0.27% per 21 days  t=-0.9  days=2577
secondary: up >5% n= 1714  -0.02% per 21 days  t=-0.1  days=2508
secondary: up >8% n=  658  -0.82% per 21 days  t=-1.3  days=2189
secondary: down <-3% (short, info only) n= 3472  +0.28% per 21 days  t=+0.8  days=2592
simple average 20-day return over SPY, up gaps: 0.18 % median -0.09

```
