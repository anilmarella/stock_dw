# Point-in-Time Stock Data Warehouse

## Layers

```mermaid
%%{init: {'flowchart': {'curve': 'linear'}}}%%
flowchart LR
    subgraph raw["Raw (Parquet, data/raw)"]
        raw_tickers[sec/company_tickers]
        raw_prices[tiingo/prices]
        raw_facts[sec/companyfacts]
    end

    subgraph staging["Staging (views)"]
        stg_tickers[stg_sec__company_tickers]
        stg_prices[stg_tiingo__prices]
        stg_facts[stg_sec__companyfacts]
    end

    subgraph datasets["Datasets (point-in-time)"]
        subgraph intermediate["Intermediate (building blocks)"]
            int_ticker_map[int_ticker_map]
            int_splits[int_splits]
            int_sec_facts["int_sec_facts<br/><i>incremental</i>"]
        end
        ds_security[ds_security]
        ds_price_daily["ds_price_daily<br/><i>incremental</i>"]
        ds_eps_annual["ds_eps_annual<br/><i>incremental</i>"]
        ds_eps_quarterly["ds_eps_quarterly<br/><i>incremental</i>"]
    end

    subgraph features["Features (Python, computed on query)"]
        feature_fns["features/<br/><i>pandas functions</i>"]
        mcp(["MCP server"])
    end

    raw_tickers --> stg_tickers
    raw_prices --> stg_prices
    raw_facts --> stg_facts

    stg_tickers --> int_ticker_map
    stg_tickers --> int_splits
    stg_prices --> int_splits
    stg_facts --> int_sec_facts

    int_ticker_map --> ds_security
    int_ticker_map --> ds_price_daily
    stg_prices --> ds_price_daily
    int_splits --> ds_price_daily
    int_splits --> ds_eps_annual
    int_splits --> ds_eps_quarterly
    int_sec_facts --> ds_eps_annual
    int_sec_facts --> ds_eps_quarterly

    ds_security --> feature_fns
    ds_price_daily --> feature_fns
    ds_eps_annual --> feature_fns
    feature_fns --> mcp

    classDef rawNode fill:#eceff1,stroke:#607d8b,color:#263238
    classDef stgNode fill:#e3f2fd,stroke:#1e88e5,color:#0d47a1
    classDef intNode fill:#fff8e1,stroke:#f9a825,color:#5d4037
    classDef dsNode fill:#e8f5e9,stroke:#43a047,color:#1b5e20
    classDef featNode fill:#f3e5f5,stroke:#8e24aa,color:#4a148c

    class raw_tickers,raw_prices,raw_facts rawNode
    class stg_tickers,stg_prices,stg_facts stgNode
    class int_ticker_map,int_splits,int_sec_facts intNode
    class ds_security,ds_price_daily,ds_eps_annual,ds_eps_quarterly dsNode
    class feature_fns,mcp featNode

    style raw fill:none,stroke:#607d8b,stroke-width:2px
    style staging fill:none,stroke:#1e88e5,stroke-width:2px
    style intermediate fill:none,stroke:#f9a825,stroke-width:2px
    style datasets fill:none,stroke:#43a047,stroke-width:2px
    style features fill:none,stroke:#8e24aa,stroke-width:2px
```
