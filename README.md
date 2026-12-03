# Point-in-Time Stock Data Warehouse

## Layers

![Lineage: raw sources → staging → intermediate → datasets → features (MCP server)](docs/lineage.png)

### Ingestion (`ingestion/`)
- **Tech:** Python (uv), requests, Parquet. Free data from Tiingo (prices) and SEC EDGAR (filings).
- **Path:** `data/raw/source=<src>/dataset=<ds>/ingest_date=<date>/<name>_<HHMMSS>.parquet`
- **Append-only**
  - Nothing is overwritten; every value we ever received is kept with its `ingested_at`.
- **Catch-up on every run**
  - New tickers backfill from 2010; existing ones re-pull the last 7 days to pick up corrections.
  - Only completed trading days are fetched, and SEC filings are written only if new.
  - Missed a few days? The next run fills the gap.

### Transformation (`transformation/`)
- **Tech:** dbt v2 on DuckDB.
- **Path:** by dbt target
  - `dev` → `data/dev_warehouse.duckdb`
  - `prod` → `data/warehouse.duckdb`
- **Staging (`stg_`, views)**
  - One view per raw file: rename, cast types, keep only 10-K/10-Q filings. No joins.
  - Stamps `about_date` (the day a value describes) and `known_as_of` (the day the world could see it).
- **Intermediate (`int_`)**
  - Building blocks, not for users: ticker ↔ CIK map, running split index, every SEC fact once per filing.
- **Datasets (`ds_`, point-in-time)**
  - What people read: security master, daily prices, annual and quarterly EPS.
  - A changed price becomes a new version (`known_as_of` / `known_until`); a restated EPS is a new row from its filing date.
  - Any query can ask "what did we know on date X?".
  - Big models are incremental: each run only processes rows ingested since the last one.

### Serving (`serving/`)
- **Tech:** Python, pandas, DuckDB (read-only), MCP server.
- **Path:**
  - Reads `data/warehouse.duckdb`
  - Saves training sets to `data/sandbox.duckdb`
- **Features as pandas functions**
  - Written in `serving/features/definitions.py`.
  - Each feature names the **panels** it needs: one dataset as known on `as_of`, split-adjusted to `as_of` (`serving/features/panels/`).
  - On each request, the engine fills each panel's SQL with `as_of`, tickers, dates and look-back, then runs the functions.
  - Nothing is precomputed, so an old `as_of` never sees later corrections.
- **MCP server for AI agents**
  - Ask in plain English. Every tool needs `as_of`.
  - Answers include the SQL that ran and the feature code.
  - Saved training sets come with a log of how they were made.
