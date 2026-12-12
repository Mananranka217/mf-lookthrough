"""Keep docs/app/data fresh without a human.

Run by .github/workflows/update-data.yml every evening (IST). Each step updates the JSON files the page
reads, in place, and leaves the previous data untouched when a source is down or changes shape.

  python3 scripts/update_data.py            # all steps
  python3 scripts/update_data.py nav        # only NAVs

Steps
  nav       AMFI NAVAll (latest NAV for every scheme) + any missing month-end from AMFI's NAV history,
            keeping a rolling window of 61 month-ends
  holdings  for each covered fund house, find last month's portfolio file on its disclosure page;
            if it is newer than what we hold, parse it and replace only that fund house's portfolios
  mcap      AMFI's half-yearly market-cap list (large / mid / small), when a newer one is out
  schemes   rebuild the scheme list and link every scheme to a portfolio (always runs)

A short report goes to stdout and, on GitHub, to the job summary.
"""
import calendar, datetime as dt, difflib, io, json, os, re, sys, tempfile, zipfile
from collections import Counter, defaultdict
from urllib.parse import urljoin
import urllib.request

import openpyxl

DATA = os.environ.get("DATA_DIR", "docs/app/data")
CACHE = os.environ.get("CACHE_DIR", "scripts/cache")
UA = {"User-Agent": "Mozilla/5.0 (mf-lookthrough data updater)"}
WINDOW = 61
REPORT = []


def say(msg):
    print(msg)
    REPORT.append(msg)


def get(url, timeout=120):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def load(name, default=None):
    p = os.path.join(DATA, name)
    return json.load(open(p)) if os.path.exists(p) else default


def save(name, obj):
    p = os.path.join(DATA, name)
    tmp = p + ".tmp"
    json.dump(obj, open(tmp, "w"), separators=(",", ":"))
    os.replace(tmp, p)


def today_ist():
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=5, minutes=30)).date()


# ------------------------------------------------------------------ AMFI scheme list
def simple_cat(h):
    m = re.search(r"\((.*)\)\s*$", h)
    c = m.group(1) if m else h
    return re.sub(r"^(Equity Schemes?|Hybrid Schemes?|Other Scheme|Solution Oriented Schemes?\s*\**|Income/Debt Oriented Schemes|Debt Scheme|Index Funds|Exchange Traded Funds \(ETFs\))\s*-\s*", "", c).strip()


def asset_class(h):
    h = h.lower()
    if any(k in h for k in ("debt", "income", "gilt", "liquid", "money market", "overnight")):
        return "debt"
    if "gold" in h or "silver" in h:
        return "commodity"
    if any(k in h for k in ("hybrid", "arbitrage", "equity savings", "asset allocation", "balanced")):
        return "hybrid"
    if "fof" in h or "fund of funds" in h or "overseas" in h:
        return "fof"
    return "equity"


def parse_navall(text):
    schemes, cat, amc = [], None, None
    for line in text.splitlines():
        l = line.strip()
        if not l or l.startswith("Scheme Code"):
            continue
        if ";" not in l:
            if re.match(r"^(Open Ended|Close Ended|Interval)", l):
                cat = l
            else:
                amc = l
            continue
        if not cat or not cat.startswith("Open Ended"):
            continue
        p = l.split(";")
        if len(p) < 8:
            continue
        code, i1, i2, name, plan, opt, nav, date = p[:8]
        try:
            navf = float(nav)
            dt.datetime.strptime(date.strip(), "%d-%b-%Y")
        except ValueError:
            continue
        schemes.append({"c": int(code), "n": " ".join(name.split()), "p": plan.strip(), "o": opt.strip(),
                        "i": [x.strip() for x in (i1, i2) if x.strip() and x.strip() != "-"],
                        "k": simple_cat(cat), "a": asset_class(cat), "m": amc, "v": navf, "d": date.strip()})
    return schemes


def fetch_navall():
    raw = get("https://portal.amfiindia.com/spages/NAVAll.txt").decode("utf-8", "ignore")
    schemes = parse_navall(raw)
    if len(schemes) < 5000:  # sanity check: AMFI lists ~10,000 open-ended schemes
        raise RuntimeError(f"NAVAll looks incomplete ({len(schemes)} schemes)")
    os.makedirs(CACHE, exist_ok=True)
    open(os.path.join(CACHE, "NAVAll.txt"), "w").write(raw)
    return schemes


