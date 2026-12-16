# Design

## Goal
- 30 large US stocks + SPY (benchmark), daily from 2010, updated daily.
- Answer any question as of any past date, using only what was public then.
- Runs on a laptop with free data and tools. Built so the same design holds at hedge-fund scale.

## Point-in-time rules
Every row carries three dates:

| Column | Meaning |
|---|---|
| `about_date` | the day the number describes |
| `known_as_of` | the day the world learned it |
| `ingested_at` | the day we fetched it |

- Raw data is never overwritten. A correction is a new version with its own `known_as_of`; `known_until` closes the old one.
- Every read takes an `as_of` date and sees only rows with `known_as_of <= as_of` that weren't replaced by then.
- A past day's value never changes with a later `as_of`. Later news only affects the days after it became public.

## Layers

```mermaid
flowchart LR
    subgraph ING[Ingestion · Python]
        T[Tiingo prices] --> R[(raw Parquet<br/>append-only)]
        S[SEC filings] --> R
    end
    subgraph TRF[Transformation · dbt on DuckDB]
        STG[staging] --> INT[intermediate] --> DS[datasets]
    end
    subgraph SRV[Serving · Python]
        P[panels] --> F[factors] --> M[MCP tools]
    end
    R --> STG
    DS --> P
```

| Folder | What it holds |
|---|---|
| `ingestion/` | `ingest.py` (entry), `tiingo.py`, `sec.py`, `common.py`; writes `data/raw/source=/dataset=/ingest_date=/` |
| `transformation/` | dbt project → `data/warehouse.duckdb` (prod) or `data/dev_warehouse.duckdb` (dev) |
| `serving/` | `panels/`, `factors/`, `engine.py`, `mcp_server.py` |

- `make run_pipeline`: ingest, then `dbt build`.
- `make ui`: DuckDB's browser UI with the warehouse and sandbox attached read-only.
- `data/` is gitignored. One `pyproject.toml` (uv, Python 3.12).

## Ingestion
- **Sources:**
  - **Tiingo:** unadjusted daily prices, splits, dividends. Its adjusted columns are dropped: they're adjusted as of today, which is look-ahead.
  - **SEC EDGAR:** company facts from 10-K/10-Q filings. The filing date is `known_as_of`.
- **`ingestion/tickers.txt`** is the only hand-edited list. Each new ticker's SEC company ID (CIK) is looked up automatically.
- **Prices:**
  - New tickers backfill from 2010.
  - Existing tickers re-pull the last 7 days to catch corrections.
  - Only completed days are fetched (today only after 6 pm ET).
- **Filings:** at most once a day per company; only facts from new filings are written.
- **Raw files** have a time suffix, so same-day runs never overwrite each other.
- **Failures:** rate limits and server errors are retried with backoff. Ingestion exits with an error if any ticker fails.

## Transformation (dbt)

```mermaid
flowchart LR
    tp[stg_tiingo__prices] --> spl[int_splits]
    ct[stg_sec__company_tickers] --> spl
    ct --> map[int_ticker_map]
    cf[stg_sec__companyfacts] --> facts[int_sec_facts]
    facts --> q[int_eps_quarterly]
    facts --> a[int_eps_annual]
    spl --> q
    spl --> a
    map --> sec[ds_security]
    tp --> px[ds_price_daily]
    map --> px
    spl --> px
    q --> ern[ds_earnings]
    a --> ern
    spl --> ern
```

- **Rule:** each layer reads only from earlier layers. No dataset reads another dataset.
- **Staging:** one view per raw source. Renames, types, keeps 10-K/10-Q filings. No joins.
- **Intermediate (`int_`):** building blocks, not for users.
  - `int_ticker_map`: every ticker ↔ CIK pair seen.
  - `int_splits`: one row per split, with a running split total.
  - `int_sec_facts`: every SEC fact, once per filing.
  - `int_eps_quarterly`, `int_eps_annual`: every version of each quarter's and year's EPS.
