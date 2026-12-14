"""Declarative, version-controlled overrides for Milestone 7.5 ATP reconciliation.

Every entry in this module represents an empirically audited identity bridge,
duplicate-ID collapse, or ground-truth conflict resolution verified against
`data/raw/atp/` and `data/raw/tml/` (2000-2026).

No I/O or DataFrame mutation happens in this module.
"""

from __future__ import annotations

from tennis_analytics.tml import TML_PLAYER_ID_OVERRIDES

# Unambiguous 1-to-1 same-country code aliases (legacy IOC or ISO-3 -> official
# modern IOC/ATP 3-letter code). Geopolitical transitions (e.g. YUG/SCG -> SRB/MNE)
# are intentionally excluded so they can be tracked accurately in `country_history`.
IOC_CODE_ALIASES: dict[str, str] = {
    "BRB": "BAR",  # Barbados (ISO -> IOC)
    "LIB": "LBN",  # Lebanon (legacy IOC -> modern IOC)
    "NMI": "MNP",  # Northern Mariana Islands
    "PRT": "POR",  # Portugal (ISO -> IOC)
    "PRY": "PAR",  # Paraguay (ISO -> IOC)
    "ROM": "ROU",  # Romania (legacy IOC -> modern IOC)
    "SIN": "SGP",  # Singapore (legacy IOC -> modern IOC)
    "TGO": "TOG",  # Togo (ISO -> IOC)
}

# Verified cases where TML contains two distinct ATP IDs for the exact same player.
# Maps secondary/retired TML ID -> canonical active ATP ID.
TML_ID_ALIASES: dict[str, str] = {
    "M0L0": "A0G8",  # Amr Elsayed (EGY): 2020-2025 M0L0 updated to 2026 A0G8 (Sackmann 209871)
    "RG88": "RB00",  # Ricardo Rodriguez - Pace (VEN): 2017 RG88 duplicate of RB00 (Sackmann 106175)
}

# Verified canonical TML ATP ID -> canonical Sackmann integer `player_id` overrides.
# Covers:
#   - 5 original spelling/nickname overrides from `tennis_analytics.tml`
#   - 3 father-son / explicit disambiguations
#   - 47 2000-2025 spelling/nickname variants verified via shared match audit
#   - 2 historical 2000/2008 players verified via Section 4 mirror-match audit
PLAYER_ID_OVERRIDES: dict[str, int] = {
    **TML_PLAYER_ID_OVERRIDES,
    # Father-son & explicit disambiguations
    "D214": 210013,  # Martin Damm Sr (CZE, 2000-2002)
    "D0DT": 102093,  # Martin Damm Jr (USA, 2024-2026)
    "MF36": 105080,  # Miloslav Mecir Jr (SVK, 2013-2014)
    # 47 spelling/nickname variants verified across 2000-2025 shared matches
    "W270": 108593,  # Wayne Wong -> Wing Luen Wong (HKG)
    "N777": 108797,  # Diego Nunez -> Luis Diego Nunez (MEX)
    "C428": 108583,  # Daniel Chavez -> Daniel Chavez Morales (GUA)
    "A499": 103914,  # Omar Alawadhi -> Omar Awadhy (UAE)
    "A361": 103637,  # Marcello Amador -> Marcelo Amador (MEX)
    "A495": 108619,  # Jao Ayoub -> Jad Ayoub (LBN/LIB)
    "B967": 108635,  # Juan Barboza -> Juan Pablo Barboza (PAR)
    "B972": 108613,  # David Babayan -> Davit Babayan (ARM)
    "SB59": 108636,  # Lais Salim -> Lays Salim (SYR)
    "Y101": 108660,  # Fady Youssef -> Fadi Youssef (LBN/LIB)
    "A592": 108667,  # Akwasi Ahenkora -> Kwasi Ahenkora (GHA)
    "BA58": 108650,  # Piet Hein Boekel -> Peit Hein Boekel (AHO)
    "M908": 108662,  # Lavaughan Munroe -> Lavaughn Munroe (BAH)
    "A563": 104580,  # Haythem Abid -> Haithem Abid (TUN)
    "MC64": 108680,  # Sergei Makashin -> Sergey Makashin (TJK)
    "G726": 108894,  # Paul Gerbaud -> Pau Gerbaud Farras (AND)
    "V427": 108891,  # Jose Velazquez -> Jose Antonio Velazquez (DOM)
    "G717": 104523,  # Fred Gil -> Frederico Gil (POR)
    "MB94": 104895,  # Abdullah Maqdes -> Abdullah Maqdas (KUW)
    "B971": 108914,  # Rachid Baba-Aisa -> Rachid Baba Aissa (ALG)
    "R240": 101869,  # Juan-Luis Rascon-Lope -> Juan Luis Tati Rascon (ESP)
    "G580": 103872,  # Dimitar Grabul -> Dimitar Grabuloski (MKD)
    "BI09": 108961,  # Abdul-Hazli Bin Zainuddin -> Abd Hazli Bin Zainuddin (MAS)
    "K800": 108974,  # Christofer Koutrouzas -> Christopher Koutrouzas (CYP)
    "MC18": 104707,  # Denis Matsukevich -> Denis Matsukevitch (RUS)
    "SI19": 108685,  # Frederik Sletting-Johnsen -> Frederick Sletting Johnsen (NOR)
    "CC23": 108976,  # Giorgi Chantouria -> George Chantouria (GEO)
    "L449": 108722,  # Demetris Leontis -> Demetrios Leontis (CYP)
    "BD83": 105012,  # Aliaksandr Bury -> Alexander Bury (BLR)
    "A769": 105201,  # Marc Abdelnour -> Marc Abdulnour (SYR)
    "TC00": 105372,  # Issam Haitham Taweel -> Issam Al Tawil (EGY)
    "AC35": 108782,  # Muhammad Abid -> Mahammad Abid (PAK)
    "J344": 104856,  # Min-Hyeok Cho -> Min Hyoek Cho (KOR)
    "D908": 106053,  # Philipp Davydenko -> Philip Davydenko (RUS)
    "I326": 111181,  # Pruchya Isaro -> Pruchya Isarow (THA)
    "KB80": 106194,  # Nuttanon Kadchapanan -> Nutthanon Kadchapanan (THA)
    "B0DJ": 207277,  # Illya Beloborodko -> Illia Biloborodko (UKR)
    "MW62": 200125,  # Nikita Mashtakov -> Mykyta Mashtakov (UKR)
    "SR81": 126939,  # Khumoyun Sultanov -> Khumoun Sultanov (UZB)
    "F0BA": 207421,  # Alexander Fairbanks -> Alex Fairbanks (SRI)
    "HB24": 122236,  # Roman Khassanov -> Roman Hassanov (KAZ)
    "M0D4": 207134,  # M Rifki Fitriadi -> Fitriadi M Rifqi (INA)
    "A0G8": 209871,  # Amr Elsayed (also aliased from M0L0) -> Amr Elsayed Abdou Ahmed Mohamed (EGY)
    "MP13": 124154,  # Mukund Sasikumar -> Sasi Kumar Mukund (IND)
    "CJ60": 126612,  # Alexandr Cozbinov -> Alexander Cozbinov (MDA)
    "A0C5": 206782,  # Dimitris Azoidis -> Demetris Azoides (GRE)
    "S09P": 200321,  # Sanhui Shin -> San Hui Sin (KOR)
    # 2 historical players verified via Section 4 mirror-match audit
    "T234": 108799,  # Jorge-Minodo Tejada -> Jorge Tejada (GUA, 2000)
    "KH43": 108702,  # Georgios Kallis -> George Kallis (CYP, 2008)
}

