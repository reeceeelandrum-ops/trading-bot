import pickle, numpy as np, pandas as pd
P=pickle.load(open("prices.pkl","rb")); M=pickle.load(open("members.pkl","rb")); E=pickle.load(open("earn.pkl","rb"))
ds=[d for d in sorted(P) if P[d] is not None]; maps={d:{int(k):s.replace("-",".") for s,k in zip(M[d].sym,M[d].cik) if pd.notna(k)} for d in ds}
C=.0005; H=20; ev=[]; parts=[]
rets={d:P[d][1].pct_change(fill_method=None) for d in ds}
for cik,L in E.items():
    for ts,_ in L:
        t=pd.Timestamp(ts).tz_convert("America/New_York"); day=pd.Timestamp(t.date()); k=[d for d in ds if pd.Timestamp(d)<=day]
        if not k or cik not in maps[k[-1]]: continue
        d=k[-1]; s=maps[d][cik]; o,c=P[d]
        if s not in c or day>pd.Timestamp(d)+pd.DateOffset(months=4): continue
        m=t.hour*60+t.minute; X=c.index
        if day in X and 570<=m<960: continue
        i=X.searchsorted(day,"left" if m<570 else "right")
        if i<130 or i+H>=len(X): continue
        O,K,S=o[s].iloc[i],c[s],c.SPY; g=(O/K.iloc[i-1]-1)-(o.SPY.iloc[i]/S.iloc[i-1]-1)
        if not np.isfinite(g): continue
        w=slice(i-126,i); a,b=rets[d][s].iloc[w],rets[d].SPY.iloc[w]; ok=a.notna(); beta=np.clip(np.cov(a[ok],b[ok])[0,1]/b[ok].var(),0,3) if ok.sum()>60 else 1
        r=rets[d][s].iloc[i:i+H].copy(); q=rets[d].SPY.iloc[i:i+H].copy(); r.iloc[0]=K.iloc[i]/O-1; q.iloc[0]=S.iloc[i]/o.SPY.iloc[i]-1
        r=r.fillna(0); ex=r-beta*q; ev.append((X[i],s,g,(1+r).prod()-(1+q).prod())); parts.append((len(ev)-1,ex))
V=pd.DataFrame(ev,columns=["day","sym","gap","car"]); dup=V.duplicated(["day","sym"]); print("events",len(V),"companies",V.sym.nunique(),V.day.min().date(),V.day.max().date())
def cal(mask,sign=1,lo=None,hi=None):
    f=[]
    for i,ex in parts:
        if not mask[i] or dup[i]: continue
        e=ex*sign; e=e.copy(); e.iloc[0]-=C; e.iloc[-1]-=C; f.append(e)
    z=pd.concat(f).groupby(level=0).mean()
    if lo: z=z[z.index>=lo]
    if hi: z=z[z.index<hi]
    return f"n={len(f):5d}  {z.mean()*2100:+.2f}% per 21 days  t={z.mean()/z.std()*len(z)**.5:+.1f}  days={len(z)}"
up=(V.gap>.03).values
print("PRIMARY up gaps >3%, after costs:",cal(up)); print("  before Jun 2021:",cal(up,hi="2021-06-01")); print("  from Jun 2021: ",cal(up,lo="2021-06-01"))
print("secondary: up >2%",cal((V.gap>.02).values)); print("secondary: up >5%",cal((V.gap>.05).values)); print("secondary: up >8%",cal((V.gap>.08).values)); print("secondary: down <-3% (short, info only)",cal((V.gap<-.03).values,-1))
u=V[up&~dup]; print("simple average 20-day return over SPY, up gaps:",round(u.car.mean()*100,2),"% median",round(u.car.median()*100,2))
