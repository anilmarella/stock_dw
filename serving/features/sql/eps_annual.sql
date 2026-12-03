-- Annual EPS from every 10-K filed by $as_of (restatements included).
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
)

SELECT
    sec.ticker,
    eps.period_end,
    eps.eps * eps.cuml_split_factor_as_of_filing / bas.cuml_split_factor_as_of AS eps,
    eps.form,
    eps.filed_date
FROM datasets.ds_eps_annual AS eps
INNER JOIN datasets.ds_security AS sec ON eps.security_key = sec.security_key
INNER JOIN as_of_basis AS bas ON eps.security_key = bas.security_key
WHERE
    eps.filed_date <= LEAST($as_of, $end)
    AND eps.filed_date >= $start - TO_DAYS($lookback)
    AND ($tickers IS NULL OR sec.ticker IN (SELECT UNNEST($tickers)))
