-- Earnings known after each filing: one row per security per filing date (known_as_of).
-- eps_last_quarter: the latest quarter. eps_ttm: the last 4 quarters summed, only if consecutive.
-- eps_annual: the latest fiscal year. Each uses the latest value filed by known_as_of,
-- on the share basis of known_as_of (cuml_split_factor_as_of_filing moves it to any later basis).
-- Incremental: only filing dates with newly ingested EPS are (re)built.
{{ config(
    materialized='incremental',
    incremental_strategy='delete+insert',
    unique_key=['security_key', 'known_as_of']
) }}

WITH quarters AS (
    SELECT
        security_key,
        period_end,
        filed_date,
        is_derived,
        accession_no,
        eps * cuml_split_factor_as_of_filing AS eps_base,
        ingested_at
    FROM {{ ref('int_eps_quarterly') }}
),

annual AS (
    SELECT
        security_key,
        period_end,
        filed_date,
        accession_no,
        eps * cuml_split_factor_as_of_filing AS eps_base,
        ingested_at
    FROM {{ ref('int_eps_annual') }}
),

filings AS (
    SELECT
        security_key,
        filed_date AS known_as_of,
        MAX(ingested_at) AS ingested_at
    FROM (
        SELECT security_key, filed_date, ingested_at FROM quarters
        UNION ALL
        SELECT security_key, filed_date, ingested_at FROM annual
    )
    GROUP BY security_key, filed_date
    {% if is_incremental() %}
        HAVING MAX(ingested_at) > (SELECT MAX(ingested_at) FROM {{ this }})
    {% endif %}
),

-- the latest value of each quarter from the 2 years before each filing date
known_quarters AS (
    SELECT
        fil.security_key,
        fil.known_as_of,
        qtr.period_end,
        qtr.eps_base
    FROM filings AS fil
    INNER JOIN quarters AS qtr
        ON
            fil.security_key = qtr.security_key
            AND qtr.filed_date <= fil.known_as_of
            AND qtr.period_end >= fil.known_as_of - INTERVAL 2 YEAR
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY fil.security_key, fil.known_as_of, qtr.period_end
        ORDER BY qtr.filed_date DESC, qtr.is_derived, qtr.accession_no DESC
    ) = 1
),

last_four AS (
    SELECT *
    FROM known_quarters
    QUALIFY ROW_NUMBER() OVER (PARTITION BY security_key, known_as_of ORDER BY period_end DESC) <= 4
),

quarter_summary AS (
    SELECT
        security_key,
        known_as_of,
        MAX(period_end) AS last_quarter_end,
        ARG_MAX(eps_base, period_end) AS eps_last_quarter_base,
        -- 4 consecutive quarters end about 9 months apart, first to last
        CASE
            WHEN COUNT(*) = 4 AND DATE_DIFF('day', MIN(period_end), MAX(period_end)) BETWEEN 250 AND 300
                THEN SUM(eps_base)
        END AS eps_ttm_base
    FROM last_four
    GROUP BY security_key, known_as_of
),

-- the latest fiscal year filed by each filing date, at its latest value
annual_summary AS (
    SELECT
        fil.security_key,
        fil.known_as_of,
        ann.period_end AS last_fiscal_year_end,
        ann.eps_base AS eps_annual_base
    FROM filings AS fil
    INNER JOIN annual AS ann
        ON fil.security_key = ann.security_key AND ann.filed_date <= fil.known_as_of
    QUALIFY ROW_NUMBER() OVER (
        PARTITION BY fil.security_key, fil.known_as_of
        ORDER BY ann.period_end DESC, ann.filed_date DESC, ann.accession_no DESC
    ) = 1
),

with_basis AS (
    SELECT
        fil.*,
        COALESCE(spl.cuml_split_factor, 1) AS cuml_split_factor_as_of_filing
    FROM filings AS fil
    ASOF LEFT JOIN {{ ref('int_splits') }} AS spl
        ON fil.security_key = spl.security_key AND fil.known_as_of >= spl.about_date
)

SELECT
    fil.security_key,
    fil.known_as_of,
    qtr.last_quarter_end,
    ROUND(qtr.eps_last_quarter_base / fil.cuml_split_factor_as_of_filing, 6) AS eps_last_quarter,
    ROUND(qtr.eps_ttm_base / fil.cuml_split_factor_as_of_filing, 6) AS eps_ttm,
    ann.last_fiscal_year_end,
    ROUND(ann.eps_annual_base / fil.cuml_split_factor_as_of_filing, 6) AS eps_annual,
    fil.cuml_split_factor_as_of_filing,
    fil.ingested_at
FROM with_basis AS fil
LEFT JOIN quarter_summary AS qtr
    ON fil.security_key = qtr.security_key AND fil.known_as_of = qtr.known_as_of
LEFT JOIN annual_summary AS ann
    ON fil.security_key = ann.security_key AND fil.known_as_of = ann.known_as_of
