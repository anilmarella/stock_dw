-- Earnings known on each trading day: the latest ds_earnings row filed on or before that day (and by $as_of).
-- Split-adjusted to the share basis on $as_of, the same basis as prices.
WITH as_of_basis AS (
    SELECT
        security_key,
        ARG_MAX(cuml_split_factor, about_date) AS cuml_split_factor_as_of
    FROM datasets.ds_price_daily
    WHERE
        known_as_of <= $as_of
        AND (known_until IS NULL OR known_until > $as_of)
        AND about_date <= $as_of
    GROUP BY security_key
),

securities AS (
    SELECT security_key, ticker
    FROM datasets.ds_security
    WHERE $tickers IS NULL OR ticker IN (SELECT UNNEST($tickers))
),

trading_days AS (
    SELECT DISTINCT
        security_key,
        about_date
    FROM datasets.ds_price_daily
    WHERE
        known_as_of <= $as_of
        AND about_date BETWEEN $start - TO_DAYS($lookback) AND LEAST($as_of, $end)
),

adjusted AS (
    SELECT
        ern.security_key,
        ern.known_as_of,
        ern.last_quarter_end,
        ern.last_fiscal_year_end,
        ern.cuml_split_factor_as_of_filing / bas.cuml_split_factor_as_of AS adj_factor,
        ern.eps_last_quarter * adj_factor AS eps_last_quarter,
        ern.eps_ttm * adj_factor AS eps_ttm,
        ern.eps_annual * adj_factor AS eps_annual
    FROM datasets.ds_earnings AS ern
    INNER JOIN as_of_basis AS bas ON ern.security_key = bas.security_key
    WHERE ern.known_as_of <= $as_of
)

SELECT
    sec.ticker,
    day.about_date,
    ern.eps_last_quarter,
    ern.eps_ttm,
    ern.eps_annual,
    ern.last_quarter_end,
    ern.last_fiscal_year_end,
    ern.known_as_of
FROM trading_days AS day
INNER JOIN securities AS sec ON day.security_key = sec.security_key
ASOF INNER JOIN adjusted AS ern ON day.security_key = ern.security_key AND day.about_date >= ern.known_as_of
