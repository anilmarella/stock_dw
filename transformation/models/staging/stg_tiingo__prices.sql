SELECT
    ticker,
    CAST(LEFT(date, 10) AS DATE) AS about_date,
    open,
    high,
    low,
    close,
    volume,
    divcash AS dividend_cash,
    splitfactor AS split_factor,
    ingested_at,
    ingest_date
FROM {{ source('tiingo', 'prices') }}
