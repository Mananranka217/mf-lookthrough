"""Build the analyzer dataset: canonical holdings + market-cap tags + NAV-based return/risk metrics.

Outputs data/analyzer.json, which the web page loads. Look-through aggregation and overlap are
recomputed in the browser so the user can change allocations; this script also computes the
equal-weight case so the numbers can be checked independently.
"""
import json, math, datetime as dt
from collections import defaultdict
import numpy as np
import pandas as pd
from scipy.optimize import brentq

RAW = json.load(open("data/holdings_raw.json"))
AS_OF_HOLD = "2026-11-30"
RF = 0.06  # annual risk-free assumption (approx. 91-day T-bill), editable in the page

# ---------- market cap categories (AMFI list, six months to 30 Jun 2026, effective 1 Aug 2026)
mc = pd.read_excel("data/mcap/am_jun26.xlsx", header=1)
mc.columns = ["sr", "name", "isin", "bse", "bse_mc", "nse", "nse_mc", "msei", "msei_mc", "avg_mc", "cat"]
mc = mc.dropna(subset=["isin"])
MCAP = {str(r["isin"]).strip(): {"cat": str(r["cat"]).replace(" Cap", ""), "rank": int(r["sr"]), "name": str(r["name"]).strip(),
                         "sym": (r["nse"] if isinstance(r["nse"], str) and r["nse"].strip() not in ("-", "") else r["bse"])}
        for _, r in mc.iterrows()}

# ---------- broad sectors from AMFI industries
SECTOR = {
    "Banks": "Financials", "Finance": "Financials", "Capital Markets": "Financials", "Insurance": "Financials",
    "Financial Technology (Fintech)": "Financials",
    "IT - Software": "Information Technology", "IT - Services": "Information Technology",
    "Computer Software: Prepackaged Software ##": "Information Technology",
    "Computer Software: Programming, Data Processing ##": "Information Technology",
    "Catalog/Specialty Distribution ##": "Consumer Discretionary",
    "Telecom - Services": "Telecom & Media", "Telecom - Equipment & Accessories": "Telecom & Media",
    "Entertainment": "Telecom & Media", "Movies & Entertainment ##": "Telecom & Media",
    "Automobiles": "Consumer Discretionary", "Auto Components": "Consumer Discretionary",
    "Consumer Durables": "Consumer Discretionary", "Retailing": "Consumer Discretionary",
    "Leisure Services": "Consumer Discretionary", "Textiles & Apparels": "Consumer Discretionary",
    "Other Consumer Services": "Consumer Discretionary",
    "Diversified FMCG": "Consumer Staples", "Food Products": "Consumer Staples", "Beverages": "Consumer Staples",
    "Personal Products": "Consumer Staples", "Household Products": "Consumer Staples",
    "Agricultural Food & other Products": "Consumer Staples",
    "Pharmaceuticals & Biotechnology": "Healthcare", "Healthcare Services": "Healthcare",
    "Healthcare Equipment & Supplies": "Healthcare",
    "Electrical Equipment": "Industrials", "Industrial Products": "Industrials", "Industrial Manufacturing": "Industrials",
    "Aerospace & Defense": "Industrials", "Construction": "Industrials", "Commercial Services & Supplies": "Industrials",
    "Agricultural, Commercial & Construction Vehicles": "Industrials", "Transport Services": "Industrials",
    "Transport Infrastructure": "Industrials", "Diversified": "Industrials",
    "Cement & Cement Products": "Materials", "Chemicals & Petrochemicals": "Materials", "Ferrous Metals": "Materials",
    "Non - Ferrous Metals": "Materials", "Diversified Metals": "Materials", "Minerals & Mining": "Materials",
    "Metals & Minerals Trading": "Materials", "Fertilizers & Agrochemicals": "Materials",
    "Paper, Forest & Jute Products": "Materials", "Other Construction Materials": "Materials",
    "Petroleum Products": "Energy", "Oil": "Energy", "Gas": "Energy", "Consumable Fuels": "Energy",
    "Power": "Utilities", "Other Utilities": "Utilities",
    "Realty": "Real Estate",
}

