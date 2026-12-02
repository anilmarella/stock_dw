SELECT
    ticker,
    cik,
    name,
    ingested_at,
    ingest_date
FROM {{ source('sec', 'company_tickers') }}