- **Datasets (`ds_`):** what panels read.
  - `ds_security`: `security_key` (hash of CIK), ticker, CIK, name.
  - `ds_price_daily`: every version of every daily price.
  - `ds_earnings`: one row per filing date, holding the EPS known from that day on: last quarter, last 12 months (TTM), last fiscal year.
- **Nothing derived is stored** (returns, ratios). A stored value uses the latest data, so it's wrong for any earlier `as_of`.

### Updates (incremental)
- Each run processes only rows ingested since the last run.

| Model | How it updates |
|---|---|
| `int_sec_facts`, `int_eps_annual` | add new rows |
| `int_eps_quarterly` | add only new quarters, restatements and derived Q4s |
| `ds_price_daily` | add new versions and close the old version's `known_until` |
| `ds_earnings` | recompute filing dates that got new EPS |
| `int_ticker_map`, `int_splits`, `ds_security` | rebuild (tiny) |

- A new column on an incremental model needs one `--full-refresh`.
- A late or corrected split needs `ds_price_daily --full-refresh`.
- Checked: rolling back recent ingests and re-running gives identical tables.

### Prices
- A new version is created only when a day's values change between ingests.
- `known_as_of` = the trading day when first seen; the ingest date for a later change.
- Example: 31 prices for 2026-11-09 got revised volumes on 11-11. As of 11-10, the old volume is returned.
- Splits and dividends are known on the ex-date (Tiingo has no announcement date).

### Earnings
- **Filing date, not quarter end.** NVDA's quarter ending 2026-10-25 was filed 2026-12-09. Until then, TTM EPS stays 7.91 (the four quarters through July); from Dec 9 it's 9.31.
- **Quarters are keyed by end date.** SEC's fiscal-year labels describe the filing, not the number, and fiscal years differ by company (NVDA's ends in January), so they're ignored. `calendar_quarter` lines companies up.
- **Restatements:** each 10-Q repeats last year's quarter. The same value is not a new version; a different one is a restatement, known from its filing date (JPM Q1 2012: 1.31 → 1.19).
- **Q4** is rarely filed on its own, so it's the full year minus three quarters, from that year's 10-K only. `is_derived` flags it. It can be a few cents off.
- **TTM** is summed only if four back-to-back quarters cover 250–300 days.
- **Share basis:** EPS is stored on the share count of its filing date and moved to the `as_of` share count when read.

## Split adjustment
Adjusted prices are never stored; each read adjusts to the share count on its `as_of`.

```mermaid
flowchart LR
    A["cuml_split_factor<br/>running product of splits since 2010"] --> C["adj_factor =<br/>cuml_split_factor / cuml_split_factor_as_of"]
    B["cuml_split_factor_as_of<br/>latest value known on as_of"] --> C
    C --> D["prices × adj_factor<br/>volume ÷ adj_factor"]
```

- The running factor counts forward from 2010, so old values never change when a new split arrives.
- EPS on the `as_of` basis = `eps × cuml_split_factor_as_of_filing / cuml_split_factor_as_of`.
- Example: NVDA's close as of 2021-06-30 is about $800; as of today the same day shows about $20 (after the 2021 and 2024 splits).

## Serving

```mermaid
flowchart LR
    Q["request<br/>panels, factors, tickers,<br/>start, end, as_of"] --> E[engine]
    E --> L["load each panel once<br/>(filtered to as_of)"]
    L --> R["run factors<br/>in dependency order"]
    R --> J["join into one table<br/>trim to start..end"]
    J --> T1[get_data]
    J --> T2[materialize]
    J --> T3[plot]
```

### Panels
- **A panel = one dataset as known on `as_of`**, one row per ticker per day, split-adjusted to `as_of`.
- **All point-in-time logic lives in the panels.** Factors never see versions or split factors.
- **One SQL file + one schema per panel** (`serving/panels/`). A new panel is a new file; tools pick it up automatically.
- **Two panels:**
  - `prices`: daily prices, plus `raw_close` (as printed), `version_no` and `known_as_of`.
  - `earnings`: each trading day gets the latest filing on or before it.
