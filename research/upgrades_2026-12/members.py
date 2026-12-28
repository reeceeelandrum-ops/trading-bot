import requests, io, pandas as pd, pickle, time, re
s=requests.Session(); s.headers["User-Agent"]="trading-research-script/1.0"; out={}
for y in range(2016,2027):
    for m in (3,6,9,12):
        d=f"{y}-{m:02d}-01"
        if not "2016-09"<=d<="2026-12-01": continue
        r=s.get("https://en.wikipedia.org/w/api.php",params=dict(action="query",prop="revisions",titles="List of S&P 500 companies",rvlimit=1,rvdir="older",rvstart=d+"T00:00:00Z",rvprop="ids|timestamp",format="json"),timeout=30).json()
        rev=next(iter(r["query"]["pages"].values()))["revisions"][0]
        h=s.get("https://en.wikipedia.org/w/index.php",params=dict(oldid=rev["revid"]),timeout=30).text; time.sleep(.5)
        for t in pd.read_html(io.StringIO(h)):
            t.columns=[str(c) for c in t.columns]
            c=[x for x in t.columns if re.search("symbol|ticker",x,re.I)]
            if len(t)>450 and c: break
        else: print("NO TABLE",d); continue
        k=[x for x in t.columns if "CIK" in x]
        out[d]=pd.DataFrame({"sym":t[c[0]].astype(str).str.strip(),"cik":pd.to_numeric(t[k[0]],errors="coerce") if k else None})
        print(d,rev["timestamp"][:10],len(t),"cik" if k else "NO CIK",flush=True)
pickle.dump(out,open("members.pkl","wb"))
