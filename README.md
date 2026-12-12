# Mutual fund look-through analyzer

Ten mutual funds can look like broad diversification. This tool looks through them to the stocks they actually hold, weighted by how much you put in each fund.

**Live tool:** https://mananranka217.github.io/mf-lookthrough/ (served from the `docs/` folder)

Enter an amount for each fund and the page recalculates:

- **Combined stock-wise exposure** across all funds, with how many funds hold each stock
- **Sector and market-cap cuts** against the Nifty 50, using SEBI's large / mid / small definitions
- **Fund overlap** for every pair of funds, with the shared stocks behind each number
- **Returns, SIP XIRR and risk** against the benchmark: CAGR, volatility, beta, Sharpe, alpha, max drawdown and down capture

## Analyze your own portfolio

**https://mananranka217.github.io/mf-lookthrough/app/** works for any Indian mutual fund portfolio. Add funds in one of three ways:

- **Search and add:** any of the 9,790 open-ended schemes on AMFI, with an amount for each.
- **Upload a CAS statement:** the Consolidated Account Statement PDF from CAMS or KFintech, with its password. The page reads it with pdf.js inside your browser; nothing is uploaded. It picks up every fund, the units held and the transactions, then computes your actual XIRR from those transactions.
- **Import a CSV:** an export from Groww, Zerodha Coin, Kuvera or a spreadsheet, with a fund name or ISIN column and a value column.

Coverage: stock-level holdings for every scheme of PPFAS, Nippon India, DSP and Tata (742 scheme codes). Index funds and ETFs of any fund house on the major indices (Nifty 50, Next 50, 100, 500, Midcap 150, Smallcap 250, Bank, IT, Sensex; 399 more scheme codes) borrow holdings from a covered fund tracking the same index. Other funds still count in your total and in returns, using month-end NAVs for 3,228 equity and hybrid schemes over five years. `scripts/build_universe.py` builds this data.

## What it finds

These figures assume ₹1 lakh in each of the ten funds. Holdings are as on 30 Nov 2026 and NAVs run to 10 Dec 2026.

| Finding | Number |
| --- | --- |
| Different stocks owned | 494 |
| Share of equity in the top 10 stocks | 24% |
| Funds holding HDFC Bank / ICICI Bank | 7 of 10 each |
| Highest overlap (Nippon India Large Cap × Multi Cap) | 54% |
| Large / mid / small caps | 47% / 27% / 24% |
| 5-year CAGR, portfolio vs Nifty 50 | 13.4% vs 9.0% |
| 5-year SIP XIRR, portfolio vs Nifty 50 | 12.8% vs 9.0% |
| Worst fall over 5 years, portfolio vs Nifty 50 | −18.4% vs −15.9% |

## Funds covered

Parag Parikh Flexi Cap, Nippon India Large Cap, Tata Large Cap, DSP Large & Mid Cap, Nippon India Growth Mid Cap, DSP Midcap, Nippon India Small Cap, Tata Small Cap, Nippon India Multi Cap and Tata Digital India. All are Direct plans with the Growth option.

## How it works

1. `scripts/fetch_data.sh` downloads the official sources: the fund houses' monthly portfolio workbooks, AMFI's market-cap list and AMFI NAV history.
2. `scripts/parse_holdings.py` reads four different workbook layouts. It finds each header row by its ISIN column, keeps equity lines by ISIN type and normalises weights to % of net assets.
3. `scripts/analyze.py` joins holdings on ISIN and tags each stock with its AMFI market-cap class. Where an ISIN changed after a stock split, it matches by name instead. It then groups AMFI industries into 12 sectors and computes every return and risk metric. The output is written to `docs/data.json`.
4. `docs/index.html` is a single page with no build step. The look-through, overlap, portfolio returns and XIRR are recomputed in the browser whenever an amount changes.

To run it yourself:

```bash
pip install -r requirements.txt
bash scripts/fetch_data.sh
python3 scripts/parse_holdings.py
python3 scripts/analyze.py
python3 -m http.server -d docs 8000   # then open http://localhost:8000
```

## Definitions

- **Look-through weight** of a stock = Σ over funds (your share in the fund × the stock's % of the fund's net assets).
- **Overlap** of two funds = Σ over common stocks of the smaller of the two weights.
- **SIP XIRR**: ₹10,000 a month, invested on the first trading day of each month for five years and valued at the latest NAV.
- **Risk**: daily returns over three years, with a 6% risk-free rate. Max drawdown and down capture use the last five years.
- **Benchmark**: Nifty 50 TRI, tracked through the UTI Nifty 50 Index Fund (Direct), which carries about 0.2% a year in costs.

## How AI was used

I chose the ten funds and the scope, and used Claude as an agent for the rest of the pipeline: sourcing the files, writing the parser, the analysis and the page. Every result was checked:

- The Nifty 50 index fund's holdings sum to 100%.
- A spot weight matches the raw fund-house file.
- The page's in-browser numbers match an independent Python recalculation.
- A headless browser test exercises every control, edge case and phone layout.

## Limits

- Parag Parikh Flexi Cap's hedged arbitrage positions are counted gross.
- Holdings are a single month-end snapshot.
- Stocks listed after June 2026 have no AMFI class yet and show as new listings.
- Past returns do not predict future ones. This is analysis, not investment advice.

---
Built by Manan Ranka · [LinkedIn](https://www.linkedin.com/in/mananranka/)
