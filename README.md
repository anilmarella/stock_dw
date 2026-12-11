# Point-in-Time Stock Data Warehouse

## Layers

```mermaid
flowchart TB
    subgraph SRC["<b>Sources</b>"]
        direction LR
        TII["<div style='white-space:nowrap'><b>Tiingo</b> (market data)</div><div style='text-align:left;white-space:nowrap'>• daily prices<br/>• splits, dividends</div>"]
        SEC["<div style='white-space:nowrap'><b>SEC EDGAR</b> (fundamentals)</div><div style='text-align:left;white-space:nowrap'>• 10-K / 10-Q filings<br/>• EPS</div>"]
        TII ~~~ SEC
    end

    subgraph ING["<b>Ingestion</b> · Python, Parquet"]
        direction LR
        FETCH["<div style='white-space:nowrap'><b>Catch-up fetch</b> (get what's new)</div><div style='text-align:left;white-space:nowrap'>• backfill from 2010<br/>• re-pull last 7 days<br/>• completed days only</div>"]
        RAW["<div style='white-space:nowrap'><b>Raw Parquet</b> (keep everything)</div><div style='text-align:left;white-space:nowrap'>• append-only<br/>• ingested_at on every row</div>"]
        FETCH --> RAW
    end

    subgraph TRF["<b>Transformation</b> · dbt on DuckDB"]
        direction LR
        STG["<div style='white-space:nowrap'><b>Staging</b> (clean)</div><div style='text-align:left;white-space:nowrap'>• rename, cast, filter<br/>• no joins</div>"]
        INT["<div style='white-space:nowrap'><b>Intermediate</b> (building blocks)</div><div style='text-align:left;white-space:nowrap'>• ticker ↔ CIK map<br/>• splits<br/>• EPS versions</div>"]
        DS["<div style='white-space:nowrap'><b>Datasets</b> (point-in-time truth)</div><div style='text-align:left;white-space:nowrap'>• every version kept<br/>• known_as_of, known_until<br/>• incremental</div>"]
        STG --> INT --> DS
    end

    subgraph SRV["<b>Serving</b> · Python, pandas, pandera"]
        direction TB
        MCP["<div style='white-space:nowrap'><b>MCP server</b> (entry point for AI agents)</div><table style='white-space:nowrap;border-collapse:collapse'><tr><th style='text-align:left;padding:2px 10px;border-bottom:1px solid #a48fe0'>tool</th><th style='text-align:left;padding:2px 10px;border-bottom:1px solid #a48fe0'>input</th><th style='text-align:left;padding:2px 10px;border-bottom:1px solid #a48fe0'>output</th></tr><tr><td style='text-align:left;padding:2px 10px'>list_securities</td><td style='text-align:left;padding:2px 10px'>as_of</td><td style='text-align:left;padding:2px 10px'>tickers with data</td></tr><tr><td style='text-align:left;padding:2px 10px'>get_prices</td><td style='text-align:left;padding:2px 10px'>ticker, dates, as_of</td><td style='text-align:left;padding:2px 10px'>daily prices</td></tr><tr><td style='text-align:left;padding:2px 10px'>list_factors</td><td style='text-align:left;padding:2px 10px'>—</td><td style='text-align:left;padding:2px 10px'>formulas, inputs, schemas</td></tr><tr><td style='text-align:left;padding:2px 10px'>get_factors</td><td style='text-align:left;padding:2px 10px'>factors, tickers, dates, as_of</td><td style='text-align:left;padding:2px 10px'>values + SQL + code</td></tr><tr><td style='text-align:left;padding:2px 10px'>materialize_factors</td><td style='text-align:left;padding:2px 10px'>same + table name</td><td style='text-align:left;padding:2px 10px'>saved training set</td></tr><tr><td style='text-align:left;padding:2px 10px'>list_materialized</td><td style='text-align:left;padding:2px 10px'>—</td><td style='text-align:left;padding:2px 10px'>saved sets + recipes</td></tr></table>"]

        subgraph ENG["<b>Engine</b> · runs per request, on the fly, nothing precomputed"]
            direction LR
            PAN["<div style='white-space:nowrap'><b>Panels</b> (snapshot as of a date)</div><div style='text-align:left;white-space:nowrap'>• datasets as known on as_of<br/>• split-adjusted to as_of</div>"]
            FAC["<div style='white-space:nowrap'><b>Factors</b> (formulas)</div><div style='text-align:left;white-space:nowrap'>• independent functions<br/>• typed input / output<br/>• run in dependency order</div>"]
            SBX["<div style='white-space:nowrap'><b>Sandbox</b> (optional)</div><div style='text-align:left;white-space:nowrap'>• materialized training sets<br/>• with their recipe</div>"]
            PAN --> FAC -.-> SBX
        end

        MCP -->|"tickers, dates, as_of"| ENG
    end


    SRC --> ING --> TRF --> SRV

    classDef src fill:#e6e8ec,stroke:#6b7385,color:#1f2330
    classDef box fill:#ffffff,stroke:#6f4fd0,color:#1f2330
    class TII,SEC src
    class FETCH,RAW,STG,INT,DS,PAN,FAC,SBX,MCP box
    style SRC fill:#f4f5f7,stroke:#6b7385
    style ING fill:#f4f1fd,stroke:#a48fe0
    style TRF fill:#f4f1fd,stroke:#a48fe0
    style SRV fill:#f4f1fd,stroke:#a48fe0
    style ENG fill:#ffffff,stroke:#a48fe0,stroke-dasharray:4
```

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
- **Factors as pandas functions**
  - Written in `serving/factors/definitions.py`.
  - Each factor names the **panels** it needs: one dataset as known on `as_of`, split-adjusted to `as_of` (`serving/panels/`).
  - On each request, the engine fills each panel's SQL with `as_of`, tickers, dates and look-back, then runs the functions.
  - Nothing is precomputed, so an old `as_of` never sees later corrections.
- **MCP server for AI agents**
  - Ask in plain English. Every tool needs `as_of`.
  - Answers include the SQL that ran and the factor code.
  - Saved training sets come with a log of how they were made.
