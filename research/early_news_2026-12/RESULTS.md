# Can we profit from reading SEC filings before the news? (2026-12-27)

50 large companies, 8-K filings since 2016. Verdict: **earlier, but not tradable at our speed.** Alert only.

- Filings led the bot's news feed by a median ~30 min for earnings, but only 42 of 111 could be matched, by keyword.
- Day 1 is open to close of the first session after the filing. Returns are minus SPY, signed by the opening gap.
- Best cell: earnings gaps over 3% drifted another +0.76% over 20 days (t=2.4). It is one of ~27 cells, its windows
  overlap (so t is overstated) and the companies are today's winners. An idea to test properly, not a rule.
- A deal filing's first-day move partly reversed (t=-2.3): same caution.

```
{'other news': 2607, 'earnings': 2334, 'executives': 1469, 'routine': 1341, 'deals': 487}

LEAD: earnings filings 111 matched 42
minutes news came AFTER filing (negative = news first): {0.1: 14.2, 0.25: 22.4, 0.5: 29.7, 0.75: 85.8, 0.9: 238.2} filing first: 0.93
     sym         min                                                                                 h
3    CRM   25.066667                               Salesforce Reports Fiscal Q3 2027 Financial Results
2    CAT  449.800000  Caterpillar Raises Full-Year Revenue Outlook Following Record Second-Quarter Res
23  META   87.966667                                   Meta Issues Third Quarter 2026 Revenue Guidance
39  INTC   22.316667               Intel Reports Q2 2026 Financial Results Exceeding Analyst Estimates
17   NKE   16.450000                               NIKE, Inc. Reports Fiscal Q1 2027 Financial Results
29  NFLX  179.916667                                         Netflix Reports Q3 2026 Financial Results

AFTER-HOURS FILINGS: abs gap by next open, then extra move in same direction vs SPY, open to close
             kind    n  avg gap %           day 1          5 days         20 days
         earnings 2249       3.50 -0.03% (t -0.5) +0.10% (t +0.9) +0.15% (t +0.7)
       executives 1239       0.66 +0.08% (t +1.9) +0.22% (t +1.9) -0.19% (t -0.7)
            deals  416       0.81 -0.20% (t -2.3) +0.10% (t +0.5) +0.42% (t +0.9)
       other news 2002       0.69 -0.02% (t -0.5) -0.06% (t -0.7) -0.06% (t -0.4)
earnings, gap >3%  974       6.34 +0.04% (t +0.4) +0.38% (t +2.1) +0.76% (t +2.4)
        2016-2020  382       5.88 +0.12% (t +0.7) +0.50% (t +1.7) +0.76% (t +1.6)
        2021-2026  592       6.64 -0.01% (t -0.1) +0.31% (t +1.3) +0.76% (t +1.8)
     up gaps only  517       6.35 -0.11% (t -0.8) +0.35% (t +1.4) +1.03% (t +2.4)
   down gaps only  457       6.33 +0.24% (t +1.8) +0.41% (t +1.7) +0.59% (t +1.4)

MARKET-HOURS FILINGS since 2021: n 261 of 271
avg abs move %: {'before': 0.136, 'first2': 0.087, '1to5': 0.121, '1to30': 0.279, '30to60': 0.213}
continuation 1to5: +0.006% t=+0.5 n=260
continuation 1to30: +0.021% t=+0.7 n=260
continuation 30to60: +0.005% t=+0.3 n=260
```
