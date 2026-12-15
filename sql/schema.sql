-- Tennis-Analytics PostgreSQL Schema
--
-- Defensive, multi-tour relational schema for professional tennis match data
-- (reconciled Jeff Sackmann + TennisMyLife ATP archive, plus raw Sackmann
-- compatibility). Designed for ATP 2000-2026+ in v2, while remaining compatible
-- with older seasons (back to 1968) and WTA without breaking changes.
--
-- Key conventions:
--   * `tour` (lowercase, e.g. 'atp', 'wta') is part of every natural key.
--   * Categorical codes use TEXT rather than rigid SQL ENUMs.
--   * Missing/corrupt values are stored as NULL, never 0.
--   * Safe to re-run (CREATE TABLE/INDEX IF NOT EXISTS).

-- =============================================================================
-- 1. players
-- =============================================================================
-- Canonical static/latest player metadata sourced from <tour>_players.csv.
-- Time-dependent match snapshots (age, rank, rank_points, seed, entry) live on
-- `matches` instead.

CREATE TABLE IF NOT EXISTS players (
    tour             TEXT        NOT NULL,
    player_id        INTEGER     NOT NULL,
    atp_id           TEXT,
    name_first       TEXT,
    name_last        TEXT,
    hand             TEXT,
    birth_date       DATE,
    birth_year       SMALLINT,
    ioc              TEXT,
    country_history  TEXT,
    height_cm        SMALLINT,
    wikidata_id      TEXT,

    CONSTRAINT pk_players PRIMARY KEY (tour, player_id),
    CONSTRAINT chk_players_tour_format
        CHECK (tour = LOWER(BTRIM(tour)) AND tour <> ''),
    CONSTRAINT chk_players_atp_id_nonempty
        CHECK (atp_id IS NULL OR BTRIM(atp_id) <> ''),
    CONSTRAINT chk_players_birth_year_range
        CHECK (birth_year BETWEEN 1800 AND 2100),
    CONSTRAINT chk_players_birth_date_year_match
        CHECK (birth_date IS NULL OR birth_year = EXTRACT(YEAR FROM birth_date)::SMALLINT),
    CONSTRAINT chk_players_height_range
        CHECK (height_cm BETWEEN 140 AND 230)
);

-- Idempotent column & constraint upgrades for databases initialized before Milestone 7.5b.
ALTER TABLE players ADD COLUMN IF NOT EXISTS atp_id TEXT;
ALTER TABLE players ADD COLUMN IF NOT EXISTS country_history TEXT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'chk_players_atp_id_nonempty'
          AND conrelid = 'players'::regclass
    ) THEN
        ALTER TABLE players
            ADD CONSTRAINT chk_players_atp_id_nonempty
            CHECK (atp_id IS NULL OR BTRIM(atp_id) <> '');
    END IF;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS uq_players_tour_atp_id
    ON players (tour, atp_id)
    WHERE atp_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_players_tour_name_last
    ON players (tour, name_last);

COMMENT ON TABLE players IS
    'Canonical static/latest player metadata per tour, sourced from <tour>_players.csv.';


-- =============================================================================
-- 2. tournaments
-- =============================================================================
-- One row per (tour, tourney_id). `season` is derived from the leading 4 digits
-- of `tourney_id` rather than `tourney_date` (e.g. 2025 United Cup starts on
-- 2024-12-27). `tourney_date` represents the tournament start week, not the
-- exact day of an individual match.

CREATE TABLE IF NOT EXISTS tournaments (
    tour           TEXT      NOT NULL,
    tourney_id     TEXT      NOT NULL,
    season         SMALLINT  NOT NULL,
    tourney_name   TEXT      NOT NULL,
    surface        TEXT,
    tourney_level  TEXT,
    indoor         TEXT,
    draw_size      SMALLINT,
    tourney_date   DATE      NOT NULL,

    CONSTRAINT pk_tournaments PRIMARY KEY (tour, tourney_id),
    CONSTRAINT chk_tournaments_tour_format
        CHECK (tour = LOWER(BTRIM(tour)) AND tour <> ''),
    CONSTRAINT chk_tournaments_tourney_id_nonempty
        CHECK (tourney_id <> ''),
    CONSTRAINT chk_tournaments_season_range
        CHECK (season BETWEEN 1850 AND 2100),
    CONSTRAINT chk_tournaments_name_nonempty
        CHECK (tourney_name <> ''),
    CONSTRAINT chk_tournaments_indoor_valid
        CHECK (indoor IS NULL OR indoor IN ('I', 'O')),
    CONSTRAINT chk_tournaments_draw_size_positive
        CHECK (draw_size > 0)
);

