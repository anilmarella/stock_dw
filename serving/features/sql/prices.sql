-- Daily prices as known on $as_of (one version per day), plus SPY for beta.
SELECT
    sec.ticker,
    prc.about_date,
    prc.open,
    prc.high,
    prc.low,
    prc.close,
    prc.volume,
    prc.dividend_cash,
    prc.split_factor,
    prc.split_index,
    -- daily return with dividends; split_factor stops a split looking like a crash
    (prc.close + prc.dividend_cash) * prc.split_factor
    / LAG(prc.close) OVER (PARTITION BY sec.ticker ORDER BY prc.about_date) - 1 AS total_return
FROM datasets.ds_price_daily AS prc
INNER JOIN datasets.ds_security AS sec ON prc.security_key = sec.security_key
WHERE
    prc.known_as_of <= $as_of
    AND (prc.known_until IS NULL OR prc.known_until > $as_of)
    AND prc.about_date BETWEEN $start - TO_DAYS($lookback) AND LEAST($as_of, $end)
    AND ($tickers IS NULL OR sec.ticker IN (SELECT UNNEST($tickers)) OR sec.ticker = 'SPY')