# Verified duplicate numeric IDs inside Sackmann's `atp_players.csv` (29 players).
# Maps secondary/duplicate Sackmann `player_id` -> canonical Sackmann `player_id`.
# Genuine cross-source attribution bugs (e.g. W857/Seong Chan Hong, N0AM/Eduardo Nava,
# T732/Gwinyai Chingoka) are NOT merged here; they are handled at the match level.
SACKMANN_DUPLICATE_ID_MAP: dict[int, int] = {
    108628: 104092,  # Jhonathan Medina-Alvarez (MA71, VEN)
    108651: 109731,  # Sandor Martinez (M886, CUB)
    108596: 125882,  # Ramin Raziani (R392, IRI)
    108657: 125879,  # Aliaksandr Skrypko (SC51, BLR)
    108617: 200868,  # Husain Al-Ashwak (A492, KUW)
    108637: 125920,  # Nomee Qamar (Q020, PAK)
    108621: 109282,  # Akbar Taheri (T292, IRI)
    108678: 125877,  # Eddy Gonzalez (G630, CUB)
    108918: 125943,  # Favel Freyre (F512, CUB)
    108922: 103022,  # Will Farah (F431, LBN)
    118808: 209226,  # Adolfo Daniel Vallejo (V0DP, PAR)
    213713: 144949,  # Menelaos Efstathiou (EA31, CYP)
    108585: 102020,  # Americo Tupi Venero (V157, PER)
    108910: 125906,  # Matt Prentice (P690, NZL)
    202316: 213517,  # Dac Thien Nguyen (N0A0, VIE)
    209870: 211326,  # Gunawan Trismuwantara (T0EN, INA)
    209964: 209520,  # Liova Ajavon (A0GB, TOG)
    108595: 126042,  # Mohammad Reza Tavakoli (T268, IRI)
    108658: 201035,  # Yanquiel Medina (MA83, CUB)
    117349: 108668,  # Frederick Egyir (E671, GHA)
    108953: 200776,  # Lorenzo Gonzalez (G550, PAR)
    108967: 109659,  # Vitaley Pavlov (PC32, KAZ)
    103805: 103806,  # Catalin-Ionut Gard (G493, ROU)
    211776: 212021,  # Martin Landaluce (L0IL, ESP)
    149284: 144664,  # Atilio Jose Flores (FB99, ESA)
    208597: 209409,  # Coleman Wong (W0BH, HKG)
    211468: 210545,  # Luis Carlos Alvarez (A0IY, MEX)
    213547: 213810,  # Alex Santino Nunez Vera (N0FT, PAR)
    212249: 205831,  # Ammar Alhogbani (AG30, KSA)
}