def growth_codes(schemes):
    key = lambda s: (s["m"], s["n"].lower(), "direct" if "direct" in s["p"].lower() else "regular")
    g = {}
    for s in schemes:
        if "growth" in s["o"].lower() or "growth" in s["n"].lower():
            g.setdefault(key(s), s["c"])
    for s in schemes:
        s["g"] = g.get(key(s), s["c"])


# ------------------------------------------------------------------ step: nav
def month_ends(last_month, n):
    y, m = last_month
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return out[::-1]


def month_history(ym):
    y, m = int(ym[:4]), int(ym[5:])
    last = calendar.monthrange(y, m)[1]
    a, b = dt.date(y, m, last - 6), dt.date(y, m, last)
    url = f"https://portal.amfiindia.com/DownloadNAVHistoryReport_Po.aspx?frmdt={a:%d-%b-%Y}&todt={b:%d-%b-%Y}"
    vals = {}
    for line in get(url, timeout=180).decode("utf-8", "ignore").splitlines():
        p = line.strip().split(";")
        if len(p) < 8 or not p[0].isdigit():
            continue
        try:
            v, d = float(p[6]), dt.datetime.strptime(p[7], "%d-%b-%Y")
        except ValueError:
            continue
        c = int(p[0])
        if c not in vals or d > vals[c][0]:
            vals[c] = (d, v)
    if len(vals) < 3000:
        raise RuntimeError(f"NAV history for {ym} looks incomplete ({len(vals)} schemes)")
    return {c: v for c, (d, v) in vals.items()}


def step_nav(schemes):
    old = load("nav.json", {"labels": [], "bench": "120716", "nav": {}})
    old_months = [l for l in old["labels"] if len(l) == 7]
    t = today_ist()
    last_full = (t.year, t.month - 1) if t.month > 1 else (t.year - 1, 12)
    months = month_ends(last_full, WINDOW)
    need = {s["g"] for s in schemes if s["a"] in ("equity", "hybrid", "fof", "commodity")}
    # carry over every month we already have, by label
    series = defaultdict(dict)
    for c, row in old["nav"].items():
        for lab, v in zip(old_months, row):
            if v is not None:
                series[int(c)][lab] = v
    for ym in months:
        if ym in old_months:
            continue
        try:
            vals = month_history(ym)
        except Exception as e:  # keep going without this month; the next run retries it
            say(f"⚠️ NAV history for {ym} not available yet: {e}")
            continue
        for c, v in vals.items():
            if c in need:
                series[c][ym] = v
        say(f"Added month-end NAVs for {ym} ({sum(1 for c in vals if c in need)} schemes)")
    have = [m for m in months if any(m in s for s in series.values())]
    common = Counter(s["d"] for s in schemes).most_common(1)[0][0]
    cd = dt.datetime.strptime(common, "%d-%b-%Y")
    by = {s["c"]: s for s in schemes}
    fresh = lambda s: abs((dt.datetime.strptime(s["d"], "%d-%b-%Y") - cd).days) <= 7
    out = {}
    for c in need:
        row = [series[c].get(m) for m in have] + [by[c]["v"] if c in by and fresh(by[c]) else None]
        if sum(v is not None for v in row) >= 2:
            out[str(c)] = [round(v, 4) if v is not None else None for v in row]
    save("nav.json", {"labels": have + [cd.strftime("%Y-%m-%d")], "bench": old.get("bench", "120716"), "nav": out})
    say(f"NAVs: {len(out)} schemes, {len(have)} month-ends ({have[0]} to {have[-1]}), latest {cd:%d %b %Y}")


# ------------------------------------------------------------------ step: holdings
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
                return re.sub(r"^RLMF\d+\s+", "", t).split("(")[0].strip()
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


def parse_book(short, data, label=None):
    with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as f:
        f.write(data)
        path = f.name
    try:
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        res = {}
        for wsn in wb.sheetnames:
            title, h = parse_ws(wb[wsn])
            if label:  # one scheme per file: name the portfolio after the file, title from the file name
                title = title or label
                if sum(x["pct"] for x in h) >= 5:
                    res[f"{short}:{label}" + (f"|{wsn}" if len(wb.sheetnames) > 1 else "")] = (label, h)
            elif title and sum(x["pct"] for x in h) >= 5:
                res[f"{short}:{wsn}"] = (title, h)
        return res
    finally:
        os.unlink(path)


MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def links(page_url, pattern):
    html = get(page_url, timeout=60).decode("utf-8", "ignore")
    found = []
    for m in re.finditer(r'(?:href|src)\s*=\s*["\']([^"\']+)["\']|(https?://[^\s"\'<>]+)', html):
        u = m.group(1) or m.group(2)
        if re.search(pattern, u, re.I):
            found.append(urljoin(page_url, u))
    return list(dict.fromkeys(found))


# Each fund house: how to find the portfolio file(s) for a given month-end date d.
def src_ppfas(d):
    pat = rf"/(?:PP[A-Z]+)_PPFAS_Monthly_Portfolio_Report_{MONTHS[d.month-1]}_{d.day}_{d.year}\.xlsx"
    return links("https://amc.ppfas.com/downloads/portfolio-disclosure/", pat)


def src_nippon(d):
    pat = rf"MONTHLY-PORTFOLIO-{d.day:02d}-{d:%b}-{d:%y}\.xlsx?"
    return links("https://mf.nipponindiaim.com/investor-service/downloads/factsheet-portfolio-and-other-disclosures", pat)[:1]


def src_tata(d):
    pat = rf"/Monthly(%20| )Portfolio(%20| )as(%20| )on(%20| ){d.day}\w*(%20| ){MONTHS[d.month-1]}(%20| ){d.year}\.xlsx"
    return links("https://www.tatamutualfund.com/schemes-related/portfolio", pat)[:1]


def src_dsp(d):
    pat = rf"monthend-portfolio-as-on-{d.day}-{MONTHS[d.month-1].lower()}-{d.year}\.zip"
    return links("https://www.dspim.com/mandatory-disclosures/portfolio-disclosures", pat)[:1]


def src_icici(d):
    # ICICI publishes one zip a month at a fixed address (one workbook per scheme inside)
    u = f"https://www.icicipruamc.com/blob/downloads/Files/Monthly%20Portfolio%20Disclosures/{d.year}/{d:%b}/Monthly-Portfolio-Disclosure-{MONTHS[d.month-1]}-{d.year}.zip"
    try:
        req = urllib.request.Request(u, headers=UA, method="HEAD")
        urllib.request.urlopen(req, timeout=60)
        return [u]
    except Exception:
        return []


SOURCES = {"PPFAS": src_ppfas, "Nippon India": src_nippon, "Tata": src_tata, "DSP": src_dsp, "ICICI Prudential": src_icici}
ZIP_PER_SCHEME = {"ICICI Prudential": r"\.xlsx$"}
AMC_NAME = {"PPFAS": "PPFAS Mutual Fund", "Nippon India": "Nippon India Mutual Fund", "Tata": "Tata Mutual Fund", "DSP": "DSP Mutual Fund", "ICICI Prudential": "ICICI Prudential Mutual Fund"}


def books_from(short, urls):
    out = {}
    for u in urls:
        data = get(u, timeout=180)
        if u.lower().split("?")[0].endswith(".zip"):
            z = zipfile.ZipFile(io.BytesIO(data))
            per_file = ZIP_PER_SCHEME.get(short)
            for n in z.namelist():
                if per_file and re.search(per_file, n, re.I):
                    out.update(parse_book(short, z.read(n), label=os.path.splitext(os.path.basename(n))[0]))
                elif not per_file and re.search(r"equity.*\.xlsx$", n, re.I):
                    out.update(parse_book(short, z.read(n)))
        else:
            out.update(parse_book(short, data))
    return out


def step_holdings(force_month=None):
    H = load("holdings.json")
    H.setdefault("titles", {})
    H.setdefault("as_of_amc", {k: H.get("as_of") for k in SOURCES})
    t = today_ist()
    if force_month:
        d = force_month
    else:
        first = t.replace(day=1)
        d = first - dt.timedelta(days=1)  # last day of the previous month
    target = d.isoformat()
    stockinfo = {}
    changed = False
    for short, finder in SOURCES.items():
        if H["as_of_amc"].get(short) == target:
            continue
        try:
            urls = finder(d)
            if not urls:
                say(f"{short}: {d:%b %Y} portfolio not published yet")
                continue
            ports = books_from(short, urls)
            if len(ports) < 1 or sum(len(h) for _, h in ports.values()) < 30:
                raise RuntimeError(f"only {len(ports)} portfolios parsed")
        except Exception as e:
            say(f"⚠️ {short}: kept {H['as_of_amc'].get(short)} holdings ({type(e).__name__}: {e})")
            continue
        # keep this fund house's outgoing month as "prev", for the month-to-month changes view
        H.setdefault("prev", {})
        H.setdefault("prev_as_of", {})
        for pid in [p for p in H["prev"] if p.startswith(short + ":")]:
            del H["prev"][pid]
        for pid in [p for p in H["ports"] if p.startswith(short + ":")]:
            H["prev"][pid] = H["ports"].pop(pid)
            H["titles"].pop(pid, None)
        H["prev_as_of"][short] = H["as_of_amc"].get(short)
        for pid, (title, h) in ports.items():
            H["ports"][pid] = [[x["isin"], round(x["pct"], 3)] for x in sorted(h, key=lambda x: -x["pct"])]
            H["titles"][pid] = title
            for x in h:
                stockinfo.setdefault(x["isin"], x)
        H["as_of_amc"][short] = target
        changed = True
        say(f"{short}: updated to {d:%d %b %Y} ({len(ports)} portfolios)")
    if changed:
        add_stocks(H, stockinfo)
        H["as_of"] = min(v for v in H["as_of_amc"].values() if v)
        save("holdings.json", H)
    return H


