# Design

## Goal
30 well-known US stocks + SPY (benchmark), daily history from 2010, then daily updates.
Descriptive analytics only. Runs locally. Free data and tools.

## Point-in-time rules
- Every row has `about_date` (what day it describes), `known_as_of` (when the world knew it) and `ingested_at` (when we got it).
- Raw data is append-only. Corrections arrive as new versions.
- Queries take an `as_of` date and only see rows with `known_as_of <= as_of` (and, for versioned rows, `known_until > as_of` or null).

## Sources
- **Tiingo**: raw (unadjusted) daily prices, split factor, dividends. Free API key.
- **SEC EDGAR companyfacts**: fundamentals. The `filed` date is `known_as_of`. Needs a User-Agent with contact info.

## Identity
- `ingestion/tickers.txt` is the only hand-edited list.
- Ingestion fetches each new ticker's CIK from SEC (`company_tickers.json`).
- `ds_security`: `security_key`, `ticker`, `cik`, `name`. CIK joins prices to fundamentals.

## Layers
1. `ingestion/`: Python pulls → Parquet in `data/raw/source=<src>/dataset=<ds>/ingest_date=<date>/<name>_<HHMMSS UTC>.parquet`
   - `ingest.py` (entry), `common.py`, `sec.py` (CIKs + fundamentals), `tiingo.py` (prices). One file per source, an exception to the few-files rule.
2. `transformation/`: dbt v2 (Rust engine, built-in DuckDB adapter) → `data/warehouse.duckdb` (prod) / `data/dev_warehouse.duckdb` (dev)
3. `serving/`: `panels/` (one SQL file per panel + `load()`), `factors/` (`registry`, `definitions`: formulas only), `engine.py` (`compute()`: panels → factors → trimmed rows) and `mcp_server.py`. Dependencies go one way: panels know nothing about factors, factors know nothing about SQL.

`data/` is gitignored. One `pyproject.toml` (uv, Python 3.12). `make run_pipeline` = ingest, then `dbt build --select staging intermediate datasets`.

## dbt layers
Rule: each layer reads only from the layers before it; no dataset reads another dataset.
- **staging** (views): 1:1 with raw. Renames, casts types, filters to 10-K/10-Q (+ amendments). No joins.
- **intermediate** (`int_`): building blocks, not for users. Reads staging only.
  - `int_ticker_map`: every ticker ↔ CIK pair seen.
  - `int_splits`: one row per split with the running `cuml_split_factor`.
  - `int_sec_facts`: every SEC fact, one row per fact per filing (incremental).
- **datasets** (`ds_`): point-in-time data people and factors read. Hedge funds call these datasets (security master, market data, fundamentals). Reads staging + intermediate.
  - `ds_security`, `ds_price_daily` (every price version), `ds_eps_annual`, `ds_eps_quarterly`.
- Factors live outside dbt, in Python (see Factors).
- Rejected: storing derived data (returns, factors) in tables. Precomputed returns use the latest price version, so they're wrong for an earlier `as_of`.

## Incremental models
Standard dbt pattern: `is_incremental()` + `ingested_at > (SELECT MAX(ingested_at) FROM {{ this }})`.
- `int_sec_facts`: append; anti-join skips facts already stored (daily SEC pulls repeat history).
- `ds_price_daily`: delete+insert on (`security_key`, `about_date`, `version_no`). For each day the new rows touch, the stored current version is reloaded, new versions are added after it, and its `known_until` is closed (type 2 history, built incrementally).
- `ds_eps_annual`: append.
- `ds_eps_quarterly`: append. New facts are compared with the latest stored value of their quarter; only new quarters, restatements and derived Q4s are added.
- `int_ticker_map`, `int_splits`, `ds_security`: full rebuild (tiny).
- A schema change (new column) on an incremental model needs one `--full-refresh`.
- A split that arrives late or is corrected changes past `cuml_split_factor`: `ds_price_daily --full-refresh`.
- Verified on scratch copies: rolling back recent ingests and running incremental gives identical tables.

## Adjusted prices
Never stored. `cuml_split_factor` = running product of split factors (from `int_splits`, on `ds_price_daily`). Split-adjusted close for day d as seen on date A = `close_d * cuml_split_factor_d / cuml_split_factor_A`.
Dividend-adjusted: `growth_of_1usd` (what $1 is worth with dividends reinvested) is computed in the prices panel. Returns are fractions (`_frac`: 0.10 = +10%). A return over n days = `tr_index / tr_index n days ago - 1`.

