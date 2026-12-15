"""PostgreSQL integration tests for `sql/views.sql` analytics views."""

from __future__ import annotations

import psycopg
from psycopg import sql

from tennis_analytics.db import ROUND_ORDER, apply_views

RATE_COLUMNS: tuple[str, ...] = (
    "win_pct",
    "ace_rate",
    "df_rate",
    "first_serve_in_pct",
    "first_serve_won_pct",
    "second_serve_won_pct",
    "service_pts_won_pct",
    "bp_saved_pct",
    "return_pts_won_pct",
    "return_1st_won_pct",
    "return_2nd_won_pct",
    "bp_converted_pct",
)


def test_apply_views_is_idempotent(pg_views_conn: psycopg.Connection) -> None:
    apply_views(pg_views_conn)
    apply_views(pg_views_conn)

    with pg_views_conn.cursor() as cur:
        cur.execute(
            """
            SELECT table_name
            FROM information_schema.views
            WHERE table_schema = 'public'
              AND table_name IN ('v_match_details', 'v_player_career_stats', 'v_head_to_head')
            ORDER BY table_name
            """
        )
        views = [row[0] for row in cur.fetchall()]

    assert views == ["v_head_to_head", "v_match_details", "v_player_career_stats"]


def test_v_match_details_row_count_round_order_and_upset_flag(
    pg_views_conn: psycopg.Connection,
) -> None:
    with pg_views_conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM matches")
        matches_count = int(cur.fetchone()[0])

        cur.execute("SELECT COUNT(*) FROM v_match_details")
        view_count = int(cur.fetchone()[0])
        assert view_count == matches_count

        # Every match with a non-null round in v1 must map to a valid round_order.
        cur.execute(
            """
            SELECT COUNT(*)
            FROM v_match_details
            WHERE round IS NOT NULL AND round_order IS NULL
            """
        )
        assert int(cur.fetchone()[0]) == 0

        # Distinct (round, round_order) mappings match the canonical progression.
        cur.execute(
            """
            SELECT DISTINCT round, round_order
            FROM v_match_details
            WHERE round IS NOT NULL
            """
        )
        observed_map = {str(r): int(order) for r, order in cur.fetchall()}
        for round_code, round_order in observed_map.items():
            assert ROUND_ORDER[round_code] == round_order

        # Verify is_upset matches match-time rank comparison and NULL semantics.
        cur.execute(
            """
            SELECT COUNT(*)
            FROM v_match_details
            WHERE (
                winner_rank IS NOT NULL
                AND loser_rank IS NOT NULL
                AND is_upset IS DISTINCT FROM (winner_rank > loser_rank)
            ) OR (
                (winner_rank IS NULL OR loser_rank IS NULL)
                AND is_upset IS NOT NULL
            )
            """
        )
        assert int(cur.fetchone()[0]) == 0


