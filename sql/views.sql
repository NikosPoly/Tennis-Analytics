-- Tennis-Analytics PostgreSQL Analytics Views
--
-- Reusable, idempotent, multi-tour analytical views built on top of `players`,
-- `tournaments`, and `matches`.
--
-- Views defined:
--   1. v_match_details        - Denormalized match view with canonical `round_order`
--   2. v_player_career_stats  - Player W-L, titles, and serve/return averages ('All' + per surface)
--   3. v_head_to_head         - Canonical unordered rivalry summaries ('All' + per surface)
--
-- Conventions:
--   * Every view includes `tour` so future tours (e.g. 'wta') work without rewrites.
--   * Official match W-L counts exclude walkovers (`completion_status = 'walkover'`),
--     matching ATP convention, while walkovers remain visible in `v_match_details`
--     and via dedicated walkover count columns.
--   * Serve/return percentages are weighted ratios of sums (DOUBLE PRECISION in [0, 1]),
--     excluding walkovers and matches flagged with `has_stat_anomaly = TRUE`.
--   * Safe to re-run (CREATE OR REPLACE VIEW).


-- =============================================================================
-- 1. v_match_details
-- =============================================================================
-- Joins matches with tournaments and winner/loser player metadata, adding:
--   * `round_order` (SMALLINT) for deterministic chronological ordering:
--       ER (10) < R128 (20) < R64 (30) < R32 (40) < R16 (50)
--       < RR (55) < QF (60) < SF (70) < BR (80) < F (90)
--     Note: In 2007 ATP round-robin experiment events, ER (Early Round) precedes RR.
--     In ATP Finals, NextGen Finals, ATP Cup, and United Cup, RR precedes QF/SF/F.
--     Tie-break order within a tournament: (tourney_date, tourney_id, round_order, match_num).
--   * `is_upset` (BOOLEAN): TRUE when winner_rank > loser_rank, NULL if either is unranked.

DROP VIEW IF EXISTS v_match_details;

CREATE OR REPLACE VIEW v_match_details AS
SELECT
    m.match_uid,
    m.tour,
    m.tourney_id,
    m.match_num,

    -- Tournament context
    t.season,
    t.tourney_name,
    t.surface,
    t.tourney_level,
    t.indoor,
    t.draw_size,
    t.tourney_date,

    -- Match context & chronological ordering
    m.round,
    CASE m.round
        WHEN 'ER'   THEN 10
        WHEN 'R128' THEN 20
        WHEN 'R64'  THEN 30
        WHEN 'R32'  THEN 40
        WHEN 'R16'  THEN 50
        WHEN 'RR'   THEN 55
        WHEN 'QF'   THEN 60
        WHEN 'SF'   THEN 70
        WHEN 'BR'   THEN 80
        WHEN 'F'    THEN 90
        ELSE NULL
    END::SMALLINT AS round_order,
    m.best_of,
    m.score,
    m.completion_status,
    m.minutes,
    m.has_stat_anomaly,
    CASE
        WHEN m.winner_rank IS NOT NULL AND m.loser_rank IS NOT NULL
        THEN m.winner_rank > m.loser_rank
        ELSE NULL
    END AS is_upset,

    -- Winner metadata & match-time snapshot
    m.winner_id,
    NULLIF(BTRIM(CONCAT_WS(' ', pw.name_first, pw.name_last)), '') AS winner_name,
    pw.hand AS winner_hand,
    pw.ioc AS winner_ioc,
    pw.height_cm AS winner_height_cm,
    m.winner_seed,
    m.winner_entry,
    m.winner_age,
    m.winner_rank,
    m.winner_rank_points,

    -- Loser metadata & match-time snapshot
    m.loser_id,
    NULLIF(BTRIM(CONCAT_WS(' ', pl.name_first, pl.name_last)), '') AS loser_name,
    pl.hand AS loser_hand,
    pl.ioc AS loser_ioc,
    pl.height_cm AS loser_height_cm,
    m.loser_seed,
    m.loser_entry,
    m.loser_age,
    m.loser_rank,
    m.loser_rank_points,

    -- Serve & break-point statistics
    m.w_ace,
    m.w_df,
    m.w_svpt,
    m.w_1st_in,
    m.w_1st_won,
    m.w_2nd_won,
    m.w_sv_gms,
    m.w_bp_saved,
    m.w_bp_faced,
    m.l_ace,
    m.l_df,
    m.l_svpt,
    m.l_1st_in,
    m.l_1st_won,
    m.l_2nd_won,
    m.l_sv_gms,
    m.l_bp_saved,
    m.l_bp_faced