FUND_META = {  # category + AMC, for display
    "ppfas_flexi": ("Flexi Cap", "PPFAS"), "nippon_large": ("Large Cap", "Nippon India"),
    "tata_large": ("Large Cap", "Tata"), "dsp_largemid": ("Large & Mid Cap", "DSP"),
    "nippon_mid": ("Mid Cap", "Nippon India"), "dsp_mid": ("Mid Cap", "DSP"),
    "nippon_small": ("Small Cap", "Nippon India"), "tata_small": ("Small Cap", "Tata"),
    "nippon_multi": ("Multi Cap", "Nippon India"), "tata_digital": ("Sectoral - Technology", "Tata"),
}

stocks = {}  # isin -> canonical info
import re as _re
def _key(n):
    n = _re.sub(r"[^a-z0-9 ]", " ", str(n).lower())
    n = _re.sub(r"\b(limited|ltd|the|of|india|and|co|company|corporation|inc)\b", " ", n)
    return " ".join(n.split())
MC_BY_NAME = {}
for _isin, _m in MCAP.items():
    MC_BY_NAME.setdefault(_key(_m["name"]), _m)


def clean_name(n):
    n = " ".join(n.split())
    return n.title() if n.isupper() else n


for fid, f in RAW.items():
    for h in f["holdings"]:
        isin = h["isin"]
        if isin not in stocks:
            m = MCAP.get(isin) or (MC_BY_NAME.get(_key(h["name"])) if isin.startswith("IN") else None)
            if m:
                cat, name, sym = m["cat"], m["name"], m["sym"]
            elif not isin.startswith("IN"):
                cat, name, sym = "Foreign", clean_name(h["name"]), ""
            else:
                cat, name, sym = "New listing", clean_name(h["name"]), ""  # listed after the Jun-2026 AMFI window (or pre-IPO)
            ind = h["industry"] or "Other"
            stocks[isin] = {"name": name, "sym": sym if isinstance(sym, str) else "", "cap": cat,
                            "industry": ind.replace(" ##", ""), "sector": SECTOR.get(ind, "Other"),
                            "rank": m["rank"] if m else None}

funds = []
for fid, f in RAW.items():
    if fid == "nifty50":
        continue
    cat, amc = FUND_META[fid]
    funds.append({"id": fid, "name": f["name"], "code": f["code"], "category": cat, "amc": amc,
                  "equity_pct": f["equity_pct"],
                  "h": [[h["isin"], round(h["pct"], 3)] for h in f["holdings"]]})
bench_hold = [[h["isin"], round(h["pct"], 3)] for h in RAW["nifty50"]["holdings"]]

# ---------- NAV metrics
def load_nav(code):
    d = json.load(open(f"data/nav/{code}.json"))
    s = pd.Series({dt.datetime.strptime(x["date"], "%d-%m-%Y"): float(x["nav"]) for x in d["data"]}).sort_index()
    return s[s > 0]


BENCH_CODE = 120716  # UTI Nifty 50 Index Fund - Direct - Growth, proxy for Nifty 50 TRI
bench = load_nav(BENCH_CODE)
navs = {f["id"]: load_nav(f["code"]) for f in funds}
end = min([bench.index[-1]] + [s.index[-1] for s in navs.values()])  # common last NAV date


def at(s, d):
    """NAV on or before date d."""
    s2 = s[:d]
    return (s2.index[-1], s2.iloc[-1]) if len(s2) else (None, None)


def cagr(s, years):
    start = end - pd.DateOffset(years=years)
    if s.index[0] > start + pd.Timedelta(days=7):
        return None
    d0, v0 = at(s, start)
    d1, v1 = at(s, end)
    t = (d1 - d0).days / 365.25
    return (v1 / v0) ** (1 / t) - 1


