"""After a news sale on some day Jan-Nov, hold until the next December: cash vs SPY vs the next-ranked stock (live 29 list)."""
import sys; sys.path.insert(0,".")
import numpy as np, pandas as pd, backtest as bt
from bot import load_config
u=load_config()["universe"]; bt.START="2016-01-01"; o,c=bt.download(u+["SPY"])
mom=(c[u]/c[u].shift(126)-1).shift(1); D=c.index
dec=[D[(D.year==y)&(D.month==12)][0] for y in range(2016,2027)]; rows=[]
for a,b in zip(dec,dec[1:]):
    nxt=mom.loc[a].sort_values(ascending=False).index[15]; ss=mom.loc[a].sort_values(ascending=False).index[:15]
    for m in range(1,12):
        q=D[(D>a)&(D.month==m)]; t=q[0]
        f=lambda s:o.at[b,s]/o.at[t,s]*(.9995**2)-1
        rows.append((a.year,m,f("SPY"),f(nxt),np.mean([f(s) for s in ss])))
R=pd.DataFrame(rows,columns=["y","m","SPY","next","kept"]); Y=R.groupby("y").mean()
print((Y[["SPY","next","kept"]]*100).round(1).to_string())
for n,x in [("SPY - cash",Y.SPY),("next stock - cash",Y.next),("next stock - SPY",Y.next-Y.SPY)]: print(f"{n:20s} mean {x.mean()*100:+.1f}%  sd {x.std()*100:.1f}  t {x.mean()/x.std()*len(x)**.5:+.1f}  positive years {(x>0).sum()}/{len(x)}  effect on account per sale {x.mean()/15*100:+.2f}%")
