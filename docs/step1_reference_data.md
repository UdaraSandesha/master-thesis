# Step 1: Reference games from individual tournaments

Built on 1–2 December 2026 (`reference_pipeline.py`, tables `ref_issues`, `ref_games`, `ref_duplicates`).

## In short

* **Source.** All 754 weekly issues that have a PGN file on the TWIC site (920–1673, June 2012 to November
  2026) were downloaded; none is missing. Older issues are not on the site (see below).
* **Games.** The files hold 3,666,248 games. 24,415 of them are copies of a game already in another issue
  and are left out, which leaves **3,641,833 games** in `ref_games`.
* **Reference set** (`classical_individual`: individual events, classical time, over the board):
  **1,457,494 games**. In 95.2% of them both players are rated, in 99.1% both have a FIDE id, and
  176,055 (12.1%) have both players rated 2400 or more.
* **Online games** are 39% of all games, and more than half of every year's games since 2020. They are kept
  in the table but are not in the reference set.
* **Before each Olympiad** (reference games with both players rated): none before 2010, 31,224 before
  2012, 204,789 before 2014, and 1,368,983 before 2026.
* **The Olympiad games themselves.** 50,680 of the 50,690 Olympiad games of 2012–2026 in our database were
  found in the weekly issues and are flagged with their stable key. The other 10 have a copy whose player
  names are spelled differently. Olympiad games are team games, so none of them is in the reference set.
* **`events.start_date`** is filled for all 16 events and equals the earliest date of the round-1 games.
  Nothing needed fixing.
* **Main uncertainty.** Before 2026 almost no game has a `TimeControl` tag. Whether an event is classical is
  therefore decided from its name and its schedule. Checks by hand found rapid and blitz events with neutral
  names, and new rules now remove them (42,273 games, 2.8% of the first version). Rapid games that are still
  left are probably about 1% of the reference set or less. This cannot be ruled out completely.

## Words used in this note

| Term | Meaning |
|---|---|
| Ply, half-move | One move by one player. "Move 15" in chess counting is two plies: White's 15th and Black's 15th. 40 plies = the first 20 moves of each player. |
| SAN | The usual written form of a move, for example `Nf3` (knight to the square f3) or `exd5` (pawn on e takes on d5). `+` marks a check. |
| Opening | The first 10–20 moves. Players choose them from well-studied lines, and some lines are known to lead to quieter, more drawish positions than others. |
| ECO code | A standard label for the opening (A00–E99), for example `C95` for one line of the Spanish opening. |
| Rating (Elo) | A number that measures playing strength. A difference of 100 points means the stronger player is expected to score about 64%. 2400 is roughly the level of an International Master; most Olympiad top boards are above 2600. 0 or missing means the player is unrated. |
| FIDE id | The player's number in the World Chess Federation's rating list. It identifies a player even when the name is spelled differently. |
| Classical, rapid, blitz | How much thinking time each player has. FIDE's limits, for a game of 60 moves: **classical** 60 minutes or more per player, **rapid** more than 10 and less than 60 minutes, **blitz** 10 minutes or less. Olympiad games are classical (90 minutes + 30 seconds per move). Only classical games are comparable with the Olympiad. |
| Online | Played on a server such as chess.com or lichess, not over a board. |
| Simul (simultaneous exhibition) | One strong player against many opponents at once. |
| Blindfold | A player plays without seeing the board. |
| Chess960 / Freestyle | A variant in which the pieces start on shuffled squares, so normal opening knowledge does not apply. |
| Team event | Players score points for a team: the Olympiad, national team championships (TWIC writes them `TCh-XXX`), club leagues such as the German Bundesliga, the European Club Cup. In an **individual** event each player plays for themselves. |
| TWIC issue | The Week in Chess publishes the games of the past week's tournaments every Monday, as one numbered issue. |

## What was built

`reference_pipeline.py` has three commands:

```bash
python reference_pipeline.py download   # issue list + ZIPs into data/raw/twic_weekly, manifest in data/raw/manifest_twic_weekly.json
python reference_pipeline.py load       # builds ref_issues, ref_games and ref_duplicates, then prints the report
python reference_pipeline.py report     # the coverage tables (--markdown for Markdown)
```

