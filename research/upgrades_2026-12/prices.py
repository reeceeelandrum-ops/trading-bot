"""One 26-month window of daily bars per quarterly snapshot, symbols resolved as of that date."""
import os, pickle, pandas as pd, sys
from concurrent.futures import ThreadPoolExecutor
from dotenv import load_dotenv; load_dotenv(".env")
from alpaca.data.historical.stock import StockHistoricalDataClient as C
from alpaca.data.requests import StockBarsRequest as R
from alpaca.data.timeframe import TimeFrame as T
c=C(os.environ["ALPACA_API_KEY"],os.environ["ALPACA_SECRET_KEY"]); M=pickle.load(open("members.pkl","rb"))
def one(d):
    t=pd.Timestamp(d); syms=sorted(set(M[d].sym.str.replace("-",".")))+["SPY"]
    get=lambda q:c.get_stock_bars(R(symbol_or_symbols=q,timeframe=T.Day,start=t-pd.DateOffset(months=8),end=min(t+pd.DateOffset(months=12,days=10),pd.Timestamp("2026-12-25")),adjustment="all",asof=d)).df
    try: b=get(syms)
    except Exception as e: print(d,"ERR",str(e)[:150],flush=True); return d,None
    b=b.reset_index(); b["day"]=b.timestamp.dt.tz_convert("America/New_York").dt.normalize().dt.tz_localize(None)
    o,cl=(b.pivot(index="day",columns="symbol",values=k) for k in ("open","close"))
    print(d,len(syms),"asked",cl.shape[1],"got; missing",sorted(set(syms)-set(cl.columns))[:12],flush=True)
    return d,(o,cl)
with ThreadPoolExecutor(3) as ex: P=dict(ex.map(one,sorted(M)))
pickle.dump(P,open("prices.pkl","wb"))
