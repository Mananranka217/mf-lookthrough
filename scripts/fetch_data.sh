#!/usr/bin/env bash
# Downloads every source file the analysis uses. Run from the repo root: bash scripts/fetch_data.sh
set -euo pipefail
UA="Mozilla/5.0"
mkdir -p data/hold data/mcap data/nav

# Monthly portfolio disclosures as on 30 Nov 2026 (official fund-house files)
curl -sL -A "$UA" -o data/hold/ppfas.xlsx \
  "https://amc.ppfas.com/downloads/portfolio-disclosure/2026/PPFCF_PPFAS_Monthly_Portfolio_Report_November_30_2026.xlsx"
curl -sL -A "$UA" -o data/hold/nippon.xlsx \
  "https://mf.nipponindiaim.com/InvestorServices/FactsheetsDocuments/NIMF-MONTHLY-PORTFOLIO-30-Nov-26.xls"   # an .xlsx file despite the name
curl -sL -A "$UA" -o data/hold/tata.xlsx \
  "https://www.tatamutualfund.com/system/files/2026-12/Monthly%20Portfolio%20as%20on%2030th%20November%202026.xlsx"
curl -sL -A "$UA" -o data/hold/dsp.zip \
  "https://www.dspim.com/media/pages/mandatory-disclosures/portfolio-disclosures/4e32342e92-1796744617/dsp-monthend-portfolio-as-on-30-november-2026.zip"
(cd data/hold && mkdir -p dsp && unzip -o -q dsp.zip -d dsp)

# AMFI market-cap classification, six months ended 30 Jun 2026 (in force from 1 Aug 2026)
curl -sL -A "$UA" -o data/mcap/am_jun26.xlsx \
  "https://portal.amfiindia.com/spages/AverageMarketCapitalization30Jun2026.xlsx"

# NAV history (AMFI data via mfapi.in): 10 funds + UTI Nifty 50 Index Fund (benchmark) + Nippon India Index Fund - Nifty 50
for code in 122639 118632 119160 119218 118668 119071 118778 145206 118650 135800 120716 118741; do
  curl -s -o "data/nav/$code.json" "https://api.mfapi.in/mf/$code"
  sleep 1
done
echo "Done. Next: python3 scripts/parse_holdings.py && python3 scripts/analyze.py"