* **Raw files.** One ZIP per issue in `data/raw/twic_weekly/`, plus `issue_index.json` (issue number,
  date and listed game count of every issue, from the TWIC archive pages). Out of git. The manifest
  `data/raw/manifest_twic_weekly.json` (in git) records the issue, date, URL, size, SHA-256 and fetch time of
  every file, and the issues that could not be downloaded.
* **`ref_games`**, one row per game after copies are removed. Besides the columns asked for (date and issue,
  event, site and round, both players' names, FIDE ids and ratings, result, ECO, number of plies, the first
  40 plies as SAN, the full PGN) it keeps the titles, team names, the raw `TimeControl` and `EventType`
  tags, the start position of non-standard games, the event classification and the link to the Olympiad
  database.
* **The reference set for steps 2 and 4** is `WHERE classical_individual`: individual events, classical time,
  over the board, no simuls, no blindfold, standard chess. Olympiad games are team games and therefore never
  in it; they are also marked one by one (`is_olympiad`).
* **Keys.** `ref_game_id` changes on every load. Outside the database, a game is identified by `issue` and
  `game_no` (its position in that issue's file).
* **Rebuild.** `load` always refills the three tables from the raw files and the Olympiad tables. This takes
  about 7 minutes on six processes, and the report takes one more. `load --rebuild` also drops and recreates
  the tables, which is needed after a schema change. The Olympiad pipeline's `load --rebuild` does not touch
  them, and they have no foreign keys to its tables. `ref_games` takes 5.3 GB, most of it the PGN text; a
  full scan takes about 10 seconds.
* **Tests.** `tests/test_reference.py`: 31 tests, one of which needs a database. They use small hand-made
  fixtures, with one or more tests for each parser, classifier and join. With the 25 existing tests, all 56
  pass.

## Source, and what it does not cover

TWIC offers a PGN download for **issues 920 (25 June 2012) to 1673 (30 November 2026)**, at
`https://theweekinchess.com/zips/twic{n}g.zip`. The archive pages list issues 1–1673 with their dates, but
issues 1–919 have no PGN file on the site, only the news pages. Issue 1581 is missing from the archive table,
but its file exists and is loaded.

All 754 files were downloaded: 962 MB, about 2.5 hours with the 2-second pause between requests. TWIC
accepts scripted requests that send the pipeline's browser-like User-Agent. It refuses the default Python
one with HTTP 406, so no manual download was needed. 95 issues (933–1650) have some lines in the Windows-1252
encoding instead of UTF-8, 4,605 lines in all. They are decoded line by line and counted in
`ref_issues.cp1252_lines`.

Older issues survive in part as Wayback Machine copies of the old chesscenter.com site (about issues 269–760,
January 2000 to mid-2009; nothing found for mid-2009 to June 2012). On your decision, only the TWIC site is
used. As a result:

* **2010 Olympiad: no reference games before it.** Opening statistics and head-to-head records for 2010
  games can only come from later games (which steps 2 and 4 must not use) or from older issues added by hand.
* **2012 Olympiad: about two months before it** (issues 920–929).
* From the 2014 Olympiad on, at least 2 years of earlier games are available, growing to 14 years in 2026.

Older issues can be added by hand at any time: put `twic{n}g.zip` or `twic{n}.pgn` into
`data/raw/twic_weekly/`, run `download` (or just `load`; `download` also records the file in the manifest as
`manual`), then `load`.

## Classification of events

An event is (Event, Site, EventDate) as written in the file; all its games get the same class. The rule that
decided is stored in `class_rule`, for example `time:timecontrol team:team-tags flags:online`.

**Time class**, first rule that applies:

1. A variant (a Chess960/Freestyle/9LX name, or most games start from a set-up position) → `other`. So are
   games between chess engines (`Computer Match`, `TCEC`, `AlphaZero`; rule `name:computer`).
2. The name says blitz (`blitz`, `bullet`, `lightning`, `armageddon`, `speed`, and TWIC's short form `Bl`)
   → `blitz`.
3. The name says rapid (`rapid`, `quick`, `active`, Spanish `activo`, `rpd`, `schnell`, `fast`) → `rapid`.
4. The `TimeControl` tag, majority of the event's games. Minutes per player for 60 moves = base time +
   60 × increment: ≤ 10 blitz, < 60 rapid, ≥ 60 classical, a day or more `other` (correspondence).
   The tags come in many forms: `300` and `180` are seconds, `90+30` and `15+5` are minutes plus seconds,
   `40/5400+30:1800+30` is the PGN standard in seconds, `120'/40m + 30'/end, 30"/move` is free text. A plain
   base number above 150 is read as seconds, else minutes; for online events, 30 or more is read as seconds
   (bullet `60+1`).
5. The `EventType` tag (`swiss (rapid)`, `blitz`) → that class.
6. **The schedule**: rounds per calendar day, that is the number of rounds divided by the days from the first
   to the last game date. A classical game can last 4–5 hours, so a classical event plays one or two rounds
   a day, and rarely three on a weekend day. 3 or more rounds a day on average → `rapid`, 10 or more →
   `blitz`. The rule needs game dates and at least 3 rounds. It uses only the dates and round numbers, never
   the results or the length of the games.
7. A tiebreak or play-off in the name (`TB`, `tie-break`, `playoff`) → `rapid`.
8. Online without any of the above → `other`.
9. Otherwise → `classical` (rule `default`).

The name comes before the tag because a broadcast sometimes carries a default time control that does not fit
the event; an explicit "Blitz" in the name is the more reliable statement.

**Why the schedule rule is needed.** The `TimeControl` tag is missing from almost every game in the 2012–2025
issues and from about 80% of the 2026 games. In 2012–2025 the time class therefore comes from the name, and an event whose name says
nothing was `classical` by default. Reading the largest events showed rapid and blitz events with neutral
names in the reference set: the Adolf Anderssen Memorial and the Jana Macieja Memorial (9–11 rounds in one
day), the Bucharest Grand Prix, the Lindores Abbey Tal Memorial (18 rounds in a day), the FIDE World Blitz Team
Championship. The schedule finds them without a list of names.

**Tiebreak games, game by game.** Knock-out events (the World Cup, the knock-out Women's World Championships,
play-offs of national championships) play two classical games per round, on two days, and then a tiebreak
of rapid and blitz games, all on one day and under the same event name. Two classical games between the same
players on the same day do not happen, so every game in an event classed classical whose two players meet
more than once that day (in either colour) becomes `rapid`, and `game:rematch` is added to `class_rule`.
This is the one place where a game can have another class than its event. Like the schedule, it uses only the
date and the pairing.

The EventType rule (5) and the simul and blindfold flags from EventType need the tag on most of the event's
games. A single game tagged `tourn (corr)` had made all 1,301 games of the 2016 European Club Cup
correspondence games.

**Team or individual**, first rule that applies: the `EventType` tag starts with `team` (or is `schev`); most
games carry `WhiteTeam`/`BlackTeam` tags; the name contains a team word (`Olympiad`, `TCh`, `Team`, `League`,
`Liga`, `Bundesliga`, `Interclub`, `Club Cup`, `ECC`, `Mitropa`, `4NCL`, `Top 12`, `Extraliga`,
`Ekstraliga`, `Superliga`, `Elitserien`, `Meesterklasse`, `GCL`, `Nations Cup`, `Scheveningen`), unless it also
says `Individual`. Otherwise individual.

**Flags.** Online: the site ends in `INT` (TWIC's mark for internet games: `chess.com INT`, `lichess.org INT`)
or the name or site mentions chess.com, lichess, Titled Tuesday, the `3-0 Thu` series, bullet, Banter, the
Champions Chess Tour, the PRO Chess League, esports, online, internet or hybrid (played on computers from
local venues). Simul: `simul` in the name. Blindfold:
`blind` in the name. Variant: as above, or the single game has a `FEN`/`SetUp` tag.

**Games by class**, after copies are removed:

| Class | Over the board | Online | Events |
|---|---:|---:|---:|
| individual classical | 1,458,003 | 4 | 11,607 |
| team classical | 469,414 | 0 | 2,192 |
| individual rapid | 142,627 | 49,739 | 2,249 |
| individual blitz | 100,994 | 1,282,177 | 1,698 |
| team rapid | 22,378 | 30,641 | 376 |
| team blitz | 12,113 | 3,053 | 97 |
| individual other | 4,812 | 39,506 | 410 |
| team other | 50 | 26,322 | 145 |
| **all** | **2,210,391** | **1,431,442** | |

Flags: 113 games in simuls, 594 blindfold, 6,844 variants or set-up positions. The reference set is the
individual classical games over the board without these flags: 1,457,494. An event appears in two rows when
some of its games are tiebreak games (see the rematch rule).

**Rule that set the time class**

| Rule | Class | Games | Events |
|---|---|---:|---:|
| default | classical | 1,904,577 | 13,679 |
| schedule | blitz | 1,160,724 | 794 |
| name:blitz | blitz | 187,798 | 918 |
| name:rapid | rapid | 133,931 | 961 |
| schedule | rapid | 97,377 | 930 |
| online:unknown | other | 57,966 | 405 |
| timecontrol | blitz | 46,797 | 60 |
| timecontrol | classical | 22,844 | 120 |
| rematch (per game) | rapid | 8,932 | 511 |
| variant | other | 6,815 | 105 |
| name:computer | other | 5,819 | 43 |
| eventtype | rapid | 3,564 | 27 |
| eventtype | blitz | 3,018 | 23 |
| name:tiebreak | rapid | 1,072 | 187 |
| timecontrol | rapid | 509 | 9 |
| eventtype | other | 90 | 2 |

Most online events are classed by their schedule: Titled Tuesday and similar events play 11 rounds in a
day. The `TimeControl` tag decides fewer than 2% of the games, because it is almost never present before 2026.

**Rule that set team or individual**

| Rule | Team | Games | Events |
|---|---|---:|---:|
| default | no | 3,077,862 | 15,673 |
| team tags (`WhiteTeam`/`BlackTeam` on most games) | yes | 384,708 | 1,738 |
| EventType tag | yes | 168,500 | 887 |
| name | yes | 10,763 | 107 |

**Checks by hand**

* All of the 100 largest events in the reference set are classical opens and championships: the
  European Individual Championships, the Reykjavik Open, the Gibraltar Masters, the Chigorin Memorial, the
  Politiken Cup/Xtracon Open, the Floripa Open, the Turkish Cup, the American Continental and others.
* All of the 45 largest over-the-board events that the schedule rule moved out are rapid or blitz events:
  the Anderssen and Macieja Memorials, the Bucharest Grand Prix, the Lindores Abbey Tal Memorial, Spanish
  and Polish rapid circuits, the Paul Keres Memorial and others. Only one of the 630 such events spans four
  days or more, and it is a 12-game match.
* The engine rule catches two over-the-board events (AlphaZero against Stockfish, 210 games). The other
  engine events (TCEC, CCC) are online and were already excluded.
* The rematch rule catches 8,932 games in 511 events. The largest are the World Cups (176–269 games each),
  the Corsican Circuit final (a rapid knock-out) and the Women's World Cup.
* Compared with the first full load, the rules added after these checks moved 42,273 games out of the
  reference set (1,499,767 → 1,457,494).

## Copies of the same game

The same game often appears in two or more issues: late reports, corrected scores, a tournament published
round by round and then again complete. Two games are copies when they are on the same day (the game date,
else the event date), between the same players with the same colours (the same FIDE id where both copies
have one, otherwise the same surname), in the same round, and

* **exact:** the moves are the same; or
* **prefix:** the first min(n, 40) plies agree and both have at least 20 (a shorter or slightly different
  copy of the same game); or
* **no moves:** neither copy has moves (forfeits) and event and result agree; or
* **result only:** one copy has no moves, because an issue published only the results and a later one the
  games, and event and result agree. The copy with the moves is kept.

"The same round" allows for how the `Round` tag is written: `1,8` is `1.8`, and `3` (round only) fits
`3.12` (round 3, board 12). Two games with different round labels are normally different games: two games of
a match on one day, the tiebreak games of a knock-out round. One exception, found when checking the first
full load, is a **relabelled copy** (`exact_relabelled`). A later issue sometimes repeats a game under another
round or board label: in the 2013 World Cup, `1.2` in one issue and `2.7` in the next. Such games count as
copies when they come from different issues, have exactly the same moves, and are at least 20 plies long.
Within one issue, games with different labels are always kept apart, because online matches repeat quick
draws and forfeits under different game numbers.

The copy kept is the one with the most moves, then the most filled fields (FIDE ids, ratings, ECO, time
control, date), then the latest issue (corrections come later). `n_copies` and `first_issue` record the
others, and `ref_duplicates` lists every copy left out and the rule.

| Rule | Copies left out |
|---|---:|
| exact | 22,087 |
| exact_relabelled | 1,476 |
| prefix | 554 |
| result_only | 251 |
| no_moves | 47 |
| **total** | **24,415** (0.67% of the 3,666,248 games in the files) |

24,076 of the games kept have at least one copy (`n_copies` > 1). Copies are common in the 2012–2015
issues (2.6–4.5% of each year's games) and rare from 2016 on (0.04–0.7%).

**Checks by hand.** 26 copies were drawn at random and compared with the game kept: 14 from all rules, 6
relabelled and 6 prefix copies. Every one is the same game. The first full load missed two kinds of copies,
which the rules above now cover:

* round labels written differently or changed in a later issue (`1` and `1.3`, `1,8` and `1.8`, `1.2` and
  `2.7`), about 2,300 pairs;
* results published before the games (267 pairs). This one turned up through the rematch rule: it looked
  like the same players meeting twice on one day.

**Not found:**

* copies with different dates (a wrong date in one issue);
* copies in which neither player's FIDE id is given on both sides and the surnames are spelled
  differently (`Khusenkhojaev` and `Khuseinkhodzhaev`);
* copies whose moves differ before ply 20.

How many remain is not known. The checks found no other pattern.

## The Olympiad games in the weekly issues

A weekly-issue game is marked `is_olympiad` and given the stable key (year, section, round, table, board) of
the same game in our database when its event name contains "Olympiad", its date falls within 16 days of an
Olympiad's start, the round is the same, both players are the same (FIDE ids, or names agreeing at least half,
using `name_tokens`/`name_score` from the pipeline) and the first 40 plies agree.

| Olympiad | Open: in database | Open: flagged | Women: in database | Women: flagged |
|---|---:|---:|---:|---:|
| 2010 | 3,240 | 0 | 2,506 | 0 |
| 2012 | 3,422 | 3,418 | 2,722 | 2,720 |
| 2014 | 3,776 | 3,774 | 2,927 | 2,927 |
| 2016 | 3,713 | 3,713 | 2,928 | 2,928 |
| 2018 | 4,036 | 4,036 | 3,240 | 3,240 |
| 2022 | 4,070 | 4,070 | 3,467 | 3,467 |
| 2024 | 4,064 | 4,064 | 3,680 | 3,680 |
| 2026 | 4,513 | 4,513 | 4,132 | 4,130 |

The 2010 games are not in any issue on the site. Each of the 10 games of 2012–2026 that are not flagged has
a weekly copy, but the two sources disagree on a name:

* One player's name is spelled differently, and that player has no FIDE id in one of the sources. Examples:
  `Khusenkhojaev, Muhammad` and `Khuseinkhodzhaev,M`; `Kahn, Tito` and `Khan,Mohammed`, with the same
  FIDE id 15600084.
* In two games of the 2026 Women's section (rounds 4 and 5) the two sources name different players: the
  weekly issue has `Yanga-Esso, Myriam` (FIDE 30601207) where our database has `Callot, Agatha` (30601088).

These are team games and never in the reference set, so the only effect is that `is_olympiad` is false for
their weekly copies.

**Other events with "Olympiad" in the name** are not FIDE Olympiads:

* the World Youth U16 Olympiads (8,689 games);
* the IBCA Olympiads for blind and visually impaired players (1,013 games);
* the Deaf Olympiad;
* national team selections;
* Olympic Esports (online);
* the Ilmar Raud "Olympic" open in Estonia.

All except the last two are team events, so they are outside the reference set anyway.

**A clue for an open issue in `docs/changes.md`.** The 2012 Women's file holds Debowska v Stojanovic in round
10 twice: ½-½ at table 62 and 1-0 at table 61. Weekly issue 931 has the same two games, and their moves are
different (a Sicilian and a King's Indian). So they are not one game with two results but two games, and the
1-0 game at table 61 probably carries the wrong player names. Nothing was changed.

**Olympiad start dates.** `events.start_date` is filled for all 16 events, and for each it equals the earliest
`Date` tag of the round-1 games. No change was needed. "Before the Olympiad" in steps 2 and 4 means
`COALESCE(date, event_date) < events.start_date`.

## Coverage

By the year of the game (the game date, else the event's start date). "Rated" means both players have a
rating, "FIDE ids" means both have a FIDE id, and "≥ 2400" means both are rated 2400 or more.

| Year | Games | Online | Rated | FIDE ids | Reference set | Rated | FIDE ids | ≥ 2400 | ≥ 2400 share |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| before 2012 | 62 | 0.0% | 93.5% | 100.0% | 61 | 93.4% | 100.0% | 0 | 0.0% |
| 2012 | 88,739 | 0.4% | 90.8% | 96.8% | 65,593 | 90.7% | 97.3% | 7,734 | 11.8% |
| 2013 | 136,744 | 0.3% | 91.7% | 97.6% | 103,130 | 90.5% | 97.4% | 13,639 | 13.2% |
| 2014 | 137,137 | 0.3% | 93.1% | 98.7% | 94,566 | 93.3% | 98.9% | 13,276 | 14.0% |
| 2015 | 138,545 | 0.5% | 94.3% | 98.6% | 98,984 | 93.7% | 98.4% | 14,253 | 14.4% |
| 2016 | 153,339 | 0.7% | 96.1% | 99.2% | 100,809 | 96.2% | 99.3% | 13,114 | 13.0% |
| 2017 | 172,611 | 2.5% | 95.8% | 99.1% | 112,075 | 95.5% | 99.3% | 15,088 | 13.5% |
| 2018 | 185,627 | 2.7% | 95.9% | 98.9% | 115,001 | 96.7% | 99.5% | 14,088 | 12.3% |
| 2019 | 187,287 | 3.0% | 96.4% | 99.5% | 123,907 | 96.1% | 99.6% | 15,344 | 12.4% |
| 2020 | 222,041 | 73.9% | 93.6% | 97.0% | 39,695 | 97.1% | 99.3% | 5,011 | 12.6% |
| 2021 | 303,234 | 67.5% | 90.8% | 94.8% | 59,219 | 96.4% | 99.4% | 9,169 | 15.5% |
| 2022 | 323,685 | 53.2% | 96.0% | 98.5% | 91,504 | 95.7% | 99.2% | 10,834 | 11.8% |
| 2023 | 389,437 | 54.2% | 97.6% | 99.5% | 113,250 | 95.4% | 99.3% | 12,209 | 10.8% |
| 2024 | 467,639 | 59.7% | 97.3% | 99.6% | 121,132 | 94.9% | 99.3% | 11,064 | 9.1% |
| 2025 | 384,047 | 51.2% | 98.2% | 99.7% | 117,368 | 97.2% | 99.7% | 12,139 | 10.3% |
| 2026 | 351,639 | 52.9% | 97.4% | 99.6% | 101,182 | 98.0% | 99.8% | 9,092 | 9.0% |
| no date | 20 | 0.0% | 100.0% | 95.0% | 18 | 100.0% | 94.4% | 1 | 5.6% |
| **all** | **3,641,833** | **39.3%** | **95.7%** | **98.6%** | **1,457,494** | **95.2%** | **99.1%** | **176,055** | **12.1%** |

The "before 2012" row holds old games printed in the 2012 issues (one each from 1988 and 2005, the rest
from 2010–2011). The instructions expected FIDE ids to be missing in early issues. They are not, because
the downloadable issues begin in 2012, when TWIC already printed FIDE ids. The 2020 and 2021 reference sets
are small because over-the-board chess largely stopped during the pandemic. 5,752 reference games have no
moves (forfeits and games published as results only); they matter for head-to-head records but not for
opening statistics.

**Reference games available before each Olympiad** (both players rated, played before `events.start_date`):

| Olympiad | Start | Games before | of which both ≥ 2400 |
|---|---|---:|---:|
| 2010 | 21 Sep 2010 | 1 | 0 |
| 2012 | 28 Aug 2012 | 31,224 | 3,725 |
| 2014 | 2 Aug 2014 | 204,789 | 29,903 |
| 2016 | 2 Sep 2016 | 404,474 | 58,939 |
| 2018 | 24 Sep 2018 | 624,100 | 88,379 |
| 2022 | 29 Jul 2022 | 909,531 | 127,016 |
| 2024 | 11 Sep 2024 | 1,140,760 | 151,836 |
| 2026 | 16 Sep 2026 | 1,368,983 | 174,527 |

## What is uncertain

1. **Rapid games left in the reference set.** The time class of most events rests on the name and the
   schedule, and three groups remain unclear:
   * 174 events (14,115 games, 1.0% of the reference set) play between 2 and 3 rounds a day on average.
     Most are classical weekend opens, but some may use a rapid time control. The Swedish weekend opens
     with 8 rounds in 3 days are an example.
   * 210 events (1,497 games) have no dates or fewer than 3 rounds, so the schedule cannot be read.
   * A rapid event with at most 2 rounds a day and a neutral name is not found. The individual events of the
     2023 Asian Games (rapid, 9 rounds in 4 days) are an example.

   Three events at exactly 3.0 rounds a day are classed rapid but may be classical: the exe Slovakia Open
   2022, the ChessOrg Open 2014 and the Buturina Memorial 2022.
2. **Team events without team tags.** A team event without team tags and with a neutral name counts as
   individual, for example friendly matches between countries. This was not measured; most team events carry
   the tags.
3. **Copies not found.** See above. Their number is not known.
4. **What TWIC covers.** The issues are not a random sample of all chess. They hold the events that
   organisers send in or broadcast, so strong events are overrepresented and many national and local
   events are missing. This matters if the reference set is used to describe "typical" behaviour.
5. **Engine games** are found by their names only.
6. **Disagreements between the sources about who played.** These are listed above for the 10 Olympiad games
   that are not flagged. Head-to-head records in step 4 will meet the same problem for players without FIDE
   ids (0.9% of reference games lack an id on at least one side).

## Decisions made

1. **Source: the TWIC site only** (your decision). The reference games start in June 2012: there are none
   before the 2010 Olympiad and only two months' worth before the 2012 Olympiad. Older issues can be added by hand.
2. **All games are kept**, not only the classical ones. The classes and flags are columns, and the
   reference set is a filter (`classical_individual`). The rapid, blitz and online games stay available for
   the team-versus-individual comparison and the NLP project.
3. **Time classes follow FIDE's limits.** The limits apply to the base time plus 60 × the increment, with a
   rule for tags written without units. The order of the rules is name, tag, EventType, schedule, tiebreak
   name, then default. The schedule thresholds are 3 and 10 rounds per calendar day. Same-day rematches
   become rapid game by game. Engine games are `other`.
4. **The EventType tag needs a majority** of the event's games, like the `TimeControl` tag.
5. **Copies:** the rules above. The copy kept is the one with the most moves, then the most filled fields,
   then the latest issue.
6. **"Before the Olympiad"** means `COALESCE(date, event_date) < events.start_date`. A game with a partial
   date is dated by its event's start date.
7. **Olympiad games are matched by moves as well as players.** The first 40 plies must agree, the players
   must agree by FIDE id or by name, and the round must be the same. A name-only match is never enough.
8. **Encoding:** each line is read as UTF-8 if it can be, else as Windows-1252.
9. **Load performance:** the bulk joins in `load` turn off PostgreSQL's nested-loop joins. With them, one
   join had been planned to rescan the copies once per game (hours instead of seconds). The PGN text stays in
   `ref_games` as the instructions ask. This makes the table 5.3 GB, but scans still take about 10 seconds.
