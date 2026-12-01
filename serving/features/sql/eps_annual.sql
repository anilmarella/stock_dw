-- Annual EPS from every 10-K filed by $as_of (restatements included).
SELECT
    sec.ticker,
    eps.period_end,
    eps.eps,
    eps.form,
    eps.filed_date,
    eps.split_index_at_filed
FROM datasets.ds_eps_annual AS eps
INNER JOIN datasets.ds_security AS sec ON eps.security_key = sec.security_key
WHERE
    eps.filed_date <= LEAST($as_of, $end)
    AND eps.filed_date >= $start - TO_DAYS($lookback)
    AND ($tickers IS NULL OR sec.ticker IN (SELECT UNNEST($tickers)))
