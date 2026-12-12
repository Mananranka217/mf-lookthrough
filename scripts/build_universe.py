"""Build the data for the universal portfolio page (docs/app/).

Outputs (in docs/app/data/):
  schemes.json  every open-ended scheme on AMFI: code, name, plan, option, ISINs, category, AMC, latest NAV,
                holdings id (if we have its portfolio) and the growth-option code used for returns
  nav.json      month-end NAVs (Nov 2021 .. Nov 2026, plus the latest NAV) for growth options of
                equity-oriented schemes
  holdings.json portfolios (equity lines only, % of net assets) for every scheme of the covered fund houses,
                stock master (name, sector, industry, AMFI market-cap class) and the Nifty 50 benchmark
"""
import json, re, glob, difflib, datetime as dt, os
from collections import defaultdict
import openpyxl
import pandas as pd

OUT = os.environ.get("OUT", "docs/app/data")
os.makedirs(OUT, exist_ok=True)

# ---------------- scheme master from AMFI NAVAll ----------------
def simple_cat(h):
    m = re.search(r"\((.*)\)\s*$", h)
    c = m.group(1) if m else h
    c = re.sub(r"^(Equity Schemes?|Hybrid Schemes?|Other Scheme|Solution Oriented Schemes?\s*\**|Income/Debt Oriented Schemes|Debt Scheme|Index Funds|Exchange Traded Funds \(ETFs\))\s*-\s*", "", c).strip()
    return c

def asset_class(h):
    h = h.lower()
    if "debt" in h or "income" in h or "gilt" in h or "liquid" in h or "money market" in h or "overnight" in h:
        return "debt"
    if "gold" in h or "silver" in h:
        return "commodity"
    if "hybrid" in h or "arbitrage" in h or "equity savings" in h or "asset allocation" in h or "balanced" in h:
        return "hybrid"
    if "fof" in h or "fund of funds" in h or "overseas" in h:
        return "fof"
    return "equity"

schemes = []
cat_hdr = amc = None
for line in open("navall.txt", encoding="utf-8", errors="ignore"):
    l = line.strip()
    if not l or l.startswith("Scheme Code"):
        continue
    if ";" not in l:
        if re.match(r"^(Open Ended|Close Ended|Interval)", l):
            cat_hdr = l
        else:
            amc = l
        continue
    if not cat_hdr or not cat_hdr.startswith("Open Ended"):
        continue
    p = l.split(";")
    if len(p) < 8:
        continue
    code, i1, i2, name, plan, opt, nav, date = p[:8]
    try:
        navf = float(nav)
    except ValueError:
        continue
    isins = [x.strip() for x in (i1, i2) if x.strip() and x.strip() != "-"]
    schemes.append({"c": int(code), "n": " ".join(name.split()), "p": plan.strip(), "o": opt.strip(), "i": isins,
                    "k": simple_cat(cat_hdr), "a": asset_class(cat_hdr), "m": amc, "v": navf, "d": date})
print("schemes:", len(schemes))

# growth sibling for returns (IDCW options' NAVs drop at each payout, so they understate returns)
def base_key(s):
    return (s["m"], s["n"].lower(), "direct" if "direct" in s["p"].lower() else "regular")
growth = {}
for s in schemes:
    if "growth" in s["o"].lower() or "growth" in s["n"].lower():
        growth.setdefault(base_key(s), s["c"])
for s in schemes:
    s["g"] = growth.get(base_key(s), s["c"])

# ---------------- month-end NAVs ----------------
need = {s["g"] for s in schemes if s["a"] in ("equity", "hybrid", "fof", "commodity")}
months = []
navm = defaultdict(dict)
for f in sorted(glob.glob("data/navhist/20*.txt")):
    ym = os.path.basename(f)[:7]
    months.append(ym)
    last = {}
    for line in open(f, encoding="utf-8", errors="ignore"):
        p = line.strip().split(";")
        if len(p) < 8 or not p[0].isdigit():
            continue
        c = int(p[0])
        if c not in need:
            continue
        try:
            v = float(p[6]); d = dt.datetime.strptime(p[7], "%d-%b-%Y")
        except ValueError:
            continue
        if c not in last or d > last[c][0]:
            last[c] = (d, v)
    for c, (d, v) in last.items():
        navm[c][ym] = v