FROM matches AS m
JOIN tournaments AS t
    ON t.tour = m.tour
   AND t.tourney_id = m.tourney_id
JOIN players AS pw
    ON pw.tour = m.tour
   AND pw.player_id = m.winner_id
JOIN players AS pl
    ON pl.tour = m.tour
   AND pl.player_id = m.loser_id;

COMMENT ON VIEW v_match_details IS
    'Denormalized match view joining matches, tournaments, and winner/loser players with canonical round_order.';


-- =============================================================================
-- 2. v_player_career_stats
-- =============================================================================
-- Career and per-surface aggregates per player:
--   * `surface = 'All'` provides overall career totals across all surfaces
--     (including matches whose tournament surface is NULL, bucketed as 'Unknown').
--   * Official `matches_played`, `wins`, `losses`, `win_pct` exclude walkovers.
--   * `titles` and `finals_reached` count individual singles finals (excluding
--     Davis Cup, multi-rubber team finals such as World Team Cup and ATP Cup,
--     United Cup, Laver Cup, and NextGen Finals; walkover/retired/default finals
--     still award titles, abandoned finals do not).
--   * Serve & return percentages are weighted ratio-of-sums across matches with
--     complete, non-anomalous serve stats on the relevant side.

DROP VIEW IF EXISTS v_player_career_stats;

