"""Early-news study, 2026-12-27. Run from the repo root: fetch.py, then study.py. Results: RESULTS.md."""
import json, re, os, time, numpy as np, pandas as pd, yfinance as yf
from datetime import timedelta
from dotenv import load_dotenv; load_dotenv(".env")
from alpaca.data.historical.news import NewsClient
from alpaca.data.requests import NewsRequest, StockBarsRequest
from alpaca.data.historical.stock import StockHistoricalDataClient
from alpaca.data.timeframe import TimeFrame
from alpaca.data.enums import DataFeed
K=(os.environ["ALPACA_API_KEY"],os.environ["ALPACA_SECRET_KEY"])
F=json.load(open("research/early_news_2026-12/filings.json")); ev=pd.DataFrame([dict(sym=s,**g) for s,v in F.items() for g in v if g["form"]=="8-K"])
ev["t"]=pd.to_datetime(ev.t,utc=True); ev["ny"]=ev.t.dt.tz_convert("America/New_York")
ev["kind"]=np.select([ev["items"].str.contains("2.02"),ev["items"].str.contains("5.02"),ev["items"].str.contains("1.01|2.01"),ev["items"].str.contains("7.01|8.01")],["earnings","executives","deals","other news"],"routine")
print(ev.kind.value_counts().to_dict())
# 1. lead over Alpaca's feed, recent earnings filings
nc=NewsClient(*K); pat=re.compile(r"\bEPS\b|earnings|\bsales\b|revenue|\bQ[1-4]\b",re.I); lead=[]
rec=ev[(ev.kind=="earnings")&(ev.t>="2026-06-10")]
for _,e in rec.iterrows():
    try: it=nc.get_news(NewsRequest(symbols=e.sym,start=e.t-timedelta(hours=3),end=e.t+timedelta(hours=12),limit=50,sort="asc")).data["news"]
    except Exception as x: continue
    h=[n for n in it if len(n.symbols)<=3 and pat.search(n.headline) and not re.search("preview|ahead of|expect|what to|options|before|here's how",n.headline,re.I)]
    if h:
        n=min(h,key=lambda n:n.created_at); lead.append((e.sym,(n.created_at-e.t).total_seconds()/60,n.headline[:80]))
L=pd.DataFrame(lead,columns=["sym","min","h"]); print("\nLEAD: earnings filings",len(rec),"matched",len(L)); print("minutes news came AFTER filing (negative = news first):",L["min"].quantile([.1,.25,.5,.75,.9]).round(1).to_dict(),"filing first:",round((L["min"]>0).mean(),2)); print(L.sample(min(6,len(L)),random_state=1).to_string())
# 2. filings outside market hours: gap vs what is left from the next open
syms=sorted(ev.sym.unique()); d=yf.download(syms+["SPY"],start="2015-12-01",auto_adjust=True,progress=False,threads=False); O,C=d["Open"],d["Close"]; days=C["SPY"].dropna().index; R=[]
for _,e in ev[ev.kind!="routine"].iterrows():
    m=e.ny.hour*60+e.ny.minute; day=pd.Timestamp(e.ny.date())
    if day in days and 570<=m<960: continue
    i=days.searchsorted(day,"left" if m<570 else "right")
    if i<1 or i+20>=len(days): continue
    f=lambda a,b: a[e.sym].iloc[0] if 0 else None
    o,c,pc=O[e.sym],C[e.sym],C[e.sym].shift(1); x=days[i]; 
    ab=lambda j:(c[days[i+j]]/o[x]-1)-(C.SPY[days[i+j]]/O.SPY[x]-1)
    g=(o[x]/c[days[i-1]]-1)-(O.SPY[x]/C.SPY[days[i-1]]-1)
    R.append((x,e.sym,e.kind,g,ab(0),ab(4),ab(19)))
R=pd.DataFrame(R,columns="day sym kind gap d1 d5 d20".split()).dropna().drop_duplicates(["day","sym"])
def show(q,name):
    s=np.sign(q.gap); r=[name,len(q),round(q.gap.abs().mean()*100,2)]
    for k in ["d1","d5","d20"]:
        v=(q[k]*s).groupby(q.day).mean(); r+= [f"{v.mean()*100:+.2f}% (t {v.mean()/v.std()*len(v)**.5:+.1f})"]
    return r
T=[]
for k in ["earnings","executives","deals","other news"]:
    q=R[R.kind==k]; T.append(show(q,k)); 
q=R[(R.kind=="earnings")&(R.gap.abs()>.03)]; T.append(show(q,"earnings, gap >3%")); T.append(show(q[q.day<"2021"],"  2016-2020")); T.append(show(q[q.day>="2021"],"  2021-2026")); T.append(show(q[q.gap>0],"  up gaps only")); T.append(show(q[q.gap<0],"  down gaps only"))
print("\nAFTER-HOURS FILINGS: abs gap by next open, then extra move in same direction vs SPY, open to close"); print(pd.DataFrame(T,columns=["kind","n","avg gap %","day 1","5 days","20 days"]).to_string(index=False))
# 3. filings during market hours: minute bars
sc=StockHistoricalDataClient(*K); m=ev.ny.dt.hour*60+ev.ny.dt.minute; I=ev[(ev.kind!="routine")&(m>=580)&(m<=900)&(ev.t>="2021")&(ev.ny.dt.weekday<5)]; M=[]
for _,e in I.iterrows():
    try: b=sc.get_stock_bars(StockBarsRequest(symbol_or_symbols=[e.sym,"SPY"],timeframe=TimeFrame.Minute,start=e.t-timedelta(minutes=12),end=e.t+timedelta(minutes=62),feed=DataFeed.IEX)).df
    except Exception: continue
    try:
        p={s:b.loc[s].close for s in (e.sym,"SPY")}; at=lambda s,k:p[s][p[s].index<=e.t.floor("min")+timedelta(minutes=k)].iloc[-1]
        ab=lambda a,z:(at(e.sym,z)/at(e.sym,a)-1)-(at("SPY",z)/at("SPY",a)-1)
        M.append((e.kind,ab(-6,-1),ab(-1,1),ab(1,5),ab(1,30),ab(30,60)))
    except Exception: pass
M=pd.DataFrame(M,columns=["kind","before","first2","1to5","1to30","30to60"]); s=np.sign(M.first2)
print("\nMARKET-HOURS FILINGS since 2021: n",len(M),"of",len(I)); print("avg abs move %:",(M.drop(columns="kind").abs().mean()*100).round(3).to_dict())
for k in ["1to5","1to30","30to60"]:
    v=M[k]*s; v=v[s!=0]; print(f"continuation {k}: {v.mean()*100:+.3f}% t={v.mean()/v.std()*len(v)**.5:+.1f} n={len(v)}")
