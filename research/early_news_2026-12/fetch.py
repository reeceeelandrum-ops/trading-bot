"""Early-news study, 2026-12-27. Run from the repo root: fetch.py, then study.py. Results: RESULTS.md."""
import json, time, requests, pathlib
# CIKs from memory: each is accepted only if SEC's own record lists the ticker
CIK = dict(AAPL=320193,AMGN=318154,AMZN=1018724,AXP=4962,BA=12927,CAT=18230,CRM=1108524,CSCO=858877,CVX=93410,DIS=1744489,
 GS=886982,HD=354950,HON=773840,IBM=51143,JNJ=200406,JPM=19617,KO=21344,MCD=63908,MMM=66740,MRK=310158,MSFT=789019,NKE=320187,
 NVDA=1045810,PG=80424,SHW=89800,TRV=86312,UNH=731766,V=1403161,VZ=732712,WMT=104169,
 GOOGL=1652044,META=1326801,TSLA=1318605,AVGO=1730168,LLY=59478,XOM=34088,MA=1141391,COST=909832,NFLX=1065280,ORCL=1341439,
 AMD=2488,BAC=70858,ABBV=1551152,PEP=77476,ADBE=796343,INTC=50863,QCOM=804328,PFE=78003,T=732717,WFC=72971,MU=723125)
s = requests.Session(); s.headers["User-Agent"] = "trading-research-script/1.0"; out = {}
def rows(b): return [dict(form=f, t=t, items=i, acc=a, doc=d) for f,t,i,a,d in zip(b["form"],b["acceptanceDateTime"],b["items"],b["accessionNumber"],b["primaryDocument"]) if f in ("8-K","8-K/A")]
for sym,c in CIK.items():
    r = s.get(f"https://data.sec.gov/submissions/CIK{c:010d}.json", timeout=30); time.sleep(.2)
    if r.status_code != 200: print(sym, r.status_code); continue
    j = r.json()
    if sym not in j["tickers"]: print("REJECT", sym, j["name"], j["tickers"]); continue
    got = rows(j["filings"]["recent"])
    for f in j["filings"]["files"]:
        if f["filingTo"] >= "2016-01-01":
            q = s.get("https://data.sec.gov/submissions/"+f["name"], timeout=30); time.sleep(.2)
            if q.ok: got += rows(q.json())
    out[sym] = [g for g in got if g["t"] >= "2016"]
json.dump(out, open("research/early_news_2026-12/filings.json","w")); print(len(out), "companies", sum(map(len,out.values())), "8-Ks")
print([ (g["t"],g["items"]) for g in out["AAPL"][:4]])
