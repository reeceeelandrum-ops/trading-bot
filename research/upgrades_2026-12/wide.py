import pickle, numpy as np, pandas as pd, json
P=pickle.load(open("prices.pkl","rb")); M=pickle.load(open("members.pkl","rb"))
LIVE=json.load(open("config.json"))["universe"]; LIVE=[s for s in LIVE if s not in ("NVDA","MU")]
COST=.001; ZERO={"SIVB","SBNY"}; rng=np.random.default_rng(1); R=[]; curves={}; cov=[]
for d in sorted(P):
    if P[d] is None: print("no data",d); continue
    o,c=P[d]; t=pd.Timestamp(d); i=c.index.searchsorted(t); end=c.index.searchsorted(t+pd.DateOffset(months=12))
    if i<128: continue
    full=end<len(c.index)-1 or d=="2025-12-01"
    if not full: continue
    end=min(end,len(c.index)-1)
    mem=[s for s in dict.fromkeys(M[d].sym.str.replace("-",".")) if s in c]
    mom=(c.iloc[i-1]/c.iloc[i-1-126]-1); op=o.iloc[i]
    ok=[s for s in mem if np.isfinite(mom[s]) and np.isfinite(op[s])]; cov.append((d,len(M[d]),len(ok)))
    win=c.iloc[i:end].copy()
    for s in win.columns:                       # stopped trading: cash at the last price; the two failed banks: nothing
        last=win[s].last_valid_index()
        if s in ZERO and last is not None and last<win.index[-1]: win.loc[win.index>last,s]=.0
    win=win.ffill(); rel=win/op; exit_=o.iloc[end].where(win.iloc[-1].eq(c.iloc[end-1]),win.iloc[-1])/op
    def port(ss):
        ss=[s for s in ss if np.isfinite(rel[s].iloc[-1])]; path=rel[ss].mean(axis=1)*(1-COST); return float(exit_[ss].mean()*(1-COST)**2-1),path
    rk=mom[ok].sort_values(ascending=False).index; lv=mom[[s for s in LIVE if s in ok]].sort_values(ascending=False).index
    row={"d":d}
    for n,ss in {"top15":rk[:15],"top30":rk[:30],"top50":rk[:50],"members EW":ok,"live 29 top15":lv[:15],"live 29 all":lv,"SPY":["SPY"]}.items():
        row[n],pt=port(ss); curves.setdefault((d[5:7],n),[]).append(pt)
    arr=exit_[ok].dropna().values; row["rand"]=[arr[rng.choice(len(arr),15,replace=False)].mean()*(1-COST)**2-1 for _ in range(1000)]
    R.append(row)
R=pd.DataFrame(R); print("members asked/usable:",cov[0],cov[len(cov)//2],cov[-1],"min share",round(min(b/a for _,a,b in cov),3))
names=["top15","top30","top50","members EW","live 29 top15","live 29 all","SPY"]
ann=lambda x:(np.prod(1+np.asarray(x))**(1/len(x))-1)*100
R["a"]=R.d.str[5:7]; R["y"]=R.d.str[:4].astype(int); mid="2021-06-01"
def summ(q): return pd.DataFrame({n:{a:ann(g[n]) for a,g in q.groupby("a")} for n in names}).T
for lab,q in [("ALL",R),("start before Jun 2021",R[R.d<mid]),("start Jun 2021 or later",R[R.d>=mid])]:
    s=summ(q); s["avg"]=s.mean(axis=1); print("\n"+lab,"(%/yr by anchor month; cohorts",len(q),")"); print(s.round(1).to_string())
print("\nworst drop, average of anchors:")
for n in names:
    z=[]
    for a in ["03","06","09","12"]:
        lvl,v=1.,[]
        for p in curves[(a,n)]: v+=list(lvl*p.values); lvl*=p.values[-1]
        v=np.array(v); z.append((v/np.maximum.accumulate(v)-1).min()*100)
    print(f"  {n:15s} {np.mean(z):6.1f}  (worst {min(z):.1f})")
for a,g in R.groupby("a"):
    rr=np.array(g.rand.tolist()); r=(np.prod(1+rr,axis=0)**(1/len(g))-1)*100; print("anchor",a,"random 15 median",round(np.median(r),1),"| top15 beats",round((ann(g.top15)>r).mean()*100),"%")
x=R[R.a=="12"]; print("\nDec cohorts, top15 minus members EW, pts:",dict(zip(x.d.str[:4],((x.top15-x["members EW"])*100).round(0))))
