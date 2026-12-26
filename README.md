# Mutual fund look-through

See which companies your mutual funds really own. Owning many funds can feel safe, but they often hold the same few stocks. This tool opens up your funds and adds it all together, weighted by your own money.

**[Open the tool](https://mananranka217.github.io/mf-lookthrough/app/)** · [See a sample report](https://mananranka217.github.io/mf-lookthrough/)

[![The stocks inside ten funds, with how many funds hold each one](media/tool.jpg)](https://mananranka217.github.io/mf-lookthrough/app/)

## Check your own funds

Add funds in one of three ways:

- **Search and add:** any of the 9,790 open-ended schemes on AMFI, with an amount for each.
- **Upload a CAS statement:** the Consolidated Account Statement PDF from CAMS or KFintech, with its password. The page reads it with pdf.js inside your browser; nothing is uploaded. It picks up every fund, the units held and the transactions, then computes your actual XIRR from those transactions.
- **Import a CSV:** an export from Groww, Zerodha Coin, Kuvera or a spreadsheet, with a fund name or ISIN column and a value column.

It shows:

- **Every stock you own through your funds**, and how many funds hold each one.
- **Sectors, market caps and fund overlap**, plus your returns and risk.
- **What your funds cost:** each fund's expense ratio (AMFI's monthly TER disclosure), the rupees paid a year, and the saving from moving Regular plans to Direct.
- **What your funds bought and sold:** this month's holdings against last month's, with your money held constant, so the changes are the fund managers' decisions.
- **Shares you hold directly:** add shares by search or a broker CSV, so the look-through shows total exposure (fund plus direct).
- **Today's value for CAS holdings:** units × the latest NAV, with the statement's value alongside.
- **A downloadable PDF report** of the analysis.

Coverage: stock-level holdings for every scheme of PPFAS, Nippon India, DSP, Tata and ICICI Prudential. Index funds and ETFs of any fund house on the major indices (Nifty 50, Next 50, 100, 500, Midcap 150, Smallcap 250, Bank, IT, Sensex; 399 more scheme codes) borrow holdings from a covered fund tracking the same index. Other funds still count in your total and in returns, using month-end NAVs for 3,228 equity and hybrid schemes over five years. `scripts/build_universe.py` builds this data.

### Automatic data updates

`.github/workflows/update-data.yml` runs `scripts/update_data.py` every night at 23:45 IST, with no manual step:

- **Daily:** latest NAVs for every scheme from AMFI, plus any new month-end, keeping a rolling five-year window.
- **Monthly:** once a fund house publishes last month's portfolio (usually by the 10th), the job finds the file on its disclosure page and replaces only that fund house's holdings.
- **Twice a year:** AMFI's large/mid/small-cap list, when the January or July edition is out.

If a source is down or changes its format, the job keeps the previous data and notes it in the run summary. Changed data is committed and the site rebuilds.

## The sample report

[The sample](https://mananranka217.github.io/mf-lookthrough/) runs the same idea on ten well-known funds. Change the amount in each fund and every number updates. These figures assume ₹1 lakh in each of the ten funds. Holdings are as on 30 Nov 2026 and NAVs run to 10 Dec 2026.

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

**Funds in the sample:** Parag Parikh Flexi Cap, Nippon India Large Cap, Tata Large Cap, DSP Large & Mid Cap, Nippon India Growth Mid Cap, DSP Midcap, Nippon India Small Cap, Tata Small Cap, Nippon India Multi Cap and Tata Digital India. All are Direct plans with the Growth option.

## How it works

`docs/app/index.html` is the tool. It runs fully in your browser, on data built by `scripts/build_universe.py`. The sample report has its own steps:

1. `scripts/fetch_data.sh` downloads the official sources: the fund houses' monthly portfolio workbooks, AMFI's market-cap list and AMFI NAV history.
2. `scripts/parse_holdings.py` reads four different workbook layouts. It finds each header row by its ISIN column, keeps equity lines by ISIN type and normalises weights to % of net assets.
3. `scripts/analyze.py` joins holdings on ISIN and tags each stock with its AMFI market-cap class. Where an ISIN changed after a stock split, it matches by name instead. It then groups AMFI industries into 12 sectors and computes every return and risk metric. The output is written to `docs/data.json`.
4. `docs/index.html` is the sample report, a single page with no build step. The look-through, overlap, portfolio returns and XIRR are recomputed in the browser whenever an amount changes.

To run it yourself:

```bash
pip install -r requirements.txt
bash scripts/fetch_data.sh
python3 scripts/parse_holdings.py
python3 scripts/analyze.py
python3 -m http.server -d docs 8000   # the tool is at http://localhost:8000/app/
```

## Definitions

- **Look-through weight** of a stock = Σ over funds (your share in the fund × the stock's % of the fund's net assets).
- **Overlap** of two funds = Σ over common stocks of the smaller of the two weights.
- **SIP XIRR**: ₹10,000 a month, invested on the first trading day of each month for five years and valued at the latest NAV.
- **Risk**: daily returns over three years, with a 6% risk-free rate. Max drawdown and down capture use the last five years.
- **Benchmark**: Nifty 50 TRI, tracked through the UTI Nifty 50 Index Fund (Direct), which carries about 0.2% a year in costs.

## How AI was used

I chose the scope and the sample funds, and used Claude as an agent for the rest of the pipeline: sourcing the files, writing the parser, the analysis and the page. Every result was checked:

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