# ------------------------------------------------------------------ stocks, sectors, market cap
SECTOR_MAP = json.load(open(os.path.join(os.path.dirname(__file__), "sector_map.json")))
RULES = [("Financials", r"payment|bank|financ|insur|capital market|asset manag|exchange|broker|lending"),
         ("Healthcare", r"pharma|biotech|health|medical|life science"),
         ("Information Technology", r"electronic|hardware|software|semiconductor|it consult|technology hardware|internet services|data processing|communications equipment"),
         ("Telecom & Media", r"telecom|media|entertainment|broadcast|publishing|advertis|interactive"),
         ("Consumer Staples", r"food|beverage|brewer|distill|tobacco|cigarette|personal (care|product)|household product|staples|agricultur"),
         ("Energy", r"oil|gas|coal|fuel|energy"),
         ("Utilities", r"utilit|power|electricity"),
         ("Real Estate", r"real estate|reit|realty"),
         ("Materials", r"chemical|metal|steel|alumin|mining|paper|cement|construction material|gold|silver|copper|fertili"),
         ("Consumer Discretionary", r"appliance|tire|tyre|education|auto|apparel|retail|casino|gaming|hotel|restaurant|leisure|durable|home|footwear|luxury|textile|e-commerce|consumer"),
         ("Industrials", r"human resource|security & alarm|machinery|construction|engineering|aerospace|defen|freight|logistic|airline|building|electrical|industrial|transport|railroad|marine|trading compan|commercial")]


def sector_of(ind):
    if ind in SECTOR_MAP:
        return SECTOR_MAP[ind]
    for sec, pat in RULES:
        if re.search(pat, ind, re.I):
            return sec
    return "Other"


def nkey(n):
    n = re.sub(r"[^a-z0-9 ]", " ", str(n).lower())
    n = re.sub(r"\b(limited|ltd|the|of|india|and|co|company|corporation|inc)\b", " ", n)
    return " ".join(n.split())


def mcap_table():
    p = os.path.join(CACHE, "mcap.json")
    return json.load(open(p)) if os.path.exists(p) else {"as_of": None, "isin": {}}


def add_stocks(H, stockinfo, refresh=False):
    mc = mcap_table()
    byname = {}
    for isin, (cat, nm, *_) in mc["isin"].items():
        byname.setdefault(nkey(nm), (cat, nm))
    used = {i for p in list(H["ports"].values()) + list(H.get("prev", {}).values()) for i, _ in p}
    for isin in used:
        x = stockinfo.get(isin)
        if not x:
            prev = H["stocks"].get(isin)
            if prev and not refresh:
                continue
            x = {"name": prev[0] if prev else isin, "ind": prev[3] if prev else ""}
        m = mc["isin"].get(isin) or (byname.get(nkey(x["name"])) if isin.startswith("IN") else None)
        if m:
            cap, nm = m[0], m[1]
        elif not isin.startswith("IN"):
            cap, nm = "Foreign", x["name"]
        else:
            cap, nm = "New listing", x["name"]
        nm = " ".join(str(nm).split())
        nm = nm.title() if nm.isupper() else nm
        ind = x["ind"].replace(" ##", "") or "Other"
        sec = sector_of(x["ind"])
        H["stocks"][isin] = [nm, cap, sec if sec != "Other" else sector_of(ind), ind]
    for isin in [i for i in H["stocks"] if i not in used]:
        del H["stocks"][isin]


