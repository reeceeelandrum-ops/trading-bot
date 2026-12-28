import json, time, requests, pickle, pandas as pd
from concurrent.futures import ThreadPoolExecutor
M=pickle.load(open("members.pkl","rb")); old=set(json.load(open("research/early_news_2026-12/filings.json")))
ciks={}
for d,m in M.items():
    for s,c in zip(m.sym,m.cik):
        if pd.notna(c): ciks.setdefault(int(c),set()).add(s)
skip={c for c,ss in ciks.items() if ss&(old|{"FB","GOOG","XOM"})}; todo=[c for c in ciks if c not in skip]; print(len(ciks),"companies, excluded",len(skip),flush=True)
s=requests.Session(); s.headers["User-Agent"]="trading-research-script/1.0"
def rows(b): return [(t,i) for f,t,i in zip(b["form"],b["acceptanceDateTime"],b["items"]) if f=="8-K" and "2.02" in i and t>="2016-08"]
def one(c):
    try:
        r=s.get(f"https://data.sec.gov/submissions/CIK{c:010d}.json",timeout=30); time.sleep(.35)
        if r.status_code!=200: return c,r.status_code
        j=r.json(); got=rows(j["filings"]["recent"])
        for f in j["filings"]["files"]:
            if f["filingTo"]>="2016-08-01":
                q=s.get("https://data.sec.gov/submissions/"+f["name"],timeout=30); time.sleep(.35); got+=rows(q.json())
        return c,got
    except Exception as e: return c,type(e).__name__
with ThreadPoolExecutor(3) as ex: out=dict(ex.map(one,todo))
bad={c:v for c,v in out.items() if not isinstance(v,list)}; print("failed",len(bad),list(bad.items())[:5]); good={c:v for c,v in out.items() if isinstance(v,list)}
print(len(good),"companies",sum(map(len,good.values())),"earnings 8-Ks"); pickle.dump(good,open("earn.pkl","wb"))
