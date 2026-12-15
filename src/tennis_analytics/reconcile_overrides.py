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
    "SVN": "SLO",  # Slovenia (ISO -> IOC; fixes S1AJ Ziga Sesko)
    "TGO": "TOG",  # Togo (ISO -> IOC)
}

# Normalize 1-letter Sackmann entry typos to canonical ATP/TML entry codes.
ENTRY_CODE_ALIASES: dict[str, str] = {
    "L": "LL",  # Lucky Loser
    "S": "SE",  # Special Exempt
    "W": "WC",  # Wild Card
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
# Verified against ATP Tour / ITF / Wikipedia (see `docs/conflict_resolution_log.md`).
PLAYER_PROFILE_OVERRIDES: dict[str, dict[str, object]] = {
    # Hand (1)
    "J344": {"hand": "A"},  # Min-Hyeok Cho (ATP Tour lists ambidextrous)
    # Date of birth (8)
    "T133": {"dob": "19680622"},  # Miguel Tobon Sr (Sackmann overwrote with son's 20060619)
    "Y039": {"dob": "19760926"},  # Yu Zhang (Sackmann 20020822 namesake; TML ~5m off)
    "K741": {"dob": "19861204"},  # Shahzad Khan (Sackmann right)
    "I189": {"dob": "19871114"},  # Nodar Itonishvili (TML right)
    "R808": {"dob": "19870607"},  # Roman Recarte (Sackmann right)
    "F640": {"dob": "19820409"},  # Jesus Francisco Felix (TML right)
    "M579": {"dob": "19730313"},  # Rolandas Murashka (TML right)
    "104421": {"dob": "19840902"},  # Martin Vilarrubi (Sackmann right)
    # Height >= 5 cm (16; TML 15-1, only AD23 Oliver Anderson was Sackmann)
    "HA28": {"height": 191},  # Filip Horansky (TML)
    "B0NO": {"height": 193},  # Darwin Blanch (TML)
    "S681": {"height": 183},  # Cyril Saulnier (TML)
    "MF36": {"height": 196},  # Miloslav Mecir Jr (TML; Sackmann copied father's 190)
    "AD23": {"height": 175},  # Oliver Anderson (Sackmann right; TML had 169)
    "B837": {"height": 178},  # Marcos Baghdatis (TML)
    "A202": {"height": 185},  # Wayne Arthurs (TML)
    "B0CD": {"height": 193},  # Jenson Brooksby (TML)
    "C813": {"height": 178},  # Ti Chen (TML)
    "M776": {"height": 185},  # Michal Mertinak (TML)
    "K964": {"height": 188, "ioc": "GBR"},  # Brydan Klein (TML height + switched AUS -> GBR)
    "E152": {"height": 175},  # Jonathan Erlich (TML)
    "LE01": {"height": 170},  # Duckhee Lee (TML)
    "GB42": {"height": 183},  # Alejandro Gomez (TML)
    "M538": {"height": 180},  # Diego Moyano (TML)
    "D0JI": {"height": 183},  # Manas Dhamne (TML)
    # Final/verified IOC for single-country errors, nationality switchers, and dual reps
    "G681": {"ioc": "RUS"},  # Teymuraz Gabashvili (Sackmann right; born GEO, played only for RUS)
    "O207": {"ioc": "MAR"},  # Lamine Ouahab (ALG -> MAR)
    "A006": {"ioc": "USA"},  # Ronald Agenor (HAI -> USA; Sackmann has final USA)
    "R628": {"ioc": "AND"},  # Laurent Recouderc (FRA -> AND)
    "R704": {"ioc": "HKG"},  # Karan Rastogi (IND -> HKG)
    "W272": {"ioc": "NZL"},  # Wesley Whitehouse (RSA -> NZL)
    "GB61": {"ioc": "CRO"},  # Viktor Galovic (ITA -> CRO)
    "SF48": {"ioc": "USA"},  # Olivier Sajous (HAI -> USA)
    "B0D6": {"ioc": "MAR"},  # Taha Baadi (CAN -> MAR)
    "TC00": {"ioc": "EGY"},  # Issam Haitham Taweel (SYR -> EGY)
    "C995": {"ioc": "CYP"},  # Rares Cuzdriorean (ROU -> CYP; Sackmann has final CYP)
    "K479": {"ioc": "HKG"},  # Ognian Kolev (BUL -> HKG)
    "T310": {"ioc": "SRB"},  # Goran Tosic (YUG -> SCG -> MNE -> SRB)
    "BD45": {"ioc": "USA"},  # Chris Brandi (PUR / USA)
    "M690": {"ioc": "UKR"},  # Dimitri Mazur (UZB -> UKR; Sackmann has final UKR)
    "ME73": {"ioc": "BAR"},  # Anthony Marshall (GBR -> BAR; Sackmann has final BAR)
    "AB25": {"ioc": "USA"},  # Gonzales Austin (TML right; Sackmann wrong HAI)
    "BP48": {"ioc": "LBN"},  # Jad Ballout (TML right; Sackmann wrong TPE)
    "N777": {"ioc": "MEX"},  # Diego Nunez (TML right; Sackmann wrong CRC)
    "W536": {"ioc": "HKG"},  # Gilbert Wong (competed for HKG; also indexed CHN)
    "AG30": {"ioc": "KSA"},  # Ammar Alhogbani (USA tour / KSA Davis Cup)
    "B0PD": {"ioc": "IRL"},  # Peter Buldorini (ITA -> IRL)
    "CG35": {"ioc": "BOL"},  # Luis Diego Chavez Villalpando (TML right; Sackmann wrong ESP)
    "E225": {"ioc": "AHO"},  # Jason Engelhardt (Sackmann right; TML wrong ANT)
    "G0J7": {"ioc": "MEX"},  # Eugenio Gonzalez Fitzmaurice (TML right; Sackmann wrong USA)
    "M0FV": {"ioc": "ESA"},  # Lluis Miralles (ESP -> ESA)
    "N246": {"ioc": "HKG"},  # Chris Numbers (USA -> HKG; Sackmann has final HKG)
    "P592": {"ioc": "USA"},  # Vishal Punna (IND -> USA)
    "R673": {"ioc": "SYR"},  # Romain Radwan (FRA tour / SYR Davis Cup)
}

# Verified nationality-switch & dual-representation history strings keyed by canonical `atp_id`.
COUNTRY_SWITCH_HISTORY: dict[str, str] = {
    "O207": "ALG (2002-2013), MAR (2014-2022)",
    "A006": "HAI (1983-2002), USA (2006-2012)",
    "R628": "FRA (2003-2014), AND (2015+)",
    "K964": "AUS (2005-2013), GBR (2013-2022)",
    "R704": "IND, HKG",
    "W272": "RSA, NZL",
    "GB61": "ITA, CRO",
    "SF48": "HAI, USA",
    "B0D6": "CAN, MAR",
    "TC00": "SYR, EGY",
    "C995": "ROU, CYP",
    "K479": "BUL, HKG",
    "T310": "YUG, SCG, MNE, SRB",
    "BD45": "PUR, USA",
    "M690": "UZB, UKR",
    "ME73": "GBR, BAR",
    "W536": "HKG, CHN",
    "AG30": "USA (tour), KSA (DC)",
    "B0PD": "ITA, IRL",
    "M0FV": "ESP, ESA",
    "N246": "USA, HKG",
    "P592": "IND, USA",
    "R673": "FRA (tour), SYR (DC)",
}

# Verified tournament-level `indoor` overrides keyed by canonical `tourney_id`.
INDOOR_TOURNEY_OVERRIDES: dict[str, str] = {
    "2003-481": "I",  # Copenhagen 2003: 1-row 'O' typo among 30 'I' rows in TML
    "2000-D039": "O",  # Davis Cup G2 QF: IRL vs CRO (Fitzwilliam LTC, Dublin, outdoor)
    "2000-D061": "I",  # Davis Cup WG R1: SVK vs AUT (Bratislava, indoor)
    "2000-D073": "I",  # Davis Cup WG R1: GER vs NED (Leipzig, indoor)
    "2002-D065": "I",  # Davis Cup WG PO: FIN vs NED (Turku, indoor)
    "2009-D009": "I",  # Davis Cup WG QF: CZE vs ARG (Ostrava, indoor)
    "2009-D061": "I",  # Davis Cup G2 R3: FIN vs CYP (Salo, indoor)
    "2014-D069": "I",  # Davis Cup G2 R1: DEN vs CYP (Copenhagen, indoor)
}

# Verified tournament-level `surface` overrides keyed by canonical `tourney_id`.
# All 9 Davis Cup surface disagreements verified against ATP Tour / ITF records.
SURFACE_TOURNEY_OVERRIDES: dict[str, str] = {
    "2000-D039": "Grass",  # IRL vs CRO (ATP official Grass; Wikipedia Carpet)
    "2000-D061": "Hard",  # SVK vs AUT (Sackmann)
    "2000-D073": "Carpet",  # GER vs NED (Sackmann; ATP legacy tag Clay)
    "2002-D065": "Carpet",  # FIN vs NED (Sackmann)
    "2009-D009": "Hard",  # CZE vs ARG (TML; ITF banned Carpet in 2009)
    "2009-D061": "Hard",  # FIN vs CYP (TML; ATP H2H confirmed indoor Hard)
    "2014-D069": "Hard",  # DEN vs CYP (TML; Copenhagen indoor Hard)
    "2025-M-DC-2025-QLS-M-AUT-FIN-01": "Clay",  # AUT vs FIN (Sackmann)
    "2025-M-DC-2025-WG2-PO-CYP-THA-01": "Clay",  # CYP vs THA (Sackmann)
}

# Verified tournament-level `tourney_date` overrides keyed by canonical `tourney_id`.
TOURNEY_DATE_OVERRIDES: dict[str, str] = {
    "2021-9512": "20210524",  # Belgrade Open: Mon tournament week (main draw Sun May 23; TML May 20 wrong)
    "2025-7696": "20251217",  # Next Gen ATP Finals: ran Dec 17-21 (TML Dec 22 was day after final)
}

# Verified tournament-level overrides where Sackmann `minutes` take precedence over TML.
# TML hardcoded one constant placeholder value per edition across all 12 World Team Cup years.
MINUTES_PREFER_SACKMANN_TOURNEYS: frozenset[str] = frozenset(
    f"{year}-615" for year in range(2001, 2013)
)

# Verified tournament-level overrides where TML `age` takes precedence over Sackmann.
# Sackmann was off by +1.0 year on every player in 2007 Vina del Mar.
AGE_PREFER_TML_TOURNEYS: frozenset[str] = frozenset({"2007-8996"})

# Verified player-level overrides where TML match `age` takes precedence over Sackmann
# (e.g. Sackmann duplicate ID leaked a wrong birth year onto Davis Cup match rows).
AGE_PREFER_TML_PLAYERS: frozenset[str] = frozenset({"V0DP"})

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
# Verified against ATP Tour / Grand Slam match reports (see `docs/conflict_resolution_log.md`).
MATCH_FIELD_OVERRIDES: dict[tuple[str, str, str], dict[str, object]] = {
    # Seed (1 match in 26 yrs): 2020 RG Final — Djokovic was #1 seed, Nadal #2 (TML right)
    ("2020-520", "N409", "D643"): {"winner_seed": 2, "loser_seed": 1},
    # Entry (1 real conflict): 2019 RG — Vatutin entered as Qualifier (Sackmann right)
    ("2019-520", "MW02", "V717"): {"loser_entry": "Q"},
    # Age leak from Sackmann's 2023 RG brother attribution (Eduardo 26.2 -> Emilio 21.5)
    ("2023-520", "CF59", "N0AM"): {"loser_age": 21.5},
    # Verified match durations (11 single matches >= 30 min diff; Sackmann 6, TML 5)
    ("2007-352", "S424", "D643"): {"minutes": 69},  # Santoro def. Djokovic (TML)
    ("2008-329", "S636", "Y061"): {"minutes": 183},  # Schuettler def. Youzhny (TML)
    ("2016-315", "K336", "MA30"): {"minutes": 176},  # Karlovic def. Muller (Sackmann)
    ("2017-308", "CH27", "K966"): {"minutes": 98},  # Chung def. Klizan (TML; Sack 987 typo)
    ("2018-338", "MM58", "DH58"): {"minutes": 133},  # Medvedev def. de Minaur (Sackmann)
    ("2018-451", "MC65", "RE44"): {"minutes": 60},  # Monfils def. Rublev (Sackmann)
    ("2018-6967", "SU55", "I305"): {"minutes": 124},  # Shapovalov def. Ivashka (TML; rain delay)
    ("2019-403", "TD51", "GB88"): {"minutes": 130},  # Tiafoe def. Goffin (TML)
    ("2025-560", "AG37", "Z355"): {"minutes": 228},  # Auger-Aliassime def. Zverev (Sackmann)
    ("2025-560", "C0E9", "B0CD"): {"minutes": 272},  # Cobolli def. Brooksby (Sackmann)
    ("2025-560", "DH50", "S0H2"): {"minutes": 86},  # Davidovich Fokina def. Shevchenko (Sackmann)
}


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