months = sorted(set(months))
from collections import Counter
dates_seen = Counter(s["d"] for s in schemes)
latest_date = dt.datetime.strptime(dates_seen.most_common(1)[0][0], "%d-%b-%Y")   # the date most schemes report
labels = months + [latest_date.strftime("%Y-%m-%d")]
by_code = {s["c"]: s for s in schemes}
def fresh(s):  # use a scheme's latest NAV if it is within a week of the common date
    return abs((dt.datetime.strptime(s["d"], "%d-%b-%Y") - latest_date).days) <= 7
nav_out = {}
for c in need:
    row = [navm[c].get(m) for m in months] + [by_code[c]["v"] if c in by_code and fresh(by_code[c]) else None]
    if sum(v is not None for v in row) >= 2:
        nav_out[str(c)] = [round(v, 4) if v is not None else None for v in row]
print("nav series:", len(nav_out), "months:", len(labels))

# ---------------- holdings from fund-house workbooks ----------------
ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
def is_eq(isin):
    if not ISIN_RE.match(isin):
        return False
    if isin.startswith("IN"):
        return isin.startswith("INE") and isin[7:9] in {"01", "02", "03", "04", "05"}
    return True

def cols_of(header):
    h = [str(c or "").lower().replace("\n", " ") for c in header]
    def pick(*keys):
        for i, t in enumerate(h):
            if any(k in t for k in keys):
                return i
    return {"isin": pick("isin"), "name": pick("name of the instrument", "name of instrument", "name of the inst", "instrument", "company", "issuer"),
            "ind": pick("industry"), "pct": pick("% to net", "% to nav", "% of net", "% to aum", "net assets")}

def sheet_title(rows):
    for r in rows[:6]:
        for c in r:
            t = str(c or "").strip()
            if len(t) < 6 or t.lower() == "index" or "portfolio" in t.lower()[:20]:
                continue
            if re.search(r"fund|etf|bees|plan|scheme", t, re.I):
                t = re.sub(r"^RLMF\d+\s+", "", t)
                t = t.split("(")[0].strip()
                return t
    return None

def parse_ws(ws):
    rows = list(ws.iter_rows(values_only=True))
    title = sheet_title(rows)
    try:
        hi = next(i for i, r in enumerate(rows) if any(str(c or "").strip().upper() in ("ISIN", "ISIN CODE") for c in r))
    except StopIteration:
        return title, []
    cl = cols_of(rows[hi])
    if cl["isin"] is None or cl["pct"] is None:
        return title, []
    out = {}
    for r in rows[hi + 1:]:
        if cl["isin"] >= len(r):
            continue
        isin = str(r[cl["isin"]] or "").strip().upper()
        if not is_eq(isin):
            continue
        try:
            pct = float(r[cl["pct"]])
        except (TypeError, ValueError):
            continue
        nm = str(r[cl["name"]] or "").strip() if cl["name"] is not None else ""
        ind = str(r[cl["ind"]] or "").strip() if cl["ind"] is not None else ""
        if isin in out:
            out[isin]["pct"] += pct
        else:
            out[isin] = {"isin": isin, "name": nm, "ind": ind, "pct": pct}
    h = list(out.values())
    tot = sum(x["pct"] for x in h)
    sc = 100 if 0 < tot <= 1.5 else 1
    for x in h:
        x["pct"] *= sc
    return title, h

BOOKS = [("PPFAS", f) for f in sorted(glob.glob("data/hold/ppfas*.xlsx"))] + [
    ("Nippon India", "data/hold/nippon.xlsx"), ("Tata", "data/hold/tata.xlsx"),
    ("DSP", "data/hold/dsp/DSP Equity ISIN Portfolio as on 30 Nov 2026.xlsx")]
AMC_OF = {"PPFAS": "PPFAS Mutual Fund", "Nippon India": "Nippon India Mutual Fund", "Tata": "Tata Mutual Fund", "DSP": "DSP Mutual Fund"}

def norm(n):
    n = re.sub(r"\(.*?\)", " ", n).lower().replace("&", " and ")
    n = re.sub(r"\b(fund|plan|scheme|the|an|open ended|open-ended)\b", " ", n)
    return re.sub(r"[^a-z0-9]", "", n)