## Factors (pandas functions, computed on query)
- **Factor:** a number per stock per day expected to help explain returns (momentum, volatility, value, size). ML calls it a "feature"; we use the quant term, alongside panels. Strictly, liquidity (`avg_dollar_volume_21d`) isn't a factor, but the shorthand is common.
- **Goal changed:** the demo is MCP-only, so factors are Python, not SQL in the warehouse. The MCP shows the load SQL and each factor's code.
- **A factor = a pandas function** in `serving/factors/definitions.py` (where people add factors), registered with `@factor(category=..., description=..., panels=...)`. `panels` maps a panel to the calendar days of history it needs before the first output day, e.g. `{"prices": 7, "earnings": 7}`.
  - **Panel** = one dataset as known on `as_of`, keyed by (ticker, about_date). Datasets store every version; panels show what was known on one date (quant term: a stocks × days table). Not called datasets or views, to avoid clashing with dbt datasets and SQL views.
  - It receives one panel per argument, already filtered to what was known on `as_of`, indexed by (ticker, about_date), and returns a Series on that index. It never reads the warehouse, so it can't see past `as_of`.
  - The framework (not the factor) loads data in DuckDB: one SQL file per panel (`serving/panels/<panel>.sql`; a new panel = a new file), with the largest lookback any requested factor needs. The loader is generic: panel-specific logic lives in the panel's SQL, and each query only gets the parameters it uses.
  - **Point-in-time is handled by the panels, not the factors.** Each panel filters to what was known on `as_of` and split-adjusts to the share basis on `as_of` (prices, volume, dividends, EPS; `cuml_split_factor_as_of` = the latest one known on `as_of`, not the latest loaded row). Factors are plain formulas and never touch `cuml_split_factor`. Ratios are unaffected, since the `as_of` factor cancels.
  - **Panels (3):** `market` (`market_return_frac`: SPY's daily return, for beta; a separate panel so `prices` returns only the tickers asked for), `prices` (daily, split-adjusted, `total_return_frac`, `growth_of_1usd`, plus `raw_close` / `version_no` / `known_as_of` for `get_prices`) and `earnings` (each trading day gets `eps_ttm` from the latest filing on or before it: the last 4 quarters, each at its latest value filed by then, summed only if consecutive). All are on the same (ticker, about_date) index, so factors join them with plain arithmetic. The annual-EPS panel was dropped: TTM is fresher and is what P/E uses.
  - **Readable definitions:** each factor writes its formula inline (groupby / rolling / shift), no helper module, even if a few lines repeat.
- **Changing a formula** = a new name (`vol_63d_v2`), since nothing is stored and old answers would silently change.
- **Factors (7), 1–2 popular ones per category:** momentum `mom_12_1` (12 months back to 1 month back), `ret_21d` (short-term reversal); volatility `vol_63d` (annualised), `beta_252d` vs SPY (covariance / variance); value `pe_ratio` (close / TTM EPS, empty if EPS ≤ 0), `earnings_yield` (TTM EPS / close); liquidity `avg_dollar_volume_21d`. Dropped as near-duplicates: `ret_1d/63d/252d`, `vol_21d`, `drawdown_252d`.
- **Usage pattern:** training / validation / test = 2–3 calls with different date ranges and `as_of`. `materialize_factors` saves a set to `data/sandbox.duckdb`, logged in `_manifest` (factors, tickers, as_of, dates), so anyone can see how it was made. Delete the file to discard.
- **Sandbox is a separate DuckDB file:** DuckDB allows one writer per file, so writing into the warehouse would block `dbt build`.
- Rejected:
  - SQL table functions generated by dbt from a Jinja registry: worked, but only useful if people query SQL directly.
  - Feast (a feature store): expects precomputed feature tables (wrong for earlier `as_of`) and has no idea of versions (`known_until`).
  - Ibis (Python → SQL): wordier generated SQL, a new library; pandas is what ML engineers write.
- **Scale:** pandas holds everything in memory. At thousands of tickers, process tickers in batches (factors are per ticker; the market panel is small), or switch to Polars.
- **Look-back inside the frame** (e.g. `shift(-1)`) isn't blocked. A generic test would compute, cut the last N days, recompute and compare.

## AI layer (`serving/mcp_server.py`)
- Local MCP server (official `mcp` Python package). Reads the warehouse read-only, opening DuckDB per call so `dbt build` can still write. Every data tool requires `as_of`. No raw-SQL tool. Results capped at 5000 rows.
- Tools: `list_securities`, `get_prices` (reads the prices panel: split-adjusted to `as_of`, plus `raw_close`, `version_no`, `known_as_of`, `total_return_frac`), `list_factors` (name, description, panels, code), `get_factors` (rows + load SQL + factor code), `materialize_factors`, `list_materialized`.

## Decisions and compromises
- **`security_key` = md5(CIK).** Not FIGI (no source uses it). CIK survives ticker renames. It breaks if a second share class (GOOG + GOOGL) is added, so a `unique` test on `security_key` guards against that.
- **Ticker renames:** edit `tickers.txt` (FB → META). The new ticker resolves to the same CIK, so it gets the same `security_key`. Prices from both tickers merge into one history, and `ds_security` shows the latest ticker.
- **SPY is prices only.** It's a fund with no company financials (companyfacts returns 404), so it's used purely as a benchmark.
- **Incremental prices, completed days only.** New tickers backfill from 2010. Existing tickers re-pull the last 7 days to catch late corrections. The end date is the last completed day: today only after 6 pm ET, else yesterday, so partial bars never land. A ticker is skipped if it was already fetched up to that end date (`data/ingest_state.json`).
- **Fundamentals: once a day, new filings only.** SEC only serves the whole file per company, so each company is fetched at most once a day, and only facts from filings not already in raw are written.
- **Retries and exit code.** HTTP 429/5xx retry with backoff. Ingestion exits non-zero if any ticker fails.
- **Raw files carry a time suffix**, so same-day runs never overwrite each other.
- **Skipped GOOG and BRK-B.** GOOG would duplicate GOOGL. BRK-B reports EPS per Class A share.
- **Tiingo's adjusted columns are dropped.** They're adjusted as of today, which is look-ahead. We compute our own.
- **Price `known_as_of`:** first seen = the trading day; a later changed value = the ingest date.
- **Price versions:** a hash of the values is compared between ingests; a new version only when it changes (a revert also counts). `known_until` = next version's `known_as_of`. Example: 31 prices for 2026-11-09 got revised volumes on 11-11; as of 11-10 the old volume is returned.
- **Prices need a CIK.** A ticker missing from SEC's list is dropped from `ds_price_daily`.
- **Fundamentals:** repeated facts collapse to the first one ingested. SEC filings never change; a correction comes as a new filing (10-K/A).
- **Restructured companies:** GOOGL (2015), DIS (2019) and XOM (2026, new CIK 2115436; old CIK 34088) got new CIKs. Earlier fundamentals sit under the old CIK and aren't fetched. Fix if needed: a small `predecessor_ciks.csv`.
- **Quarterly EPS (`ds_eps_quarterly`).** A quarter is keyed by `period_end`; `fiscal_year`/`fiscal_period` describe the filing, not the number, so they're ignored.
  - Each 10-Q repeats last year's quarter. The same value (up to cent rounding, after splits) is not a new version. A different value is a restatement, known from that filing date (JPM Q1 2012 London Whale 1.31 → 1.19; MSFT and BA 2017 revenue rules).
  - Q4 = full year − 9 months, only from that year's own 10-K and only if Q4 wasn't filed (AAPL's Jan 2010 10-K/A gave a bogus 4.61). `is_derived` flags it, as point-in-time vendors do.
  - EPS doesn't add up exactly across quarters, so a derived Q4 can be a few cents off.
  - `calendar_quarter` (e.g. 2024-Q3) from 45 days before `period_end`, so a quarter ending Jan 1 is still Q4. Fiscal quarter isn't derived (each company's fiscal year differs; SEC's labels describe the filing).
- **Share basis.** EPS is filed on the share basis of its filing date; `cuml_split_factor_as_of_filing` moves it onto any later basis.
- **Split/dividend known on the ex-date.** Tiingo has no announcement date.
- **Rolling factors need a full window**, e.g. `vol_63d` is null for the first 63 days.
- **Tests:** `tests/assert_datasets_no_lookahead.sql` (no price known before its day, no EPS filed on/before its period end), plus unique/not_null in schema files.

## Known gaps
- **Survivorship bias:** the list is today's big companies.
- **Real price corrections** are rare (only volume revisions seen so far).
- **Multi-class companies:** V has no plain diluted EPS (per class). GOOGL and META have no single cover-page share count. MA's share counts are sparse.
- **Split corrections aren't versioned:** `cuml_split_factor` uses the latest split factors for every price version.
- **PFE's Viatris spin-off (2020-11-17)** comes from Tiingo as a 1.054 split, so EPS gets moved by it as if shares changed.
- **Tagging errors in SEC data are kept as filed.** AMZN's 2012 10-K swaps 2011 and 2012 quarterly EPS; the next filing fixes it.
- **Gaps in quarterly EPS:** TSLA 2012–2016 and GOOGL 2015 (Alphabet change).
- **XOM fundamentals** only start in Aug 2026 (new CIK).

## Demo highlights
- **Splits:** NVDA (2021, 2024), AAPL (2014, 2020), TSLA, AMZN, GOOGL, AVGO, WMT. Naive adjusted prices show values nobody saw at the time.
- **EPS restated after a split:** NVDA's fiscal-2021 diluted EPS was first filed as 6.90 (2021-02-26) and later as 1.73 (2022-03-18).
- **Price correction as of:** AAPL 2026-11-09 volume differs as of 11-10 vs 11-12.
- **Factor check:** NVDA 2021-03-01: `ret_21d` 0.0606, `mom_12_1` 0.935, `vol_63d` 0.384, `beta_252d` 1.3485, `pe_ratio` 80.4.
- **Different fiscal years:** NVDA's ends in January, AAPL's in September, MSFT's in June.
- **Full build in ~2 s:** factors are computed on query, not at build time.
- **P/E filing delay:** NVDA's quarter ending 2021-01-31 was only filed on 2021-02-26. On 2021-02-01 the P/E known then is 86.7 (TTM EPS 6.11); using that quarter by its period end gives 76.8 (TTM 6.89), which is look-ahead.

## Open
1. README.md as the demo walkthrough (layer diagram started).