def xirr(cfs):
    def npv(r):
        t0 = cfs[0][0]
        return sum(a / (1 + r) ** ((d - t0).days / 365.25) for d, a in cfs)
    return brentq(npv, -0.95, 5)


def sip_xirr(s, years=5, amt=10000):
    """Monthly SIP on the first NAV date of each month for `years`, valued at `end`."""
    start = end - pd.DateOffset(years=years)
    if s.index[0] > start + pd.Timedelta(days=7):
        return None, None, None
    units, cfs, invested = 0.0, [], 0
    months = pd.date_range(start.replace(day=1) + pd.offsets.MonthBegin(1), end, freq="MS")
    for m in months:
        after = s[m:]
        if not len(after):
            break
        d, v = after.index[0], after.iloc[0]
        if d > end:
            break
        units += amt / v
        invested += amt
        cfs.append((d, -amt))
    value = units * at(s, end)[1]
    cfs.append((end, value))
    return xirr(cfs), invested, value


def risk(s, b, years=3):
    start = end - pd.DateOffset(years=years)
    df = pd.concat([s, b], axis=1, keys=["f", "b"], sort=True).dropna()
    df = df[(df.index >= start) & (df.index <= end)]
    r = df.pct_change().dropna()
    ann = 252
    vol = r.f.std() * math.sqrt(ann)
    bvol = r.b.std() * math.sqrt(ann)
    cov = np.cov(r.f, r.b)
    beta = cov[0, 1] / cov[1, 1]
    corr = np.corrcoef(r.f, r.b)[0, 1]
    # annualised returns over the window (CAGR)
    t = (df.index[-1] - df.index[0]).days / 365.25
    fr = (df.f.iloc[-1] / df.f.iloc[0]) ** (1 / t) - 1
    br = (df.b.iloc[-1] / df.b.iloc[0]) ** (1 / t) - 1
    sharpe = (fr - RF) / vol
    down = r.f[r.f < 0].std() * math.sqrt(ann)
    sortino = (fr - RF) / down
    alpha = fr - (RF + beta * (br - RF))  # Jensen's alpha, annual
    te = (r.f - r.b).std() * math.sqrt(ann)
    ir = (fr - br) / te if te > 1e-9 else None
    # max drawdown over 5y window
    s5 = s[(s.index >= end - pd.DateOffset(years=5)) & (s.index <= end)]
    dd = (s5 / s5.cummax() - 1)
    mdd = dd.min()
    trough = dd.idxmin()
    peak = s5[:trough].idxmax()
    # monthly up/down capture over the window
    m = df.resample("ME").last().pct_change().dropna()
    up, dn = m[m.b > 0], m[m.b < 0]
    upc = (up.f.mean() / up.b.mean()) if len(up) else None
    dnc = (dn.f.mean() / dn.b.mean()) if len(dn) else None
    return {"vol": vol, "bench_vol": bvol, "beta": beta, "corr": corr, "sharpe": sharpe, "sortino": sortino,
            "alpha": alpha, "te": te, "ir": ir, "mdd": mdd, "mdd_peak": str(peak.date()), "mdd_trough": str(trough.date()),
            "up_capture": upc, "down_capture": dnc, "ret3": fr, "bench_ret3": br}


def metrics(s):
    out = {"nav": round(at(s, end)[1], 4), "inception_data": str(s.index[0].date())}
    for y in (1, 3, 5, 10):
        out[f"cagr{y}"] = cagr(s, y)
    x, inv, val = sip_xirr(s, 5)
    out.update({"sip_xirr5": x, "sip_invested5": inv, "sip_value5": val})
    return out


for f in funds:
    s = navs[f["id"]]
    f["m"] = metrics(s)
    f["r"] = risk(s, bench)
bench_m = metrics(bench)
bench_r = risk(bench, bench)