ports = {}          # pid -> list of [isin, pct]
port_title = {}
stockinfo = {}
for short, path in BOOKS:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    for wsn in wb.sheetnames:
        title, h = parse_ws(wb[wsn])
        eq = sum(x["pct"] for x in h)
        if not title or eq < 5:
            continue
        pid = f"{short}:{wsn}"
        ports[pid] = [[x["isin"], round(x["pct"], 3)] for x in sorted(h, key=lambda x: -x["pct"])]
        port_title[pid] = (short, title)
        for x in h:
            stockinfo.setdefault(x["isin"], x)
print("portfolios parsed:", len(ports))

# match portfolios to AMFI schemes of the same fund house
amc_names = {s["m"] for s in schemes}
def amc_full(short):
    for a in amc_names:
        if a and a.lower().startswith(short.lower()):
            return a
    return AMC_OF[short]
matched = 0
pid_by_norm = defaultdict(dict)
for pid, (short, title) in port_title.items():
    pid_by_norm[amc_full(short)][norm(title)] = pid
unmatched_ports = set(ports)
for s in schemes:
    table = pid_by_norm.get(s["m"])
    if not table:
        continue
    k = norm(s["n"])
    pid = table.get(k)
    if not pid:
        cand = difflib.get_close_matches(k, list(table), n=1, cutoff=0.92)
        pid = table[cand[0]] if cand else None
    if pid:
        s["h"] = pid; matched += 1; unmatched_ports.discard(pid)
print("scheme codes with own holdings:", matched)
print("portfolios not matched to any AMFI scheme:", [port_title[p][1] for p in sorted(unmatched_ports)][:25])

# index equivalence: any fund house's plain index fund/ETF borrows holdings from a covered fund on the same index
MODIFIERS = r"auto|chemical|pharma|fmcg|metal|realty|energy|infra|consumption|healthcare|media|oil|commodit|manufactur|digital|defen|tourism|capital market|housing|mnc|services|private bank|financial|top \d|total market|largemidcap|large midcap|microcap|midsmall|multicap|innovation|rural|psu bank|equal|weight|momentum|quality|value|alpha|low vol|volatility|shariah|dividend|esg|growth sectors|enhanced|plus|fof|fund of fund|bharat 22|psu|cpse|sdl|g-sec|gilt|bond|liquid|gold|silver|arbitrage|target|maturity"
def index_key(name):
    n = name.lower()
    if re.search(MODIFIERS, n):
        return None
    for key, pat in [("nifty next 50", r"next\s*50|junior"), ("nifty midcap 150", r"midcap\s*150"), ("nifty smallcap 250", r"smallcap\s*250"),
                     ("nifty 500", r"nifty\s*500\b"), ("nifty 100", r"nifty\s*100\b"), ("nifty bank", r"nifty\s*bank|bank\s*bees"),
                     ("nifty it", r"nifty\s*it\b"), ("bse sensex", r"sensex(?!\s*next)"), ("nifty 50", r"nifty\s*50\b|niftybees|nifty\s*bees")]:
        if re.search(pat, n):
            return key
    return None
idx_src = {}
for s in schemes:
    if s.get("h") and ("Index" in s["k"] or "ETF" in s["k"]):
        k = index_key(s["n"])
        if k and k not in idx_src:
            idx_src[k] = s["h"]
borrowed = 0
for s in schemes:
    if s.get("h") or s["a"] != "equity":
        continue
    if not ("Index" in s["k"] or "ETF" in s["k"] or "index" in s["n"].lower() or "etf" in s["n"].lower()):
        continue
    k = index_key(s["n"])
    if k and k in idx_src:
        s["h"] = idx_src[k]; s["hx"] = k; borrowed += 1
print("index schemes borrowing holdings:", borrowed, "| index sources:", sorted(idx_src))

# ---------------- stock master ----------------
mc = pd.read_excel("data/mcap/am_jun26.xlsx", header=1)
mc.columns = ["sr", "name", "isin", "bse", "bse_mc", "nse", "nse_mc", "msei", "msei_mc", "avg_mc", "cat"]
mc = mc.dropna(subset=["isin"])
MCAP = {str(r["isin"]).strip(): (str(r["cat"]).replace(" Cap", ""), str(r["name"]).strip()) for _, r in mc.iterrows()}
def key(n):
    n = re.sub(r"[^a-z0-9 ]", " ", str(n).lower())
    n = re.sub(r"\b(limited|ltd|the|of|india|and|co|company|corporation|inc)\b", " ", n)
    return " ".join(n.split())
