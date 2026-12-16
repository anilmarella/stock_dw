# Point-in-Time Stock Data Warehouse

An agent-ready stock data warehouse for querying the market as it was on any date. Every query is pinned to an `as_of` date and sees only what was known by then, so nothing from the future leaks in.

- **Late filings:** earnings show up on the day they were filed, not the day the quarter ended.
- **Restatements and corrections:** old numbers are never overwritten, so you can see what was known before and after a change.
- **Splits:** prices and EPS line up with the share count on the date you picked, not today's.
- **AI agents:** Claude can query the data freely, but every question has to say "as of when", so it can't see the future either.

---

## Design
30 large US stocks + SPY, daily since 2010, from free sources. Each layer adds one guarantee:
raw data is never overwritten, every version is kept with when it became known, and point-in-time is enforced in one place before any formula runs.


```mermaid
flowchart TB
    subgraph ING["<span style='font-size:18px;color:#1f2330'><b>Ingestion</b> · Python, Parquet</span>"]
        direction LR
        TII["<div style='white-space:nowrap'><b>Tiingo</b> (market data)</div><div style='text-align:left;white-space:nowrap'>• daily prices<br/>• splits, dividends</div>"]
        SEC["<div style='white-space:nowrap'><b>SEC EDGAR</b> (fundamentals)</div><div style='text-align:left;white-space:nowrap'>• 10-K / 10-Q filings<br/>• EPS</div>"]
        FETCH["<div style='white-space:nowrap'><b>Catch-up fetch</b> (get what's new)</div><div style='text-align:left;white-space:nowrap'>• backfill from 2010<br/>• re-pull last 7 days<br/>• completed days only</div>"]
        RAW["<div style='white-space:nowrap'><b>Raw Parquet</b> (keep everything)</div><div style='text-align:left;white-space:nowrap'>• append-only<br/>• ingested_at on every row</div>"]
        TII --> FETCH
        SEC --> FETCH
        FETCH --> RAW
    end

    subgraph TRF["<span style='font-size:18px;color:#1f2330'><b>Transformation</b> · dbt on DuckDB</span>"]
        direction LR
        STG["<div style='white-space:nowrap'><b>Staging</b> (clean)</div><div style='text-align:left;white-space:nowrap'>• rename, cast, filter<br/>• no joins</div>"]
        INT["<div style='white-space:nowrap'><b>Intermediate</b> (building blocks)</div><div style='text-align:left;white-space:nowrap'>• ticker ↔ CIK map<br/>• splits<br/>• EPS versions</div>"]
        DS["<div style='white-space:nowrap'><b>Datasets</b> (point-in-time truth)</div><div style='text-align:left;white-space:nowrap'>• every version kept<br/>• known_as_of, known_until<br/>• incremental</div>"]
        STG --> INT --> DS
    end

    subgraph SRV["<span style='font-size:18px;color:#1f2330'><b>Serving</b> · Python, pandas, pandera</span>"]
        direction TB
        MCP["<div style='white-space:nowrap'><b>MCP server</b> (entry point for AI agents)</div><table style='white-space:nowrap;border-collapse:collapse'><tr><th style='text-align:left;padding:2px 10px;border-bottom:1px solid #a48fe0'>tool</th><th style='text-align:left;padding:2px 10px;border-bottom:1px solid #a48fe0'>input</th><th style='text-align:left;padding:2px 10px;border-bottom:1px solid #a48fe0'>output</th></tr><tr><td style='text-align:left;padding:2px 10px'>list_securities</td><td style='text-align:left;padding:2px 10px'>as_of</td><td style='text-align:left;padding:2px 10px'>tickers with data</td></tr><tr><td style='text-align:left;padding:2px 10px'>get_prices</td><td style='text-align:left;padding:2px 10px'>ticker, dates, as_of</td><td style='text-align:left;padding:2px 10px'>daily prices</td></tr><tr><td style='text-align:left;padding:2px 10px'>list_factors</td><td style='text-align:left;padding:2px 10px'>—</td><td style='text-align:left;padding:2px 10px'>formulas, inputs, schemas</td></tr><tr><td style='text-align:left;padding:2px 10px'>get_factors</td><td style='text-align:left;padding:2px 10px'>factors, tickers, dates, as_of</td><td style='text-align:left;padding:2px 10px'>values + SQL + code</td></tr><tr><td style='text-align:left;padding:2px 10px'>materialize_factors</td><td style='text-align:left;padding:2px 10px'>same + table name</td><td style='text-align:left;padding:2px 10px'>saved training set</td></tr><tr><td style='text-align:left;padding:2px 10px'>list_materialized</td><td style='text-align:left;padding:2px 10px'>—</td><td style='text-align:left;padding:2px 10px'>saved sets + recipes</td></tr></table>"]

        subgraph ENG["<span style='color:#1f2330'><b>Engine</b> · runs per request, on the fly, nothing precomputed</span>"]
            direction LR
            PAN["<div style='white-space:nowrap'><b>Panels</b> (snapshot as of a date)</div><div style='text-align:left;white-space:nowrap'>• datasets as known on as_of<br/>• split-adjusted to as_of</div>"]
            FAC["<div style='white-space:nowrap'><b>Factors</b> (formulas)</div><div style='text-align:left;white-space:nowrap'>• independent functions<br/>• typed input / output<br/>• run in dependency order</div>"]
            SBX["<div style='white-space:nowrap'><b>Sandbox</b> (optional)</div><div style='text-align:left;white-space:nowrap'>• materialized training sets<br/>• with their recipe</div>"]
            PAN --> FAC -.-> SBX
        end

        MCP ~~~ ENG
    end


    ING --> TRF --> SRV

    linkStyle default stroke:#6b7385,stroke-width:1.5px
    linkStyle 7 stroke:none
    classDef src fill:#e6e8ec,stroke:#6b7385,color:#1f2330
    classDef box fill:#ffffff,stroke:#6f4fd0,color:#1f2330
    class TII,SEC src
    class FETCH,RAW,STG,INT,DS,PAN,FAC,SBX,MCP box
    style ING fill:#f4f1fd,stroke:#a48fe0,color:#1f2330
    style TRF fill:#f4f1fd,stroke:#a48fe0,color:#1f2330
    style SRV fill:#f4f1fd,stroke:#a48fe0,color:#1f2330
    style ENG fill:#ffffff,stroke:#a48fe0,stroke-dasharray:4,color:#1f2330
```

