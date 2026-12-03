-- Daily prices as known on $as_of (one version per day), plus SPY for beta.
-- Split-adjusted to the share basis on $as_of, so features never deal with splits.
WITH known AS (
    SELECT *
    FROM datasets.ds_price_daily
    WHERE
        known_as_of <= $as_of
        AND (known_until IS NULL OR known_until > $as_of)
        AND about_date <= $as_of
),

as_of_basis AS (
    SELECT
        security_key,
        ARG_MAX(cuml_split_factor, about_date) AS cuml_split_factor_as_of
    FROM known
    GROUP BY security_key
),

adjusted AS (
    SELECT
        sec.ticker,
        prc.about_date,
        prc.cuml_split_factor / bas.cuml_split_factor_as_of AS adj_factor,
        prc.open * adj_factor AS open,
        prc.high * adj_factor AS high,
        prc.low * adj_factor AS low,
        prc.close * adj_factor AS close,
        prc.volume / adj_factor AS volume,
        prc.dividend_cash * adj_factor AS dividend_cash,
        prc.close AS raw_close,
        prc.version_no,
        prc.known_as_of
    FROM known AS prc
    INNER JOIN datasets.ds_security AS sec ON prc.security_key = sec.security_key
    INNER JOIN as_of_basis AS bas ON prc.security_key = bas.security_key
    WHERE
        prc.about_date BETWEEN $start - TO_DAYS($lookback) AND LEAST($as_of, $end)
        AND ($tickers IS NULL OR sec.ticker IN (SELECT UNNEST($tickers)) OR sec.ticker = 'SPY')
)

SELECT
    ticker,
    about_date,
    open,
    high,
    low,
    close,
    volume,
    dividend_cash,
    -- daily return with dividends reinvested
    (close + dividend_cash) / LAG(close) OVER (PARTITION BY ticker ORDER BY about_date) - 1 AS total_return,
    -- the price as printed that day, and which version of it was known on $as_of
    raw_close,
    version_no,
    known_as_of
FROM adjusted