-- Idempotent column & constraint upgrade for databases initialized before Milestone 7.5b.
ALTER TABLE tournaments ADD COLUMN IF NOT EXISTS indoor TEXT;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'chk_tournaments_indoor_valid'
          AND conrelid = 'tournaments'::regclass
    ) THEN
        ALTER TABLE tournaments
            ADD CONSTRAINT chk_tournaments_indoor_valid
            CHECK (indoor IS NULL OR indoor IN ('I', 'O'));
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_tournaments_tour_date
    ON tournaments (tour, tourney_date, tourney_id);

CREATE INDEX IF NOT EXISTS idx_tournaments_tour_season
    ON tournaments (tour, season);

CREATE INDEX IF NOT EXISTS idx_tournaments_tour_surface
    ON tournaments (tour, surface);

COMMENT ON TABLE tournaments IS
    'Tournament-level metadata per tour; season is derived from tourney_id.';


-- =============================================================================
-- 3. matches
-- =============================================================================
-- One row per match. `match_uid` is a deterministic single-column primary key
-- formatted as `<tour>:<tourney_id>:<match_num>` (enforced alongside the unique
-- natural key `(tour, tourney_id, match_num)`).
--
-- Serve and break-point columns are NULL (never 0) for walkovers and missing
-- stat feeds. Rare upstream serve-math inconsistencies are preserved and
-- flagged via `has_stat_anomaly`.