CREATE OR REPLACE VIEW v_player_career_stats AS
WITH tourney_final_counts AS (
    SELECT
        tour,
        tourney_id,
        COUNT(*) AS final_match_count
    FROM matches
    WHERE round = 'F'
    GROUP BY tour, tourney_id
),
match_context AS (
    SELECT
        m.*,
        t.tourney_name,
        t.tourney_level,
        t.tourney_date,
        COALESCE(t.surface, 'Unknown') AS surface_key,
        (
            m.round = 'F'
            AND m.completion_status <> 'abandoned'
            AND t.tourney_level IS DISTINCT FROM 'D'
            AND COALESCE(fc.final_match_count, 0) = 1
            AND LOWER(t.tourney_name) NOT IN (
                'united cup',
                'atp cup',
                'laver cup',
                'nextgen finals',
                'next gen finals',
                'next gen atp finals'
            )
        ) AS is_individual_final
    FROM matches AS m
    JOIN tournaments AS t
        ON t.tour = m.tour
       AND t.tourney_id = m.tourney_id
    LEFT JOIN tourney_final_counts AS fc
        ON fc.tour = m.tour
       AND fc.tourney_id = m.tourney_id
),
player_matches AS (
    -- Winner perspective
    SELECT
        mc.tour,
        mc.winner_id AS player_id,
        mc.surface_key,
        mc.tourney_date,
        mc.completion_status,
        TRUE AS is_win,
        mc.is_individual_final,
        mc.has_stat_anomaly,
        mc.w_ace AS ace,
        mc.w_df AS df,
        mc.w_svpt AS svpt,
        mc.w_1st_in AS first_in,
        mc.w_1st_won AS first_won,
        mc.w_2nd_won AS second_won,
        mc.w_bp_saved AS bp_saved,
        mc.w_bp_faced AS bp_faced,
        mc.l_svpt AS opp_svpt,
        mc.l_1st_in AS opp_first_in,
        mc.l_1st_won AS opp_first_won,
        mc.l_2nd_won AS opp_second_won,
        mc.l_bp_saved AS opp_bp_saved,
        mc.l_bp_faced AS opp_bp_faced
    FROM match_context AS mc

    UNION ALL

    -- Loser perspective
    SELECT
        mc.tour,
        mc.loser_id AS player_id,
        mc.surface_key,
        mc.tourney_date,
        mc.completion_status,
        FALSE AS is_win,
        mc.is_individual_final,
        mc.has_stat_anomaly,
        mc.l_ace AS ace,
        mc.l_df AS df,
        mc.l_svpt AS svpt,
        mc.l_1st_in AS first_in,
        mc.l_1st_won AS first_won,
        mc.l_2nd_won AS second_won,
        mc.l_bp_saved AS bp_saved,
        mc.l_bp_faced AS bp_faced,
        mc.w_svpt AS opp_svpt,
        mc.w_1st_in AS opp_first_in,
        mc.w_1st_won AS opp_first_won,
        mc.w_2nd_won AS opp_second_won,
        mc.w_bp_saved AS opp_bp_saved,
        mc.w_bp_faced AS opp_bp_faced
    FROM match_context AS mc
),
flagged_matches AS (
    SELECT
        pm.*,
        (
            NOT pm.has_stat_anomaly
            AND pm.completion_status <> 'walkover'
            AND pm.svpt IS NOT NULL AND pm.svpt > 0
            AND pm.first_in IS NOT NULL
            AND pm.first_won IS NOT NULL
            AND pm.second_won IS NOT NULL
            AND pm.ace IS NOT NULL
            AND pm.df IS NOT NULL
            AND pm.bp_saved IS NOT NULL
            AND pm.bp_faced IS NOT NULL
        ) AS has_serve_stats,
        (
            NOT pm.has_stat_anomaly
            AND pm.completion_status <> 'walkover'
            AND pm.opp_svpt IS NOT NULL AND pm.opp_svpt > 0
            AND pm.opp_first_in IS NOT NULL
            AND pm.opp_first_won IS NOT NULL
            AND pm.opp_second_won IS NOT NULL
            AND pm.opp_bp_saved IS NOT NULL
            AND pm.opp_bp_faced IS NOT NULL
        ) AS has_return_stats
    FROM player_matches AS pm
),
aggregated AS (
    SELECT
        fm.tour,
        fm.player_id,
        CASE
            WHEN GROUPING(fm.surface_key) = 1 THEN 'All'
            ELSE fm.surface_key
        END AS surface,

        COUNT(*) FILTER (WHERE fm.completion_status <> 'walkover')::INTEGER AS matches_played,
        COUNT(*) FILTER (WHERE fm.completion_status <> 'walkover' AND fm.is_win)::INTEGER AS wins,
        COUNT(*) FILTER (WHERE fm.completion_status <> 'walkover' AND NOT fm.is_win)::INTEGER AS losses,
        (
            COUNT(*) FILTER (WHERE fm.completion_status <> 'walkover' AND fm.is_win)::DOUBLE PRECISION
            / NULLIF(COUNT(*) FILTER (WHERE fm.completion_status <> 'walkover'), 0)
        ) AS win_pct,

        COUNT(*) FILTER (WHERE fm.completion_status = 'walkover' AND fm.is_win)::INTEGER AS walkovers_won,
        COUNT(*) FILTER (WHERE fm.completion_status = 'walkover' AND NOT fm.is_win)::INTEGER AS walkovers_lost,

        COUNT(*) FILTER (WHERE fm.is_individual_final AND fm.is_win)::INTEGER AS titles,
        COUNT(*) FILTER (WHERE fm.is_individual_final)::INTEGER AS finals_reached,

        COUNT(*) FILTER (WHERE fm.has_serve_stats)::INTEGER AS matches_with_stats,

        -- Serve rates (weighted by points / break points faced)
        (
            SUM(fm.ace) FILTER (WHERE fm.has_serve_stats)::DOUBLE PRECISION
            / NULLIF(SUM(fm.svpt) FILTER (WHERE fm.has_serve_stats), 0)
        ) AS ace_rate,
        (
            SUM(fm.df) FILTER (WHERE fm.has_serve_stats)::DOUBLE PRECISION
            / NULLIF(SUM(fm.svpt) FILTER (WHERE fm.has_serve_stats), 0)
        ) AS df_rate,
        (
            SUM(fm.first_in) FILTER (WHERE fm.has_serve_stats)::DOUBLE PRECISION
            / NULLIF(SUM(fm.svpt) FILTER (WHERE fm.has_serve_stats), 0)
        ) AS first_serve_in_pct,
        (
            SUM(fm.first_won) FILTER (WHERE fm.has_serve_stats)::DOUBLE PRECISION
            / NULLIF(SUM(fm.first_in) FILTER (WHERE fm.has_serve_stats), 0)
        ) AS first_serve_won_pct,
        (
            SUM(fm.second_won) FILTER (WHERE fm.has_serve_stats)::DOUBLE PRECISION
            / NULLIF(SUM(fm.svpt - fm.first_in) FILTER (WHERE fm.has_serve_stats), 0)
        ) AS second_serve_won_pct,
        (
            SUM(fm.first_won + fm.second_won) FILTER (WHERE fm.has_serve_stats)::DOUBLE PRECISION
            / NULLIF(SUM(fm.svpt) FILTER (WHERE fm.has_serve_stats), 0)
        ) AS service_pts_won_pct,
        (
            SUM(fm.bp_saved) FILTER (WHERE fm.has_serve_stats)::DOUBLE PRECISION
            / NULLIF(SUM(fm.bp_faced) FILTER (WHERE fm.has_serve_stats), 0)
        ) AS bp_saved_pct,

        -- Return rates (derived from opponent serve stats)
        (
            SUM(fm.opp_svpt - fm.opp_first_won - fm.opp_second_won) FILTER (WHERE fm.has_return_stats)::DOUBLE PRECISION
            / NULLIF(SUM(fm.opp_svpt) FILTER (WHERE fm.has_return_stats), 0)
        ) AS return_pts_won_pct,
        (
            SUM(fm.opp_first_in - fm.opp_first_won) FILTER (WHERE fm.has_return_stats)::DOUBLE PRECISION
            / NULLIF(SUM(fm.opp_first_in) FILTER (WHERE fm.has_return_stats), 0)
        ) AS return_1st_won_pct,
        (
            SUM((fm.opp_svpt - fm.opp_first_in) - fm.opp_second_won) FILTER (WHERE fm.has_return_stats)::DOUBLE PRECISION
            / NULLIF(SUM(fm.opp_svpt - fm.opp_first_in) FILTER (WHERE fm.has_return_stats), 0)
        ) AS return_2nd_won_pct,
        (
            SUM(fm.opp_bp_faced - fm.opp_bp_saved) FILTER (WHERE fm.has_return_stats)::DOUBLE PRECISION
            / NULLIF(SUM(fm.opp_bp_faced) FILTER (WHERE fm.has_return_stats), 0)
        ) AS bp_converted_pct,

        MIN(fm.tourney_date) AS first_match_date,
        MAX(fm.tourney_date) AS last_match_date
    FROM flagged_matches AS fm
    GROUP BY GROUPING SETS (
        (fm.tour, fm.player_id),
        (fm.tour, fm.player_id, fm.surface_key)
    )
)
SELECT
    a.tour,
    a.player_id,
    p.atp_id,
    NULLIF(BTRIM(CONCAT_WS(' ', p.name_first, p.name_last)), '') AS player_name,
    p.hand,
    p.ioc,
    p.country_history,
    p.height_cm,
    p.birth_year,
    a.surface,
    a.matches_played,
    a.wins,
    a.losses,
    a.win_pct,
    a.walkovers_won,
    a.walkovers_lost,
    a.titles,
    a.finals_reached,
    a.matches_with_stats,
    a.ace_rate,
    a.df_rate,
    a.first_serve_in_pct,
    a.first_serve_won_pct,
    a.second_serve_won_pct,
    a.service_pts_won_pct,
    a.bp_saved_pct,
    a.return_pts_won_pct,
    a.return_1st_won_pct,
    a.return_2nd_won_pct,
    a.bp_converted_pct,
    a.first_match_date,
    a.last_match_date
