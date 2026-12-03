-- Trailing 12-month EPS known on each trading day, from 10-Q/10-K filings made by $as_of.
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

-- every quarterly EPS value filed by $as_of (restatements are extra rows)
quarters AS (
    SELECT
        eps.security_key,
        eps.period_end,
        eps.filed_date,
        eps.is_derived,
        eps.eps * eps.cuml_split_factor_as_of_filing / bas.cuml_split_factor_as_of AS eps
    FROM datasets.ds_eps_quarterly AS eps
    INNER JOIN securities AS sec ON eps.security_key = sec.security_key
    INNER JOIN as_of_basis AS bas ON eps.security_key = bas.security_key
    WHERE eps.filed_date <= $as_of
),

-- what we know only changes on a filing date
filing_dates AS (
    SELECT DISTINCT security_key, filed_date AS known_on
    FROM quarters
),

-- on each filing date: the latest value of each quarter from the last 2 years
known_quarters AS (
    SELECT
        fil.security_key,
        fil.known_on,
        qtr.period_end,
        qtr.eps
    FROM filing_dates AS fil
    INNER JOIN quarters AS qtr
        ON
            fil.security_key = qtr.security_key
            AND qtr.filed_date <= fil.known_on
            AND qtr.period_end >= fil.known_on - INTERVAL 2 YEAR
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY fil.security_key, fil.known_on, qtr.period_end
        ORDER BY qtr.filed_date DESC, qtr.is_derived
    ) = 1
),

last_four AS (
    SELECT *
    FROM known_quarters
    QUALIFY ROW_NUMBER() OVER (PARTITION BY security_key, known_on ORDER BY period_end DESC) <= 4
),

-- sum of the last 4 quarters, only if they are consecutive (span about 9 months end to end)
ttm AS (
    SELECT
        security_key,
        known_on,
        MAX(period_end) AS last_quarter_end,
        CASE
            WHEN COUNT(*) = 4 AND DATE_DIFF('day', MIN(period_end), MAX(period_end)) BETWEEN 250 AND 300
                THEN SUM(eps)
        END AS eps_ttm
    FROM last_four
    GROUP BY security_key, known_on
),

trading_days AS (
    SELECT DISTINCT
        security_key,
        about_date
    FROM datasets.ds_price_daily
    WHERE
        known_as_of <= $as_of
        AND about_date BETWEEN $start - TO_DAYS($lookback) AND LEAST($as_of, $end)
)

-- each day takes the TTM from the latest filing on or before it
SELECT
    sec.ticker,
    day.about_date,
    ttm.eps_ttm,
    ttm.last_quarter_end,
    ttm.known_on AS filed_date
FROM trading_days AS day
INNER JOIN securities AS sec ON day.security_key = sec.security_key
ASOF INNER JOIN ttm ON day.security_key = ttm.security_key AND day.about_date >= ttm.known_on