CREATE TABLE IF NOT EXISTS matches (
    match_uid           TEXT              NOT NULL,
    tour                TEXT              NOT NULL,
    tourney_id          TEXT              NOT NULL,
    match_num           INTEGER           NOT NULL,

    -- Match context & outcome
    round               TEXT,
    best_of             SMALLINT,
    score               TEXT,
    completion_status   TEXT              NOT NULL,
    minutes             SMALLINT,
    has_stat_anomaly    BOOLEAN           NOT NULL DEFAULT FALSE,

    -- Winner match-time snapshot
    winner_id           INTEGER           NOT NULL,
    winner_seed         SMALLINT,
    winner_entry        TEXT,
    winner_age          DOUBLE PRECISION,
    winner_rank         INTEGER,
    winner_rank_points  INTEGER,

    -- Loser match-time snapshot
    loser_id            INTEGER           NOT NULL,
    loser_seed          SMALLINT,
    loser_entry         TEXT,
    loser_age           DOUBLE PRECISION,
    loser_rank          INTEGER,
    loser_rank_points   INTEGER,

    -- Winner serve & break-point statistics
    w_ace               SMALLINT,
    w_df                SMALLINT,
    w_svpt              SMALLINT,
    w_1st_in            SMALLINT,
    w_1st_won           SMALLINT,
    w_2nd_won           SMALLINT,
    w_sv_gms            SMALLINT,
    w_bp_saved          SMALLINT,
    w_bp_faced          SMALLINT,

    -- Loser serve & break-point statistics
    l_ace               SMALLINT,
    l_df                SMALLINT,
    l_svpt              SMALLINT,
    l_1st_in            SMALLINT,
    l_1st_won           SMALLINT,
    l_2nd_won           SMALLINT,
    l_sv_gms            SMALLINT,
    l_bp_saved          SMALLINT,
    l_bp_faced          SMALLINT,

    CONSTRAINT pk_matches PRIMARY KEY (match_uid),
    CONSTRAINT uq_matches_natural_key UNIQUE (tour, tourney_id, match_num),

    CONSTRAINT fk_matches_tournament
        FOREIGN KEY (tour, tourney_id)
        REFERENCES tournaments (tour, tourney_id),
    CONSTRAINT fk_matches_winner
        FOREIGN KEY (tour, winner_id)
        REFERENCES players (tour, player_id),
    CONSTRAINT fk_matches_loser
        FOREIGN KEY (tour, loser_id)
        REFERENCES players (tour, player_id),

    -- Universal integrity checks
    CONSTRAINT chk_matches_tour_format
        CHECK (tour = LOWER(BTRIM(tour)) AND tour <> ''),
    CONSTRAINT chk_matches_uid_format
        CHECK (match_uid = tour || ':' || tourney_id || ':' || match_num::TEXT),
    CONSTRAINT chk_matches_match_num_nonneg
        CHECK (match_num >= 0),
    CONSTRAINT chk_matches_distinct_players
        CHECK (winner_id <> loser_id),
    CONSTRAINT chk_matches_best_of_positive
        CHECK (best_of > 0),
    CONSTRAINT chk_matches_minutes_positive
        CHECK (minutes > 0),
    CONSTRAINT chk_matches_completion_status_nonempty
        CHECK (completion_status <> ''),

    CONSTRAINT chk_matches_winner_seed_positive
        CHECK (winner_seed > 0),
    CONSTRAINT chk_matches_loser_seed_positive
        CHECK (loser_seed > 0),
    CONSTRAINT chk_matches_winner_age_positive
        CHECK (winner_age > 0),
    CONSTRAINT chk_matches_loser_age_positive
        CHECK (loser_age > 0),
    CONSTRAINT chk_matches_winner_rank_positive
        CHECK (winner_rank > 0),
    CONSTRAINT chk_matches_loser_rank_positive
        CHECK (loser_rank > 0),
    CONSTRAINT chk_matches_winner_rank_points_nonneg
        CHECK (winner_rank_points >= 0),
    CONSTRAINT chk_matches_loser_rank_points_nonneg
        CHECK (loser_rank_points >= 0),

    -- Non-negative serve & break-point counts
    CONSTRAINT chk_matches_w_ace_nonneg      CHECK (w_ace >= 0),
    CONSTRAINT chk_matches_w_df_nonneg       CHECK (w_df >= 0),
    CONSTRAINT chk_matches_w_svpt_nonneg     CHECK (w_svpt >= 0),
    CONSTRAINT chk_matches_w_1st_in_nonneg   CHECK (w_1st_in >= 0),
    CONSTRAINT chk_matches_w_1st_won_nonneg  CHECK (w_1st_won >= 0),
    CONSTRAINT chk_matches_w_2nd_won_nonneg  CHECK (w_2nd_won >= 0),
    CONSTRAINT chk_matches_w_sv_gms_nonneg   CHECK (w_sv_gms >= 0),
    CONSTRAINT chk_matches_w_bp_saved_nonneg CHECK (w_bp_saved >= 0),
    CONSTRAINT chk_matches_w_bp_faced_nonneg CHECK (w_bp_faced >= 0),

    CONSTRAINT chk_matches_l_ace_nonneg      CHECK (l_ace >= 0),
    CONSTRAINT chk_matches_l_df_nonneg       CHECK (l_df >= 0),
    CONSTRAINT chk_matches_l_svpt_nonneg     CHECK (l_svpt >= 0),
    CONSTRAINT chk_matches_l_1st_in_nonneg   CHECK (l_1st_in >= 0),
    CONSTRAINT chk_matches_l_1st_won_nonneg  CHECK (l_1st_won >= 0),
    CONSTRAINT chk_matches_l_2nd_won_nonneg  CHECK (l_2nd_won >= 0),
    CONSTRAINT chk_matches_l_sv_gms_nonneg   CHECK (l_sv_gms >= 0),
    CONSTRAINT chk_matches_l_bp_saved_nonneg CHECK (l_bp_saved >= 0),
    CONSTRAINT chk_matches_l_bp_faced_nonneg CHECK (l_bp_faced >= 0)
);

-- Note: (tour, tourney_id) lookups are already served by the leading columns
-- of the unique index on (tour, tourney_id, match_num).
CREATE INDEX IF NOT EXISTS idx_matches_tour_winner
    ON matches (tour, winner_id);

CREATE INDEX IF NOT EXISTS idx_matches_tour_loser
    ON matches (tour, loser_id);

CREATE INDEX IF NOT EXISTS idx_matches_tour_completion_status
    ON matches (tour, completion_status);

COMMENT ON TABLE matches IS
    'Match-level results, match-time player snapshots, and serve/break-point stats per tour.';


