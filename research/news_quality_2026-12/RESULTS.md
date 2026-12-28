# News scorer rebuild: results (2026-12-27)

| | Old scorer | New scorer |
|---|---|---|
| Headlines scored negative, unseen period (Apr 29 to Oct 28, 8,335 headlines) | 411 | about 187 |
| Really bad news about that company, sample of 100 read by Claude | about 55% | about 80% on first test, about 90% after fixes |
| Stock-days at the -4 sell line | 27 (10 stocks) | 0 |
| Made-up disasters (bankruptcy, fraud charges, fleet grounding, restatement) reach -4 | not tested | yes, 5 of 5 |

- **Mark 1:** borderline on the first look. The 90% is optimistic: rules were changed after reading test headlines. One reader, no blind check.
- **Marks 2 and 3:** met. No stock-day reached -4, so there was none to read.
- **Returns (not a pass mark):** May 27 to Dec 26, the old scorer gave 9 separate sale signals (more than 10 days apart). Those stocks
  then did +0.4 points vs SPY over 5 days and +1.3 over 20, so the sales would have been needless. Nine is too few to say more.
- **Verdict: adopted** as a correctness fix. It avoids false alarms; it is not evidence that news predicts returns.
- **Limits:** no real disaster happened to these stocks in the data, so catching one is shown only on made-up headlines. It reads headlines, not
  articles, so unusual wording can be missed. Counts moved slightly after the last wording fixes.

Reproduce the new scorer's event study with `news_backtest.py` (delete `.cache/news` first for fresh headlines).

## Correction, later on 2026-12-27
An attack on this scorer with 183 deliberately hard invented headlines showed the results above were too generous.
- It "sold" on 18 of 21 harmless sets (mostly somebody else's disaster) and missed 24 of 37 real-disaster sets. "5 of 5" was on headlines I wrote.
- "No real disaster happened to these stocks in the data" is wrong: the cache holds an NVDA one (CEO resignation, federal probes, delayed 10-Q), scored no lower than -2.
- Fixed: the company must be the subject or target of the severe phrase; minor topics alone stop at -3. Same sets now: 0 of 23 harmless sold, 10 of 38 disasters missed
  (mostly hacks, recalls and product scandals). These sets were used while tuning, so that is a best case.
- 24 fresh headlines, written by the same author and tried once before any change: 12 of 12 disasters flagged, 3 of 12 harmless ones misread (then fixed).
- Real headlines (10,540): 1 severe hit, no stock near -4. So the disaster rule has still never been proven on a real event.
- New second opinion: a news sale also needs the price 5% below its highest close of the last 5 sessions. The 5% is a judgement, not a tested value.