FROM aggregated AS a
JOIN players AS p
    ON p.tour = a.tour
   AND p.player_id = a.player_id;

COMMENT ON VIEW v_player_career_stats IS
    'Player career and per-surface win/loss, individual titles, and weighted serve/return statistics (walkovers excluded from official W-L).';


-- =============================================================================
-- 3. v_head_to_head
-- =============================================================================
-- Pairwise rivalry summaries using canonical player ordering (`player_a_id < player_b_id`)
-- so each pair appears once per `(tour, surface)` with `surface = 'All'` plus per-surface splits.
-- Walkovers are excluded from official H2H match counts and win totals (surfaced separately).

DROP VIEW IF EXISTS v_head_to_head;

CREATE OR REPLACE VIEW v_head_to_head AS
WITH tourney_final_counts AS (
    SELECT
        tour,
        tourney_id,
        COUNT(*) AS final_match_count
    FROM matches
    WHERE round = 'F'
    GROUP BY tour, tourney_id
),
paired_matches AS (
    SELECT
        m.tour,
        LEAST(m.winner_id, m.loser_id) AS player_a_id,
        GREATEST(m.winner_id, m.loser_id) AS player_b_id,
        COALESCE(t.surface, 'Unknown') AS surface_key,
        t.tourney_date,
        m.completion_status,
        (m.winner_id = LEAST(m.winner_id, m.loser_id)) AS player_a_won,
        (
            m.round = 'F'
            AND m.completion_status <> 'abandoned'
            AND t.tourney_level IS DISTINCT FROM 'D'
            AND COALESCE(fc.final_match_count, 0) = 1
            AND LOWER(t.tourney_name) NOT IN (
                'united cup',
                'atp cup',
                'laver cup',
                'nextgen finals',
                'next gen finals',
                'next gen atp finals'
            )
        ) AS is_individual_final
    FROM matches AS m
    JOIN tournaments AS t
        ON t.tour = m.tour
       AND t.tourney_id = m.tourney_id
    LEFT JOIN tourney_final_counts AS fc
        ON fc.tour = m.tour
       AND fc.tourney_id = m.tourney_id
),
aggregated AS (
    SELECT
        pm.tour,
        pm.player_a_id,
        pm.player_b_id,
        CASE
            WHEN GROUPING(pm.surface_key) = 1 THEN 'All'
            ELSE pm.surface_key
        END AS surface,

        COUNT(*) FILTER (WHERE pm.completion_status <> 'walkover')::INTEGER AS matches_played,
        COUNT(*) FILTER (WHERE pm.completion_status <> 'walkover' AND pm.player_a_won)::INTEGER AS player_a_wins,
        COUNT(*) FILTER (WHERE pm.completion_status <> 'walkover' AND NOT pm.player_a_won)::INTEGER AS player_b_wins,
        (
            COUNT(*) FILTER (WHERE pm.completion_status <> 'walkover' AND pm.player_a_won)::DOUBLE PRECISION
            / NULLIF(COUNT(*) FILTER (WHERE pm.completion_status <> 'walkover'), 0)
        ) AS player_a_win_pct,
        COUNT(*) FILTER (WHERE pm.completion_status = 'walkover')::INTEGER AS walkovers,

        COUNT(*) FILTER (WHERE pm.is_individual_final AND pm.completion_status <> 'walkover')::INTEGER AS finals_played,
        COUNT(*) FILTER (WHERE pm.is_individual_final AND pm.completion_status <> 'walkover' AND pm.player_a_won)::INTEGER AS player_a_finals_wins,
        COUNT(*) FILTER (WHERE pm.is_individual_final AND pm.completion_status <> 'walkover' AND NOT pm.player_a_won)::INTEGER AS player_b_finals_wins,

        MIN(pm.tourney_date) AS first_match_date,
        MAX(pm.tourney_date) AS last_match_date
    FROM paired_matches AS pm
    GROUP BY GROUPING SETS (
        (pm.tour, pm.player_a_id, pm.player_b_id),
        (pm.tour, pm.player_a_id, pm.player_b_id, pm.surface_key)
    )
)
SELECT
    a.tour,
    a.player_a_id,
    NULLIF(BTRIM(CONCAT_WS(' ', pa.name_first, pa.name_last)), '') AS player_a_name,
    a.player_b_id,
    NULLIF(BTRIM(CONCAT_WS(' ', pb.name_first, pb.name_last)), '') AS player_b_name,
    a.surface,
    a.matches_played,
    a.player_a_wins,
    a.player_b_wins,
    a.player_a_win_pct,
    a.walkovers,
    a.finals_played,
    a.player_a_finals_wins,
    a.player_b_finals_wins,
    a.first_match_date,
    a.last_match_date
FROM aggregated AS a
JOIN players AS pa
    ON pa.tour = a.tour
   AND pa.player_id = a.player_a_id
JOIN players AS pb
    ON pb.tour = a.tour
   AND pb.player_id = a.player_b_id;

COMMENT ON VIEW v_head_to_head IS
    'Canonical unordered head-to-head rivalry summaries (player_a_id < player_b_id), overall and by surface.';