def step_mcap(H):
    """AMFI publishes the list for six months ending 30 Jun / 31 Dec, early in Jul / Jan."""
    mc = mcap_table()
    t = today_ist()
    cands = [dt.date(t.year, 12, 31), dt.date(t.year, 6, 30), dt.date(t.year - 1, 12, 31)]
    for d in cands:
        if d > t or (mc["as_of"] and d.isoformat() <= mc["as_of"]):
            continue
        url = f"https://portal.amfiindia.com/spages/AverageMarketCapitalization{d.day}{d:%b}{d.year}.xlsx"
        try:
            data = get(url)
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            ws = wb[wb.sheetnames[0]]
            table = {}
            for r in ws.iter_rows(min_row=3, values_only=True):
                if r and len(r) >= 11 and r[2] and re.match(r"^IN[A-Z0-9]{10}$", str(r[2]).strip()):
                    nse = str(r[5] or "").strip()
                    table[str(r[2]).strip()] = [str(r[10]).replace(" Cap", "").strip(), str(r[1]).strip(), nse if nse not in ("-", "None") else str(r[3] or "").strip()]
            if len(table) < 1000:
                raise RuntimeError(f"only {len(table)} rows")
        except Exception as e:
            say(f"Market-cap list for {d:%b %Y} not available yet ({type(e).__name__})")
            continue
        json.dump({"as_of": d.isoformat(), "isin": table}, open(os.path.join(CACHE, "mcap.json"), "w"), separators=(",", ":"))
        say(f"Market-cap list updated to six months ended {d:%d %b %Y} ({len(table)} companies)")
        add_stocks(H, {}, refresh=True)
        save("holdings.json", H)
        break
    return H


def write_equities(H):
    """Every listed company on AMFI's market-cap list, for adding directly held shares on the page."""
    mc = mcap_table()
    rows = []
    for isin, v in mc["isin"].items():
        st = H["stocks"].get(isin)
        rows.append([isin, st[0] if st else v[1], v[0], v[2] if len(v) > 2 else "", st[2] if st else "", st[3] if st else ""])
    save("equities.json", {"as_of": mc["as_of"], "cols": ["isin", "name", "cap", "symbol", "sector", "industry"], "rows": rows})


# ------------------------------------------------------------------ step: schemes
def norm(n):
    n = re.sub(r"\(.*?\)", " ", n).lower().replace("&", " and ")
    n = re.sub(r"\b(fund|plan|scheme|the|an|open ended|open-ended)\b", " ", n)
    return re.sub(r"[^a-z0-9]", "", n)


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


def step_schemes(schemes, H, T=None):
    nter = attach_ter(schemes, T) if T and T.get("ter") else 0
    titles = H.get("titles", {})
    table = defaultdict(dict)
    amc_names = {s["m"] for s in schemes}
    for pid, title in titles.items():
        short = pid.split(":")[0]
        full = next((a for a in amc_names if a and a.lower().startswith(short.lower())), AMC_NAME.get(short))
        table[full][norm(title)] = pid
    for s in schemes:
        t = table.get(s["m"])
        if not t:
            continue
        k = norm(s["n"])
        pid = t.get(k)
        if not pid:
            c = difflib.get_close_matches(k, list(t), n=1, cutoff=0.92)
            pid = t[c[0]] if c else None
        if pid:
            s["h"] = pid
    src = {}
    for s in schemes:
        if s.get("h") and ("Index" in s["k"] or "ETF" in s["k"]):
            k = index_key(s["n"])
            if k and k not in src:
                src[k] = s["h"]
    for s in schemes:
        if s.get("h") or s["a"] != "equity":
            continue
        if not ("Index" in s["k"] or "ETF" in s["k"] or "index" in s["n"].lower() or "etf" in s["n"].lower()):
            continue
        k = index_key(s["n"])
        if k and k in src:
            s["h"], s["hx"] = src[k], k
    bench = next((s["h"] for s in schemes if s["c"] == 118741 and s.get("h")), H.get("bench"))
    if bench != H.get("bench"):
        H["bench"] = bench
        save("holdings.json", H)
    AMCS = sorted({s["m"] for s in schemes})
    CATS = sorted({s["k"] for s in schemes})
    rows = [[s["c"], re.sub(r"\s*\(Existing number of Segregated Portfolios.*?\)", "", s["n"]), "D" if "direct" in s["p"].lower() else "R", s["o"], s["i"],
             CATS.index(s["k"]), s["a"][0], AMCS.index(s["m"]), s["v"], s.get("h"), s["g"] if s["g"] != s["c"] else 0, s.get("hx"), s.get("t")] for s in schemes]
    save("schemes.json", {"amcs": AMCS, "cats": CATS, "cols": ["code", "name", "plan(D/R)", "option", "isins", "cat", "asset", "amc", "nav", "holdings", "growth code", "index basis", "ter %"], "rows": rows, "ter_month": T.get("month") if T else None})
    say(f"Schemes: {len(rows)} listed, {sum(1 for s in schemes if s.get('h'))} linked to stock holdings, {nter} with TER")