---

## Key decisions
- **Factors are computed on request, never stored.** A stored value reflects the latest data, so it's wrong for any earlier `as_of`.
- **Vendor-adjusted prices are dropped.** They're adjusted as of today, which is look-ahead; split adjustment is computed per `as_of`.
- **Point-in-time lives in the panels, not the formulas.** Researchers write plain pandas; they can't leak the future by mistake.
- **No raw-SQL tool for agents.** Every tool requires `as_of`, so an agent can't bypass the rules.
- **Typed factor outputs**, checked on every run: wrong columns, types or duplicate rows fail loudly.
- **Built for scale:** append-only raw, incremental models, and each panel loaded once per request no matter how many factors use it.

---

## Demo
Prompts to run in Claude with the MCP server connected:

1. *"What stocks do you have data for as of today?"*
2. *"Show NVDA prices for June 2021 as of 2021-06-30, then as of today. Why are they different?"* (split basis)
3. *"Show NVDA's pe_ratio for February 2021 as of 2021-03-01. Why does it jump on 2021-02-26?"* (filing delay)
4. *"Show AAPL's volume for 2026-11-09 as of 2026-11-10 and as of 2026-11-12."* (data correction)
5. *"What factors are available? Show me how beta_252d is computed."* (transparent formulas)
6. *"Get mom_12_1, vol_63d and beta_252d for the tech stocks in 2024 as of 2024-12-31, rank them, and save it as tech_2024."* (training set with its recipe)
7. *"What training sets are saved, and how was tech_2024 built?"*

---

## Known gaps
- **Survivorship bias:** the list is today's large companies.
- **Multi-class companies** (V, GOOGL, META) have incomplete per-share data.
- **Split corrections aren't versioned;** prices are.

Full details: [DESIGN.md](DESIGN.md).