- **Plain columns only.** Anything one factor needs is computed in that factor.
- Kept separate rather than one big panel: each factor loads only what it needs, and a new dataset doesn't grow one huge query.

### Factors
- **A factor = a pandas function** in `serving/factors/definitions.py`, registered with `@factor(category, description, inputs)`.
- **Inputs:** `PanelInput` or `FactorInput` (another factor), each with `lookback_days` (history needed per output day). `tickers` pins fixed tickers (beta reads SPY).
- **Typed:** `def ret_21d(ret_1d: DataFrame[Ret1d]) -> DataFrame[Ret21d]`.
  - Each schema (pandera) defines the row key and one column named after the factor.
  - Every output is checked: names, types, no duplicate or empty keys, no extra columns.
  - At startup, each parameter's type must match what it's given.
- **Row key:** per ticker and day (`TickerDay`) or per day (`Day`). Both sit at the top of `definitions.py`; the registry supplies nothing, so `definitions.py` is a convention anyone can follow.
- **Formulas are written inline**, with no helper module, so each one reads on its own.
- **A changed formula gets a new name** (`vol_63d_v2`). Nothing is stored, so old answers would silently change otherwise.

| Category | Factors |
|---|---|
| Return | `ret_1d` = (close + dividend) / previous close − 1 |
| Momentum | `mom_12_1` (12 months back to 1 month back), `ret_21d` |
| Volatility | `vol_63d` (annualised), `beta_252d` vs SPY |
| Value | `pe_ratio` (close / TTM EPS, empty if EPS ≤ 0), `earnings_yield`, `pe_zscore_252d` |
| Liquidity | `avg_dollar_volume_21d` |
| Composite | `value_momentum` (average daily rank on earnings yield and momentum) |
| Market | `median_pe` (one row per day) |

- Rolling factors are empty until their window is full (`vol_63d`: first 63 days).
- Ranks and medians only see the tickers in the request.

### Engine (`compute`)
1. Builds the graph of factors and the factors they read; a loop is an error.
2. Walks it backwards from `start` with each input's `lookback_days`, to find how early to load each panel.
3. Loads each panel once, runs factors in order and checks each output.
4. Joins the requested panels and factors onto the most detailed row key; per-day values repeat on every ticker. A column found in two panels gets the panel's name as a prefix.

### MCP server (`serving/mcp_server.py`)
- Every data tool requires `as_of`. There's no raw-SQL tool, so an agent can't skip the rules.
- The warehouse is opened read-only, per call, so `dbt build` can still write.

| Tool | Returns |
|---|---|
| `list_securities(as_of)` | stocks with prices known by then |
| `list_panels()` | each panel's row key, columns, types and SQL |
| `list_factors()` | each factor's description, inputs, columns and code |
| `get_data(as_of, panels, factors, tickers, start, end)` | one table, plus the SQL and factor code that made it; capped at 5000 rows, with `truncated` set when cut |
| `materialize(table, ...same)` | saves the same table to `data/sandbox.duckdb`, logged in `_manifest` |
| `list_materialized()` | saved tables and how each was made |
| `plot(code, ...same)` | runs Claude's matplotlib code on the full table; returns the image and the exact values where each plotted column changes |

- **Sandbox is a separate file:** DuckDB allows one writer per file, so writing into the warehouse would block `dbt build`.
- **Plots** are saved to `data/plots/`. The terminal can't show images, so the path is printed.