# ------------------------------------------------------------------ step: expense ratios (TER)
def step_ter():
    """Latest Regular and Direct TER for every scheme, from AMFI's monthly TER disclosure."""
    path = os.path.join(CACHE, "ter.json")
    old = json.load(open(path)) if os.path.exists(path) else {"month": None, "ter": {}}
    hdr = {**UA, "Referer": "https://www.amfiindia.com/ter-of-mf-schemes"}
    t = today_ist()
    fy = f"{t.year}-{t.year + 1}" if t.month >= 4 else f"{t.year - 1}-{t.year}"
    try:
        req = urllib.request.Request(f"https://www.amfiindia.com/api/populate-ter-month?year={fy}", headers=hdr)
        months = [m["MonthNumber"] for m in json.load(urllib.request.urlopen(req, timeout=60))]
    except Exception as e:
        say(f"⚠️ TER: month list unavailable ({type(e).__name__}); kept {old['month']}")
        return old
    for mon in months:  # newest first; use the newest month that has data
        if mon == old["month"]:
            return old
        try:
            req = urllib.request.Request(f"https://www.amfiindia.com/api/populate-te-rdata-revised?MF_ID=All&Month={mon}&strCat=-1&strType=-1&excel=true", headers=hdr)
            data = urllib.request.urlopen(req, timeout=300).read()
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            ws = wb[wb.sheetnames[0]]
            latest = {}
            for r in ws.iter_rows(min_row=2, values_only=True):
                if not r or not r[1] or r[4] is None:
                    continue
                d = r[4] if isinstance(r[4], dt.datetime) else dt.datetime.fromisoformat(str(r[4])[:10])
                name = " ".join(str(r[1]).split())
                try:
                    rt, dtr = (float(r[9]) if r[9] not in (None, "") else None), (float(r[14]) if r[14] not in (None, "") else None)
                except (TypeError, ValueError):
                    continue
                if name not in latest or d > latest[name][0]:
                    latest[name] = (d, rt, dtr)
            if len(latest) < 500:
                raise RuntimeError(f"only {len(latest)} schemes")
        except Exception as e:
            say(f"TER for {mon} not usable yet ({type(e).__name__}: {e})")
            continue
        out = {"month": mon, "ter": {n: [rt, dtr] for n, (d, rt, dtr) in latest.items()}}
        json.dump(out, open(path, "w"), separators=(",", ":"))
        say(f"TER: updated to {mon} ({len(latest)} schemes)")
        return out
    return old


def attach_ter(schemes, T):
    idx = {}
    for name, v in T["ter"].items():
        idx.setdefault(norm(name), v)
    keys = list(idx)
    hit = 0
    for s in schemes:
        k = norm(s["n"])
        v = idx.get(k)
        if v is None:
            c = difflib.get_close_matches(k, keys, n=1, cutoff=0.94)
            v = idx[c[0]] if c else None
        if v:
            ter = v[1] if "direct" in s["p"].lower() else v[0]
            if ter is not None:
                s["t"] = round(ter, 3)
                hit += 1
    return hit

# ------------------------------------------------------------------ main
def main(argv):
    steps = set(argv) or {"nav", "holdings", "mcap", "ter"}
    os.makedirs(CACHE, exist_ok=True)
    schemes = fetch_navall()
    growth_codes(schemes)
    say(f"AMFI scheme list: {len(schemes)} open-ended schemes")
    if "nav" in steps:
        step_nav(schemes)
    H = load("holdings.json")
    if "holdings" in steps:
        H = step_holdings()
    if "mcap" in steps:
        H = step_mcap(H)
    tp = os.path.join(CACHE, "ter.json")
    T = step_ter() if "ter" in steps else (json.load(open(tp)) if os.path.exists(tp) else None)
    step_schemes(schemes, H, T)
    write_equities(H)
    summ = os.environ.get("GITHUB_STEP_SUMMARY")
    if summ:
        open(summ, "a").write("### Data update\n\n" + "\n".join(f"- {r}" for r in REPORT) + "\n")


if __name__ == "__main__":
    main(sys.argv[1:])