-- =============================================================================
-- 4. match_elo
-- =============================================================================
-- One row per match (1:1 with `matches` via `match_uid`) storing strictly
-- pre-match (`*_before`) and post-match (`*_after`) overall and surface Elo
-- ratings, plus prior rated match counts.
--
-- Downstream feature pipelines read only `*_before` columns to guarantee zero
-- target leakage. Skipped matches (e.g. walkovers, abandoned, defaults) keep
-- `elo_updated = FALSE` with `*_after = *_before`. Matches with `surface IS NULL`
-- still track overall Elo while leaving surface Elo columns NULL.

CREATE TABLE IF NOT EXISTS match_elo (
    match_uid                      TEXT              NOT NULL,
    tour                           TEXT              NOT NULL,
    surface                        TEXT,
    elo_updated                    BOOLEAN           NOT NULL,

    -- Overall Elo & prior rated match counts
    winner_elo_before              DOUBLE PRECISION  NOT NULL,
    winner_elo_after               DOUBLE PRECISION  NOT NULL,
    loser_elo_before               DOUBLE PRECISION  NOT NULL,
    loser_elo_after                DOUBLE PRECISION  NOT NULL,
    winner_matches_before          INTEGER           NOT NULL,
    loser_matches_before           INTEGER           NOT NULL,

    -- Surface-specific Elo & prior surface rated match counts (NULL when surface IS NULL)
    winner_surface_elo_before      DOUBLE PRECISION,
    winner_surface_elo_after       DOUBLE PRECISION,
    loser_surface_elo_before       DOUBLE PRECISION,
    loser_surface_elo_after        DOUBLE PRECISION,
    winner_surface_matches_before  INTEGER,
    loser_surface_matches_before   INTEGER,

    CONSTRAINT pk_match_elo PRIMARY KEY (match_uid),
    CONSTRAINT fk_match_elo_match
        FOREIGN KEY (match_uid)
        REFERENCES matches (match_uid)
        ON DELETE CASCADE,

    CONSTRAINT chk_match_elo_tour_format
        CHECK (tour = LOWER(BTRIM(tour)) AND tour <> ''),
    CONSTRAINT chk_match_elo_uid_tour_prefix
        CHECK (LEFT(match_uid, LENGTH(tour) + 1) = tour || ':'),
    CONSTRAINT chk_match_elo_surface_nonempty
        CHECK (surface IS NULL OR BTRIM(surface) <> ''),
    CONSTRAINT chk_match_elo_matches_before_nonneg
        CHECK (winner_matches_before >= 0 AND loser_matches_before >= 0),
    CONSTRAINT chk_match_elo_surface_matches_before_nonneg
        CHECK (winner_surface_matches_before >= 0 AND loser_surface_matches_before >= 0),
    CONSTRAINT chk_match_elo_surface_null_consistency
        CHECK (
            (
                surface IS NULL
                AND winner_surface_elo_before IS NULL
                AND winner_surface_elo_after IS NULL
                AND loser_surface_elo_before IS NULL
                AND loser_surface_elo_after IS NULL
                AND winner_surface_matches_before IS NULL
                AND loser_surface_matches_before IS NULL
            )
            OR (
                surface IS NOT NULL
                AND winner_surface_elo_before IS NOT NULL
                AND winner_surface_elo_after IS NOT NULL
                AND loser_surface_elo_before IS NOT NULL
                AND loser_surface_elo_after IS NOT NULL
                AND winner_surface_matches_before IS NOT NULL
                AND loser_surface_matches_before IS NOT NULL
            )
        ),
    CONSTRAINT chk_match_elo_skipped_unchanged
        CHECK (
            elo_updated
            OR (
                winner_elo_after = winner_elo_before
                AND loser_elo_after = loser_elo_before
                AND winner_surface_elo_after IS NOT DISTINCT FROM winner_surface_elo_before
                AND loser_surface_elo_after IS NOT DISTINCT FROM loser_surface_elo_before
            )
        )
);

CREATE INDEX IF NOT EXISTS idx_match_elo_tour_surface
    ON match_elo (tour, surface);

COMMENT ON TABLE match_elo IS
    'Chronological pre-match and post-match overall and surface Elo ratings per match (1:1 with matches).';