BYNAME = {}
for isin, v in MCAP.items():
    BYNAME.setdefault(key(v[1]), v)
SECTOR = json.load(open("scripts/sector_map.json"))
RULES = [("Financials", r"payment|bank|financ|insur|capital market|asset manag|exchange|broker|lending"),
         ("Healthcare", r"pharma|biotech|health|medical|life science"),
         ("Information Technology", r"electronic|hardware|software|semiconductor|it consult|technology hardware|internet services|data processing|electronic equipment|communications equipment"),
         ("Telecom & Media", r"telecom|media|entertainment|broadcast|publishing|advertis|interactive"),
         ("Consumer Staples", r"food|beverage|brewer|distill|tobacco|cigarette|personal (care|product)|household product|staples|agricultur"),
         ("Energy", r"oil|gas|coal|fuel|energy"),
         ("Utilities", r"utilit|power|electricity"),
         ("Real Estate", r"real estate|reit|realty"),
         ("Materials", r"chemical|metal|steel|alumin|mining|paper|cement|construction material|gold|silver|copper|fertili"),
         ("Consumer Discretionary", r"appliance|tire|tyre|education|auto|apparel|retail|casino|gaming|hotel|restaurant|leisure|durable|home|footwear|luxury|textile|e-commerce|consumer"),
         ("Industrials", r"human resource|security & alarm|machinery|construction|engineering|aerospace|defen|freight|logistic|airline|building|electrical|industrial|transport|railroad|marine|trading compan|commercial")]
def sector_of(ind):
    if ind in SECTOR:
        return SECTOR[ind]
    for sec, pat in RULES:
        if re.search(pat, ind, re.I):
            return sec
    return "Other"
stocks = {}
used = {i for p in ports.values() for i, _ in p}
for isin in used:
    x = stockinfo[isin]
    m = MCAP.get(isin) or (BYNAME.get(key(x["name"])) if isin.startswith("IN") else None)
    if m:
        cap, nm = m
    elif not isin.startswith("IN"):
        cap, nm = "Foreign", x["name"]
    else:
        cap, nm = "New listing", x["name"]
    nm = " ".join(nm.split()); nm = nm.title() if nm.isupper() else nm
    ind = x["ind"].replace(" ##", "") or "Other"
    stocks[isin] = [nm, cap, sector_of(x["ind"]) if sector_of(x["ind"]) != "Other" else sector_of(ind), ind]
others = sorted({s[3] for s in stocks.values() if s[2] == "Other"})
print("stocks:", len(stocks), "| industries without a sector:", others[:20])

bench_pid = next(s["h"] for s in schemes if s["c"] == 118741)  # Nippon India Index Fund - Nifty 50 Plan

AMCS = sorted({s["m"] for s in schemes}); CATS = sorted({s["k"] for s in schemes})
json.dump({"amcs": AMCS, "cats": CATS, "cols": ["code", "name", "plan(D/R)", "option", "isins", "cat", "asset", "amc", "nav", "holdings", "growth code", "index basis"],
           "rows": [[s["c"], re.sub(r"\s*\(Existing number of Segregated Portfolios.*?\)", "", s["n"]), "D" if "direct" in s["p"].lower() else "R", s["o"], s["i"],
                     CATS.index(s["k"]), s["a"][0], AMCS.index(s["m"]), s["v"], s.get("h"), s["g"] if s["g"] != s["c"] else 0, s.get("hx")] for s in schemes]},
          open(f"{OUT}/schemes.json", "w"), separators=(",", ":"))
json.dump({"labels": labels, "bench": "120716", "nav": nav_out}, open(f"{OUT}/nav.json", "w"), separators=(",", ":"))
json.dump({"as_of": "2026-11-30", "ports": ports, "stocks": stocks, "bench": bench_pid}, open(f"{OUT}/holdings.json", "w"), separators=(",", ":"))
for f in ("schemes", "nav", "holdings"):
    print(f, round(os.path.getsize(f"{OUT}/{f}.json") / 1024), "KB")
