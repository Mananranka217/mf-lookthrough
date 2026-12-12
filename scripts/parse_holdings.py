"""Parse AMC monthly portfolio workbooks into one tidy holdings table.

Each AMC uses its own layout, so the parser finds the header row by looking for
an 'ISIN' cell, then locates name / industry / %-of-NAV columns by header text.
Equity rows are kept by ISIN type: Indian equity ISINs are INE + 6 + '01'..'05' (+ check),
foreign equity ISINs (PPFAS holds US stocks) start with a 2-letter country code other than IN.
"""
import json, re, sys
import openpyxl

FUNDS = [
    # id, display name, scheme code (AMFI), file, sheet (None = first)
    ("ppfas_flexi", "Parag Parikh Flexi Cap", 122639, "data/hold/ppfas.xlsx", None),
    ("nippon_large", "Nippon India Large Cap", 118632, "data/hold/nippon.xlsx", "EA"),
    ("tata_large", "Tata Large Cap", 119160, "data/hold/tata.xlsx", "TTOFE"),
    ("dsp_largemid", "DSP Large & Mid Cap", 119218, "data/hold/dsp/DSP Equity ISIN Portfolio as on 30 Nov 2026.xlsx", "LARGE MIDCAP"),
    ("nippon_mid", "Nippon India Growth Mid Cap", 118668, "data/hold/nippon.xlsx", "GF"),
    ("dsp_mid", "DSP Midcap", 119071, "data/hold/dsp/DSP Equity ISIN Portfolio as on 30 Nov 2026.xlsx", "MIDCAP"),
    ("nippon_small", "Nippon India Small Cap", 118778, "data/hold/nippon.xlsx", "SC"),
    ("tata_small", "Tata Small Cap", 145206, "data/hold/tata.xlsx", "TSCAPF"),
    ("nippon_multi", "Nippon India Multi Cap", 118650, "data/hold/nippon.xlsx", "EO"),
    ("tata_digital", "Tata Digital India", 135800, "data/hold/tata.xlsx", "TDIF"),
]
BENCH_HOLD = ("nifty50", "Nifty 50 (via Nippon India Index Fund)", 118741, "data/hold/nippon.xlsx", "NF")

ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")


def is_equity_isin(isin):
    if not ISIN_RE.match(isin):
        return False
    if isin.startswith("IN"):
        # INE + 4-char issuer + 2-digit security type (01-05 = equity share classes) + serial + check
        return isin.startswith("INE") and isin[7:9] in {"01", "02", "03", "04", "05"}
    return True  # foreign listed equity


def find_cols(header):
    h = [str(c or "").lower().replace("\n", " ") for c in header]
    def pick(*keys, exclude=()):
        for i, t in enumerate(h):
            if any(k in t for k in keys) and not any(x in t for x in exclude):
                return i
        return None
    return {
        "isin": pick("isin"),
        "name": pick("name of the instrument", "name of instrument", "name of the inst", "instrument", "company", "issuer"),
        "ind": pick("industry", "rating/industry", "industry / rating", "industry/rating"),
        "pct": pick("% to net", "% to nav", "% of net", "% to aum", "% to net assets", "net assets"),
    }


def parse(path, sheet):
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb[sheet] if sheet else wb[wb.sheetnames[0]]
    rows = list(ws.iter_rows(values_only=True))
    hdr_i = next(i for i, r in enumerate(rows) if any(str(c or "").strip().upper() in ("ISIN", "ISIN CODE") for c in r))
    cols = find_cols(rows[hdr_i])
    out = {}
    for r in rows[hdr_i + 1:]:
        if cols["isin"] is None or cols["isin"] >= len(r):
            continue
        isin = str(r[cols["isin"]] or "").strip().upper()
        if not is_equity_isin(isin):
            continue
        try:
            pct = float(r[cols["pct"]])
        except (TypeError, ValueError):
            continue
        name = str(r[cols["name"]] or "").strip()
        ind = str(r[cols["ind"]] or "").strip() if cols["ind"] is not None else ""
        # some files repeat a stock (e.g. listed + partly-paid); aggregate by ISIN
        if isin in out:
            out[isin]["pct"] += pct
        else:
            out[isin] = {"isin": isin, "name": name, "industry": ind, "pct": pct}
    hold = list(out.values())
    total = sum(h["pct"] for h in hold)
    scale = 100.0 if total <= 1.5 else 1.0  # fractions vs percents
    for h in hold:
        h["pct"] = round(h["pct"] * scale, 4)
    hold.sort(key=lambda h: -h["pct"])
    return hold, cols


if __name__ == "__main__":
    res = {}
    for fid, name, code, path, sheet in FUNDS + [BENCH_HOLD]:
        hold, cols = parse(path, sheet)
        eq = sum(h["pct"] for h in hold)
        print(f"{fid:14s} {len(hold):4d} stocks  equity={eq:6.2f}%  top={hold[0]['name'][:30]} {hold[0]['pct']:.2f}  cols={cols}")
        res[fid] = {"name": name, "code": code, "holdings": hold, "equity_pct": round(eq, 2)}
    json.dump(res, open("data/holdings_raw.json", "w"), indent=1)