def test_v_player_career_stats_integrity_and_rate_bounds(
    pg_views_conn: psycopg.Connection,
) -> None:
    with pg_views_conn.cursor() as cur:
        # No NULL surfaces and no duplicate (tour, player_id, surface) keys.
        cur.execute("SELECT COUNT(*) FROM v_player_career_stats WHERE surface IS NULL")
        assert int(cur.fetchone()[0]) == 0

        cur.execute(
            """
            SELECT COUNT(*)
            FROM (
                SELECT tour, player_id, surface
                FROM v_player_career_stats
                GROUP BY tour, player_id, surface
                HAVING COUNT(*) > 1
            ) AS dups
            """
        )
        assert int(cur.fetchone()[0]) == 0

        # matches_played == wins + losses and titles <= finals_reached on every row.
        cur.execute(
            """
            SELECT COUNT(*)
            FROM v_player_career_stats
            WHERE matches_played <> wins + losses
               OR titles > finals_reached
               OR (matches_played = 0 AND win_pct IS NOT NULL)
               OR (matches_played > 0 AND win_pct IS NULL)
            """
        )
        assert int(cur.fetchone()[0]) == 0

        # Total official player-match appearances across surface = 'All' equals
        # 2 * non-walkover matches in `matches`.
        cur.execute(
            """
            SELECT
                (SELECT SUM(matches_played) FROM v_player_career_stats WHERE surface = 'All'),
                (SELECT SUM(walkovers_won) FROM v_player_career_stats WHERE surface = 'All'),
                (SELECT SUM(walkovers_lost) FROM v_player_career_stats WHERE surface = 'All'),
                (SELECT COUNT(*) FROM matches WHERE completion_status <> 'walkover'),
                (SELECT COUNT(*) FROM matches WHERE completion_status = 'walkover')
            """
        )
        total_played, total_wo_won, total_wo_lost, non_wo_matches, wo_matches = cur.fetchone()
        assert int(total_played) == 2 * int(non_wo_matches)
        assert int(total_wo_won) == int(wo_matches)
        assert int(total_wo_lost) == int(wo_matches)

        # Surface buckets must sum back to the 'All' row for every player.
        cur.execute(
            """
            WITH surface_sums AS (
                SELECT
                    tour,
                    player_id,
                    SUM(matches_played) AS matches_played,
                    SUM(wins) AS wins,
                    SUM(losses) AS losses,
                    SUM(walkovers_won) AS walkovers_won,
                    SUM(walkovers_lost) AS walkovers_lost,
                    SUM(titles) AS titles,
                    SUM(finals_reached) AS finals_reached
                FROM v_player_career_stats
                WHERE surface <> 'All'
                GROUP BY tour, player_id
            )
            SELECT COUNT(*)
            FROM v_player_career_stats AS a
            JOIN surface_sums AS s
                ON s.tour = a.tour AND s.player_id = a.player_id
            WHERE a.surface = 'All'
              AND (
                  a.matches_played <> s.matches_played
                  OR a.wins <> s.wins
                  OR a.losses <> s.losses
                  OR a.walkovers_won <> s.walkovers_won
                  OR a.walkovers_lost <> s.walkovers_lost
                  OR a.titles <> s.titles
                  OR a.finals_reached <> s.finals_reached
              )
            """
        )
        assert int(cur.fetchone()[0]) == 0

        # Every rate column must lie within [0.0, 1.0] whenever non-null.
        for col in RATE_COLUMNS:
            cur.execute(
                sql.SQL(
                    """
                    SELECT COUNT(*)
                    FROM v_player_career_stats
                    WHERE {col} IS NOT NULL AND ({col} < 0.0 OR {col} > 1.0)
                    """
                ).format(col=sql.Identifier(col))
            )
            assert int(cur.fetchone()[0]) == 0, f"{col} has out-of-range values"


def test_v_head_to_head_canonical_pairs_and_totals(
    pg_views_conn: psycopg.Connection,
) -> None:
    with pg_views_conn.cursor() as cur:
        # Canonical ordering (player_a_id < player_b_id) and uniqueness.
        cur.execute(
            """
            SELECT COUNT(*)
            FROM v_head_to_head
            WHERE player_a_id >= player_b_id
               OR surface IS NULL
               OR matches_played <> player_a_wins + player_b_wins
               OR finals_played <> player_a_finals_wins + player_b_finals_wins
               OR (matches_played = 0 AND player_a_win_pct IS NOT NULL)
               OR (matches_played > 0 AND (player_a_win_pct < 0.0 OR player_a_win_pct > 1.0))
            """
        )
        assert int(cur.fetchone()[0]) == 0

        cur.execute(
            """
            SELECT COUNT(*)
            FROM (
                SELECT tour, player_a_id, player_b_id, surface
                FROM v_head_to_head
                GROUP BY tour, player_a_id, player_b_id, surface
                HAVING COUNT(*) > 1
            ) AS dups
            """
        )
        assert int(cur.fetchone()[0]) == 0

        # Sum of 'All' matches_played and walkovers across pairs matches `matches`.
        cur.execute(
            """
            SELECT
                (SELECT SUM(matches_played) FROM v_head_to_head WHERE surface = 'All'),
                (SELECT SUM(walkovers) FROM v_head_to_head WHERE surface = 'All'),
                (SELECT COUNT(*) FROM matches WHERE completion_status <> 'walkover'),
                (SELECT COUNT(*) FROM matches WHERE completion_status = 'walkover')
            """
        )
        h2h_played, h2h_wo, non_wo_matches, wo_matches = cur.fetchone()
        assert int(h2h_played) == int(non_wo_matches)
        assert int(h2h_wo) == int(wo_matches)

        # Per-surface splits sum back to 'All' for every rivalry pair.
        cur.execute(
            """
            WITH surface_sums AS (
                SELECT
                    tour,
                    player_a_id,
                    player_b_id,
                    SUM(matches_played) AS matches_played,
                    SUM(player_a_wins) AS player_a_wins,
                    SUM(player_b_wins) AS player_b_wins,
                    SUM(walkovers) AS walkovers,
                    SUM(finals_played) AS finals_played
                FROM v_head_to_head
                WHERE surface <> 'All'
                GROUP BY tour, player_a_id, player_b_id
            )
            SELECT COUNT(*)
            FROM v_head_to_head AS a
            JOIN surface_sums AS s
                ON s.tour = a.tour
               AND s.player_a_id = a.player_a_id
               AND s.player_b_id = a.player_b_id
            WHERE a.surface = 'All'
              AND (
                  a.matches_played <> s.matches_played
                  OR a.player_a_wins <> s.player_a_wins
                  OR a.player_b_wins <> s.player_b_wins
                  OR a.walkovers <> s.walkovers
                  OR a.finals_played <> s.finals_played
              )
            """
        )
        assert int(cur.fetchone()[0]) == 0


