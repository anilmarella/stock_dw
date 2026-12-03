-- A value can't be known before the period it describes.
SELECT 'ds_price_daily' AS dataset, security_key, about_date AS period_end, known_as_of
FROM {{ ref('ds_price_daily') }}
WHERE known_as_of < about_date

UNION ALL

SELECT 'ds_earnings (quarter)', security_key, last_quarter_end, known_as_of
FROM {{ ref('ds_earnings') }}
WHERE known_as_of <= last_quarter_end

UNION ALL

SELECT 'ds_earnings (fiscal year)', security_key, last_fiscal_year_end, known_as_of
FROM {{ ref('ds_earnings') }}
WHERE known_as_of <= last_fiscal_year_end