# monthly NAV series (month-end) for portfolio-level calculations in the page, last 10 years
def monthly(s):
    m = s[: end].resample("ME").last().dropna()
    m = m[m.index >= end - pd.DateOffset(years=10)]
    return {d.strftime("%Y-%m"): round(v, 4) for d, v in m.items()}

series = {f["id"]: monthly(navs[f["id"]]) for f in funds}
series["bench"] = monthly(bench)
# daily NAV for last 3 years (for portfolio volatility / drawdown in the page)
def daily(s, years=5):
    d = s[(s.index >= end - pd.DateOffset(years=years)) & (s.index <= end)]
    return {k.strftime("%Y-%m-%d"): round(v, 4) for k, v in d.items()}
dailyseries = {f["id"]: daily(navs[f["id"]]) for f in funds}
dailyseries["bench"] = daily(bench)

def rnd(o):
    if isinstance(o, float):
        return None if math.isnan(o) else round(o, 6)
    if isinstance(o, dict):
        return {k: rnd(v) for k, v in o.items()}
    if isinstance(o, list):
        return [rnd(v) for v in o]
    return o

out = {
    "as_of_holdings": AS_OF_HOLD, "as_of_nav": str(end.date()), "rf": RF,
    "bench": {"name": "Nifty 50 TRI (proxy: UTI Nifty 50 Index Fund - Direct)", "code": BENCH_CODE,
              "m": bench_m, "r": bench_r, "h": bench_hold},
    "stocks": stocks, "funds": funds, "monthly": series, "daily": dailyseries,
    "sources": {
        "holdings": "AMC monthly portfolio disclosures as on 30 Nov 2026 (PPFAS, Nippon India, DSP, Tata)",
        "mcap": "AMFI average market capitalisation, six months ended 30 Jun 2026 (effective 1 Aug 2026)",
        "nav": "AMFI NAV history via api.mfapi.in",
    },
}
json.dump(rnd(out), open("docs/data.json", "w"), separators=(",", ":"))

# ---------- equal-weight check printout
W = {f["id"]: 1 / len(funds) for f in funds}
agg = defaultdict(float)
for f in funds:
    for isin, p in f["h"]:
        agg[isin] += W[f["id"]] * p
top = sorted(agg.items(), key=lambda x: -x[1])[:15]
print("as of NAV", end.date(), "| unique stocks", len(agg), "| equity total %.2f" % sum(agg.values()))
for isin, p in top:
    held = sum(1 for f in funds if any(i == isin for i, _ in f["h"]))
    print(f"  {stocks[isin]['name'][:34]:34s} {p:5.2f}%  in {held} funds  {stocks[isin]['cap']}")
cap = defaultdict(float); sec = defaultdict(float)
for isin, p in agg.items():
    cap[stocks[isin]["cap"]] += p; sec[stocks[isin]["sector"]] += p
print("cap:", {k: round(v, 1) for k, v in cap.items()})
print("sector:", {k: round(v, 1) for k, v in sorted(sec.items(), key=lambda x: -x[1])})
print(f"{'fund':14s} {'1y':>6s} {'3y':>6s} {'5y':>6s} {'sipX5':>6s} {'vol':>5s} {'beta':>5s} {'shrp':>5s} {'alpha':>6s} {'mdd':>6s}")
for f in funds + [{"id": "BENCH", "m": bench_m, "r": bench_r}]:
    m, r = f["m"], f["r"]
    p = lambda v: f"{v*100:6.1f}" if v is not None else "   n/a"
    print(f"{f['id']:14s} {p(m['cagr1'])} {p(m['cagr3'])} {p(m['cagr5'])} {p(m['sip_xirr5'])} {r['vol']*100:5.1f} {r['beta']:5.2f} {r['sharpe']:5.2f} {p(r['alpha'])} {p(r['mdd'])}")
unk = [s for s in stocks.values() if s["cap"] == "New listing"]
print("not in AMFI list:", len(unk), [u["name"] for u in unk][:10])
print("sector Other:", [s["industry"] for s in stocks.values() if s["sector"] == "Other"])