def test_known_retired_atp_career_and_rivalry_benchmarks(
    pg_views_conn: psycopg.Connection,
    require_full_atp_2000_2025: None,
) -> None:
    """Spot-check fixed historical ATP records for retired legends (2000-2025+)."""
    with pg_views_conn.cursor() as cur:
        cur.execute(
            """
            SELECT player_name, wins, losses, titles
            FROM v_player_career_stats
            WHERE tour = 'atp'
              AND surface = 'All'
              AND player_name IN ('Roger Federer', 'Rafael Nadal', 'Andy Murray')
            """
        )
        stats = {name: (int(w), int(l), int(t)) for name, w, l, t in cur.fetchall()}

        assert stats["Roger Federer"][2] == 103
        assert stats["Rafael Nadal"] == (1080, 228, 92)
        assert stats["Andy Murray"] == (739, 262, 46)

        cur.execute(
            """
            SELECT player_a_name, player_b_name, matches_played,
                   player_a_wins, player_b_wins, walkovers, finals_played
            FROM v_head_to_head
            WHERE tour = 'atp'
              AND surface = 'All'
              AND (
                  (player_a_name = 'Roger Federer' AND player_b_name = 'Rafael Nadal')
                  OR (player_a_name = 'Rafael Nadal' AND player_b_name = 'Novak Djokovic')
              )
            """
        )
        h2h = {
            (a, b): (int(mp), int(aw), int(bw), int(wo), int(fp))
            for a, b, mp, aw, bw, wo, fp in cur.fetchall()
        }

        assert h2h[("Roger Federer", "Rafael Nadal")] == (40, 16, 24, 1, 24)
        assert h2h[("Rafael Nadal", "Novak Djokovic")] == (60, 29, 31, 0, 28)


def test_curated_view_columns_and_next_gen_title_exclusion(
    pg_views_conn: psycopg.Connection,
    require_full_atp_2000_2025: None,
) -> None:
    """Verify indoor, atp_id, country_history, and Next Gen ATP Finals title exclusion."""
    with pg_views_conn.cursor() as cur:
        # v_match_details exposes clean indoor domain ('I', 'O', or NULL) on curated data.
        cur.execute(
            """
            SELECT
                COUNT(*) FILTER (WHERE indoor IN ('I', 'O')),
                COUNT(*) FILTER (WHERE indoor IS NOT NULL AND indoor NOT IN ('I', 'O'))
            FROM v_match_details
            WHERE tour = 'atp'
            """
        )
        valid_indoor, invalid_indoor = cur.fetchone()
        assert int(invalid_indoor) == 0
        assert int(valid_indoor) > 70_000

        # v_player_career_stats exposes official atp_id and verified country_history.
        cur.execute(
            """
            SELECT atp_id, ioc, country_history
            FROM v_player_career_stats
            WHERE tour = 'atp' AND surface = 'All' AND atp_id = 'O207'
            """
        )
        ouahab = cur.fetchone()
        assert ouahab == ("O207", "MAR", "ALG (2002-2013), MAR (2014-2022)")

        # All Next Gen Finals editions (-7696, including 'Next Gen ATP Finals' in 2018/2025)
        # must be excluded from official ATP singles titles (e.g. 2017 champion CH27 Hyeon Chung has 0).
        cur.execute(
            """
            SELECT COUNT(*)
            FROM v_match_details
            WHERE tour = 'atp' AND tourney_id ~ '-7696$' AND round = 'F'
            """
        )
        assert int(cur.fetchone()[0]) >= 8

        cur.execute(
            """
            SELECT titles
            FROM v_player_career_stats
            WHERE tour = 'atp' AND surface = 'All' AND atp_id = 'CH27'
            """
        )
        chung_titles = cur.fetchone()
        assert chung_titles is not None and int(chung_titles[0]) == 0