## Decisions
- **`security_key` = hash of CIK.** A ticker rename (FB → META) keeps the same key, so history stays joined. A `unique` test catches a second share class.
- **Skipped GOOG and BRK-B.** GOOG duplicates GOOGL; BRK-B reports EPS per Class A share.
- **SPY is prices only.** It's a fund with no company filings.
- **A price needs a CIK.** Tickers missing from SEC's list are dropped.
- **Repeated SEC facts** keep the first one ingested. Filings never change; corrections come as new filings.
- **Factors in Python, not SQL.** The demo runs through MCP, and pandas is what researchers write.
- **Claude writes plot code.** Fixed chart options kept running out (markers, two lines, custom labels).
- **Rejected:**

  | Option | Why not |
  |---|---|
  | Factors stored as tables | wrong for any earlier `as_of` |
  | Factor SQL generated by dbt | only useful if people query SQL directly |
  | Feast (feature store) | expects stored features and has no versions |
  | Ibis (Python → SQL) | wordier SQL, one more library |
  | Factor columns in panels | makes panels depend on factors |
  | One panel for everything | loads every column for every factor |
  | Plain `grain=` list for factor output | checked column names only |

- **Scale:** pandas holds everything in memory. At thousands of tickers, run per-ticker factors in batches or switch to Polars. Schema checks can be switched off for large runs.
- **Tests:** `tests/assert_datasets_no_lookahead.sql` (no price known before its day; no quarter known on or before its end), plus unique and not-null checks.

## Known gaps
- **Survivorship bias:** the list is today's large companies; delisted ones are missing.
- **Today's ticker only:** `list_securities` shows META even as of 2015, when it traded as FB.
- **No share counts, so no market cap.** SEC share counts sit in `int_sec_facts` but aren't in a dataset. GOOGL and META have no single count; MA's are sparse.
- **No sectors or industries.**
- **Ranks can't be saved.** `materialize` saves panels and factors only.
- **Multi-class companies:** V has no plain diluted EPS.
- **Split corrections aren't versioned;** every price version uses the latest split factors.
- **PFE's Viatris spin-off (2020-11-17)** arrives from Tiingo as a 1.054 split, so EPS is adjusted as if shares changed.
- **SEC tagging errors are kept as filed.** AMZN's 2012 10-K swaps 2011 and 2012 quarterly EPS; the next filing fixes it.
- **Missing quarterly EPS:** TSLA 2012–2016, GOOGL 2015.
- **New company IDs:** GOOGL (2015), DIS (2019) and XOM (2026) changed CIK. Older filings sit under the old CIK and aren't fetched (XOM's EPS starts Aug 2026).
- **Look-ahead inside a formula** (e.g. `shift(-1)`) isn't blocked.
- **`plot` runs Claude's code unsandboxed** in the server. It could open the warehouse directly (skipping `as_of`), read files or use the network. Accepted for a local, single-user demo.
- **Real price corrections are rare:** only volume revisions seen so far.

## Running the demo
- After changing the server: restart it, then start a **new** Claude session. A resumed session keeps the old tool definitions.
- Close the DuckDB UI before `materialize` or `dbt build`; it locks the files.

## Demo highlights
- **Filing lag:** NVDA TTM EPS stays 7.91 from the 2026-10-25 quarter end until the 2026-12-09 filing, then 9.31.
- **P/E look-ahead:** on 2021-02-01 NVDA's P/E was 86.7 (TTM EPS 6.11). Using the quarter by its end date gives 76.8 (TTM 6.89), which nobody could compute that day.
- **Splits:** NVDA (2021, 2024), AAPL (2014, 2020), TSLA, AMZN, GOOGL, AVGO, WMT.
- **EPS restated after a split:** NVDA's fiscal-2021 EPS was filed as 6.90 (2021-02-26), later as 1.73 (2022-03-18).
- **Price correction:** AAPL's 2026-11-09 volume differs as of 11-10 vs 11-12.
- **Factor check:** NVDA 2021-03-01, as of 2026-11-20: `ret_21d` 0.0606, `mom_12_1` 0.935, `vol_63d` 0.384, `beta_252d` 1.3485, `pe_ratio` 80.4, `earnings_yield` 0.0124. SPY's beta = 1.0.