# Verified ground-truth profile overrides keyed by canonical `atp_id`.
# Allowed keys per player: `name_first`, `name_last`, `hand`, `dob`, `ioc`, `height`.
# Populated after manual review of `data/curated/atp/conflicts/player_conflicts.csv`.
PLAYER_PROFILE_OVERRIDES: dict[str, dict[str, object]] = {}

# Verified nationality-switch history strings keyed by canonical `atp_id`,
# e.g. `"G681": "RUS (2000-2021), GEO (2022-2025)"`.
# Populated after reviewing nationality switchers in `player_conflicts.csv`.
COUNTRY_SWITCH_HISTORY: dict[str, str] = {}

# Verified tournament-level `indoor` overrides keyed by canonical `tourney_id`.
INDOOR_TOURNEY_OVERRIDES: dict[str, str] = {
    "2003-481": "I",  # Copenhagen 2003: 1-row 'O' typo among 30 'I' rows in TML
}

# Verified tournament-level `surface` overrides keyed by canonical `tourney_id`.
# Populated after reviewing the Davis Cup surface conflicts in `match_conflicts_tier1.csv`.
SURFACE_TOURNEY_OVERRIDES: dict[str, str] = {}

# Verified tournament-level overrides where Sackmann `minutes` should take precedence
# over TML (e.g. events with constant placeholder durations in TML).
# Populated after verifying exact `tourney_id`s in `match_conflicts_tier1.csv`.
MINUTES_PREFER_SACKMANN_TOURNEYS: frozenset[str] = frozenset()

# Cosmetic official ATP tournament name fixes applied to curated `tourney_name`.
TOURNEY_NAME_FIXES: dict[str, str] = {
    "Us Open": "US Open",
}

# Verified Sackmann match exclusions: tuples of
# `(season, tourney_name_substring_lower, winner_compact_name, loser_compact_name, score_substring_lower)`.
# Used to drop confirmed non-official / abandoned rows absent from ATP/TML.
SACKMANN_MATCH_EXCLUSIONS: tuple[tuple[int, str, str, str, str], ...] = (
    # 2025 Davis Cup WG2 R1 ESA vs ROU: unfinished abandoned dead rubber
    (2025, "esa vs rou", "gabrielghetu", "juancarlosfuentesvasquez", "abd"),
)

# Verified Sackmann inverted winner/loser bugs to swap before match alignment:
# tuples of `(season, tourney_name_substring_lower, sack_winner_compact, sack_loser_compact)`.
SACKMANN_WINNER_LOSER_SWAPS: tuple[tuple[int, str, str, str], ...] = (
    # 2024 Paris Olympics R1 W/O: Moutet advanced (Struff withdrew); Sackmann inverted W/L.
    (2024, "olympics", "janlennardstruff", "corentinmoutet"),
)

# Verified Sackmann per-match player attribution fixes applied before alignment:
# tuples of `(season, tourney_name_substring_lower, wrong_sackmann_id, correct_sackmann_id)`.
SACKMANN_MATCH_PLAYER_FIXES: tuple[tuple[int, str, int, int], ...] = (
    # 2023 Roland Garros: Emilio Nava (207182) was misattributed to brother Eduardo Nava (124013).
    (2023, "roland garros", 124013, 207182),
)

# Verified TML per-match player attribution fixes applied before alignment:
# tuples of `(season, tourney_name_substring_lower, wrong_tml_id, correct_sackmann_id)`.
# The replacement canonical `atp_id` and bio fields are resolved from the curated players table.
TML_MATCH_PLAYER_FIXES: tuple[tuple[int, str, str, int], ...] = (
    # 2022 Davis Cup Finals RR (KOR ties): Seong Chan Hong (111805, KOR) was misattributed to W857 Tung-Lin Wu (TPE).
    (2022, "kor", "W857", 111805),
)

# Verified per-match field overrides keyed by `(tourney_id, winner_atp_id, loser_atp_id)`.
# Populated in Commit 4 after reviewing `match_conflicts_tier1.csv`.
MATCH_FIELD_OVERRIDES: dict[tuple[str, str, str], dict[str, object]] = {}


def normalize_ioc_code(code: object) -> str | None:
    """Return an uppercase canonical IOC/ATP 3-letter code or None."""
    if code is None:
        return None
    text = str(code).strip().upper()
    if not text or text in {"NAN", "NONE", "<NA>"}:
        return None
    return IOC_CODE_ALIASES.get(text, text)


def normalize_tml_id(tml_id: object) -> str | None:
    """Return a canonical stripped TML player ID after applying `TML_ID_ALIASES`."""
    if tml_id is None:
        return None
    text = str(tml_id).strip()
    if not text or text.lower() in {"nan", "none", "<na>"}:
        return None
    return TML_ID_ALIASES.get(text, text)


def canonicalize_sackmann_id(player_id: int) -> int:
    """Map a duplicate Sackmann `player_id` to its canonical ID (identity otherwise)."""
    return SACKMANN_DUPLICATE_ID_MAP.get(player_id, player_id)
