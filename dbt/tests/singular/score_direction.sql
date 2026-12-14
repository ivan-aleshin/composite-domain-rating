WITH tranco_direction AS (
    SELECT
        'tranco' AS source_name,
        MIN_BY(p_tranco, tranco_rank) AS best_score,
        MAX_BY(p_tranco, tranco_rank) AS worst_score
    FROM {{ ref('mart_domain_consensus_score') }}
    WHERE p_tranco IS NOT NULL
),

majestic_direction AS (
    SELECT
        'majestic' AS source_name,
        MAX_BY(p_majestic, majestic_ref_subnets) AS best_score,
        MIN_BY(p_majestic, majestic_ref_subnets) AS worst_score
    FROM {{ ref('mart_domain_consensus_score') }}
    WHERE p_majestic IS NOT NULL
),

radar_direction AS (
    SELECT
        'radar' AS source_name,
        MIN_BY(p_radar, radar_rank_bucket) AS best_score,
        MAX_BY(p_radar, radar_rank_bucket) AS worst_score
    FROM {{ ref('mart_domain_consensus_score') }}
    WHERE p_radar IS NOT NULL
),

crux_direction AS (
    SELECT
        'crux' AS source_name,
        MIN_BY(p_crux, crux_rank_bucket) AS best_score,
        MAX_BY(p_crux, crux_rank_bucket) AS worst_score
    FROM {{ ref('mart_domain_consensus_score') }}
    WHERE p_crux IS NOT NULL
),

opr_direction AS (
    SELECT
        'opr' AS source_name,
        MAX_BY(p_opr, openpagerank_decimal) AS best_score,
        MIN_BY(p_opr, openpagerank_decimal) AS worst_score
    FROM {{ ref('mart_domain_consensus_score') }}
    WHERE p_opr IS NOT NULL
),

checks AS (
    SELECT * FROM tranco_direction
    UNION ALL
    SELECT * FROM majestic_direction
    UNION ALL
    SELECT * FROM radar_direction
    UNION ALL
    SELECT * FROM crux_direction
    UNION ALL
    SELECT * FROM opr_direction
)

SELECT *
FROM checks
WHERE
    best_score IS NOT NULL
    AND worst_score IS NOT NULL
    AND best_score <= worst_score
