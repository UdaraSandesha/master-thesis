"""Tests for the reference data from the TWIC weekly issues (reference_pipeline.py). Run with:  pytest -q tests
The database test needs a PostgreSQL DSN in TEST_DATABASE_URL (it is skipped otherwise)."""
import collections
import hashlib
import io
import json
import os
import shutil
import zipfile
from datetime import date, timedelta
from pathlib import Path

import pytest

import olympiad_pipeline as op
import reference_pipeline as rp

FIX = Path(__file__).parent / "fixtures"
WEEKLY = FIX / "twic_weekly"


def weekly_games(name):
    return [op.parse_game(g) for g in op.split_pgn((WEEKLY / name).read_text())]


def rows(name, issue):
    return [rp.ref_row(g, issue, i + 1, None) for i, g in enumerate(weekly_games(name))]


def summary(event, site="", tcs=(), event_types=(), teams=0, setups=0, n=10, rounds=0, first=None, days=1):
    s = rp.EventSummary(event, site, n)
    s.time_controls.update({tc: n for tc in tcs} or {None: n})
    s.event_types.update({et: n for et in event_types} or {None: n})
    s.with_teams, s.with_setup = teams, setups
    s.n_rounds, s.first_date = rounds, first
    s.last_date = first + timedelta(days=days - 1) if first else None
    return s


def zip_bytes(name, text: bytes):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(name, text)
    return buf.getvalue()


# --- issue list and files -----------------------------------------------------------------
def test_parse_issue_index():
    index = rp.parse_issue_index((WEEKLY / "archive_page.html").read_text())
    assert sorted(index) == [269, 920, 1673]                      # header rows and the footer row are skipped
    assert index[1673] == {"date": "2026-11-30", "games": 7580, "zip": "https://theweekinchess.com/zips/twic1673g.zip"}
    assert index[269]["zip"] is None and index[269]["date"] == "2000-01-03"   # issues before 920 have no PGN file


def test_issue_zip_is_checked():
    pgn = (WEEKLY / "twic9002.pgn").read_bytes()
    assert rp.issue_pgn_bytes(zip_bytes("twic9002.pgn", pgn)) == pgn
    with pytest.raises(ValueError):
        rp.issue_pgn_bytes(b"<!DOCTYPE html><html>blocked</html>")
    with pytest.raises(ValueError):
        rp.issue_pgn_bytes(zip_bytes("readme.txt", b"hello"))
    with pytest.raises(ValueError):
        rp.issue_pgn_bytes(zip_bytes("twic1.pgn", b"<html>"))


def test_issue_files_and_manifest(tmp_path):
    folder = tmp_path / rp.WEEKLY_DIR
    folder.mkdir()
    pgn = (WEEKLY / "twic9002.pgn").read_bytes()
    (folder / "twic9001g.zip").write_bytes(zip_bytes("twic9001.pgn", (WEEKLY / "twic9001.pgn").read_bytes()))
    (folder / "twic9002.pgn").write_bytes(pgn)                    # an issue added by hand
    (folder / "twic9002g.zip").write_bytes(zip_bytes("twic9002.pgn", pgn))   # a ZIP wins over a PGN of the same issue
    (folder / "notes.txt").write_text("not an issue")
    assert [(n, f.name) for n, f in rp.issue_files(tmp_path)] == [(9001, "twic9001g.zip"), (9002, "twic9002g.zip")]
    (folder / rp.INDEX_NAME).write_text(json.dumps({"issues": {"9001": {"date": "2024-03-04"}}}))
    path = rp.write_weekly_manifest(tmp_path, downloaded={"twic9001g.zip": ("https://example/twic9001g.zip", "2026-12-01T19:33:33+00:00")},
                                    missing={"9003": "not on the server (HTTP 404)", "9002": "was missing"})
    doc = json.loads(path.read_text())
    a, b = doc["files"]["twic_weekly/twic9001g.zip"], doc["files"]["twic_weekly/twic9002g.zip"]
    assert (a["source"], a["issue"], a["issue_date"], a["url"], a["fetched"]) == (
        "twic", 9001, "2024-03-04", "https://example/twic9001g.zip", "2026-12-01T19:33:33+00:00")
    assert a["sha256"] == hashlib.sha256((folder / "twic9001g.zip").read_bytes()).hexdigest()
    assert a["bytes"] == (folder / "twic9001g.zip").stat().st_size
    assert b["source"] == "manual" and b["url"] is None and b["issue_date"] is None
    assert doc["missing"] == {"9003": "not on the server (HTTP 404)"}   # 9002 is present now
    # A second run keeps what it knew about unchanged files
    doc2 = json.loads(rp.write_weekly_manifest(tmp_path).read_text())
    assert doc2["files"]["twic_weekly/twic9001g.zip"] == a and doc2["missing"] == doc["missing"]


# --- parsing --------------------------------------------------------------------------------
def test_decode_falls_back_per_line():
    assert rp.decode_pgn("Müller".encode()) == ("Müller", 0)
    mixed = "[White \"Müller,J\"]\n".encode() + b'[Black "M\xfcller,K"]\n'   # second line is cp1252
    text, fallback = rp.decode_pgn(mixed)
    assert text == '[White "Müller,J"]\n[Black "Müller,K"]\n' and fallback == 1


def test_ref_row_fields():
    r = rows("twic9001.pgn", 9001)
    g1 = r[0]
    assert (g1["white"], g1["black"], g1["white_fide_id"], g1["black_fide_id"]) == ("Doe,John", "Roe,Richard", 1000001, 1000002)
    assert (g1["white_elo"], g1["black_elo"], g1["result"], g1["white_score"]) == (2650, 2600, "1/2-1/2", 0.5)
    assert (g1["date"], g1["event_date"], g1["eco"], g1["time_control"]) == ("2024-03-01", "2024-03-01", "C95", "90+30")
    # The comment and the side line after 9...Nb8 are not moves of the game
    assert g1["n_plies"] == 34
    first40 = g1["first40"].split()
    assert len(first40) == 34 and first40[:4] == ["e4", "e5", "Nf3", "Nc6"] and first40[17] == "Nb8" and first40[18] == "d4"
    assert g1["pgn"].startswith('[Event "Test Open 2024"]') and "{The Breyer}" in g1["pgn"]
    # Rating 0 means unrated; a missing FIDE id stays empty
    g2 = r[1]
    assert g2["black_elo"] is None and g2["black_fide_id"] is None and g2["white_elo"] == 2600
    # A partial date is not a date
    g3 = r[2]
    assert g3["date"] is None and g3["date_raw"] == "2024.??.??" and g3["white_elo"] is None
    # A game without moves
    assert r[3]["n_plies"] == 0 and r[3]["first40"] == "" and r[3]["result"] == "0-1"
    # A set-up start position
    assert r[7]["setup"] and r[7]["fen"].startswith("rbbknnqr") and not g1["setup"]
    # Check marks do not change the hash of the moves
    assert rp.moves_hash(["e4", "e5", "Qh5", "Ke7", "Qxe5+"]) == rp.moves_hash(["e4", "e5", "Qh5", "Ke7", "Qxe5"])
    assert rp.pgn_date("2024.02.30") is None and rp.pgn_date("2024.2.3") == "2024-02-03"


def test_parse_issue_from_zip(tmp_path):
    f = tmp_path / "twic9001g.zip"
    f.write_bytes(zip_bytes("twic9001.pgn", (WEEKLY / "twic9001.pgn").read_bytes()))
    res = rp.parse_issue((9001, f, None))
    assert res["issue"] == 9001 and len(res["rows"]) == 10 and res["cp1252_lines"] == 0
    assert res["issue_date"] == "2024-03-06"                       # no issue list: the latest game date
    first = dict(zip(rp.LOAD_COLUMNS, res["rows"][0]))
    assert (first["issue"], first["game_no"], first["white"]) == (9001, 1, "Doe,John")


# --- event classes ------------------------------------------------------------------------
@pytest.mark.parametrize("tc, online, minutes, cls", [
    ("300", False, 5, "blitz"),
    ("180", False, 3, "blitz"),
    ("180+2", False, 5, "blitz"),
    ("15+5", False, 20, "rapid"),
    ("600+5", False, 15, "rapid"),
    ("90+30", False, 120, "classical"),
    ("40/5400+30:1800+30", False, 120, "classical"),
    ("40/7200:3600", False, 120, "classical"),
    ("120'/40m + 30'/end, 30\"/move from move 41", False, 150, "classical"),
    ("90 min + 30 sec", False, 120, "classical"),
    ("G/90;+30", False, 120, "classical"),
    ("60+1", True, 2, "blitz"),                                   # online bullet: seconds
    ("1/86400", False, 1440, "other"),                            # correspondence
    ("-", False, None, None),
    ("?", False, None, None),
    ("", False, None, None),
    (None, False, None, None),
])
def test_time_control(tc, online, minutes, cls):
    assert rp.tc_minutes(tc, online) == minutes
    assert rp.time_class_of(rp.tc_minutes(tc, online)) == cls


def test_classify_event():
    c = rp.classify_event(summary("Titled Tue 5th Mar Early", "chess.com INT", tcs=["180"]))
    assert (c.event_type, c.online, c.rule) == ("individual blitz", True, "time:timecontrol team:default flags:online")
    c = rp.classify_event(summary("1st 3-0 Thu 26th Nov 2026", "Internet"))       # no time control tag: still online
    assert c.online and c.time_class == "other" and "online:unknown" in c.rule
    c = rp.classify_event(summary("Bundesliga 2023-24", "Germany GER", tcs=["90+30"]))
    assert (c.event_type, c.rule) == ("team classical", "time:timecontrol team:name")
    c = rp.classify_event(summary("TCh-POL 1st League 2024", "Poland POL"))
    assert c.team_event and c.time_class == "classical" and c.rule == "time:default team:name"
    c = rp.classify_event(summary("Coupe de France 2012", "Bois-Colombes FRA", teams=10))
    assert c.team_event and "team:team-tags" in c.rule
    c = rp.classify_event(summary("Dutch League 2024-25", event_types=["team-tourn"]))
    assert c.team_event and "team:eventtype" in c.rule
    c = rp.classify_event(summary("Turkic Nations Individual Championship 2026", "Ankara TUR"))
    assert not c.team_event                                                        # 'Individual' wins over a team word
    c = rp.classify_event(summary("Sambir Charity Rapid 2024", "Sambir UKR"))
    assert (c.event_type, c.rule) == ("individual rapid", "time:name:rapid team:default")
    c = rp.classify_event(summary("English Blitz Open 2026", "Peterborough ENG", tcs=["90+30"]))
    assert c.time_class == "blitz"                                                 # the name is explicit
    c = rp.classify_event(summary("ch-USA TB 2026", "Saint Louis USA"))
    assert c.time_class == "rapid" and "name:tiebreak" in c.rule
    c = rp.classify_event(summary("Some Open", event_types=["swiss (rapid)"]))
    assert c.time_class == "rapid" and "time:eventtype" in c.rule
    s = summary("32nd ECC Open 2016", "Novi Sad SRB", teams=1301, n=1301)       # one stray tag among 1301 games
    s.event_types = collections.Counter({None: 1300, "tourn (corr)": 1, "simul": 1})
    c = rp.classify_event(s)
    assert (c.event_type, c.simul, c.rule) == ("team classical", False, "time:default team:team-tags")
    c = rp.classify_event(summary("Freestyle Test 2024", "Weissenhaus GER", tcs=["90+30"]))
    assert c.variant and c.time_class == "other" and "time:variant" in c.rule
    c = rp.classify_event(summary("Some Event", setups=8))
    assert c.variant                                                               # most games from a set-up position
    c = rp.classify_event(summary("Kasparov Simul 2024", "Prague CZE"))
    assert c.simul and c.time_class == "classical" and "flags:simul" in c.rule
    c = rp.classify_event(summary("Amber Blindfold 2011", "Monaco MNC"))
    assert c.blindfold
    c = rp.classify_event(summary("65th ch-RUS HL", "Tyumen RUS"))
    assert (c.event_type, c.online, c.simul, c.blindfold, c.variant, c.rule) == (
        "individual classical", False, False, False, False, "time:default team:default")
    c = rp.classify_event(summary("FIDE World Bl Team Pool A", "London ENG", teams=10))    # TWIC's 'Bl' = blitz
    assert c.event_type == "team blitz" and "time:name:blitz" in c.rule
    c = rp.classify_event(summary("Vega de San Mateo Activo", "Vega de San Mateo ESP"))   # Spanish 'activo' = rapid
    assert c.time_class == "rapid"
    assert rp.classify_event(summary("Champ Showdown 9LX Blitz", "Saint Louis USA")).variant
    assert rp.classify_event(summary("European Hybrid Qual 2021", "Riga LAT")).online
    c = rp.classify_event(summary("Computer Match", "London ENG"))                       # engines, not people
    assert c.time_class == "other" and "name:computer" in c.rule


def test_schedule_rule():
    day = date(2025, 8, 2)
    # nine rounds on one day, no other clue: rapid; eighteen: blitz
    c = rp.classify_event(summary("Adolf Anderssen Mem 2025", "Wroclaw POL", rounds=9, first=day))
    assert (c.time_class, c.rule) == ("rapid", "time:schedule team:default")
    assert rp.classify_event(summary("Lindores Abbey Tal Mem", "Riga LAT", rounds=18, first=day)).time_class == "blitz"
    assert rp.classify_event(summary("Paul Keres Memorial", "Tallinn EST", rounds=11, first=day, days=3)).time_class == "rapid"
    # classical schedules: one round a day; 8 rounds in 3 days (a weekend open); too few rounds to tell
    for rounds, days in ((9, 9), (8, 3), (2, 1)):
        c = rp.classify_event(summary("Some Open", rounds=rounds, first=day, days=days))
        assert (c.time_class, c.rule) == ("classical", "time:default team:default"), (rounds, days)
    assert rp.classify_event(summary("Some Open", rounds=9)).time_class == "classical"          # no dates
    # a TimeControl tag says more than the schedule; the schedule says more than 'online'
    assert rp.classify_event(summary("Some Open", tcs=["90+30"], rounds=9, first=day)).time_class == "classical"
    c = rp.classify_event(summary("Titled Tue 5th Mar Early", "chess.com INT", rounds=11, first=day))
    assert (c.time_class, c.online) == ("blitz", True) and "time:schedule" in c.rule
    assert rp.rounds_per_day(9, day, day + timedelta(days=2)) == 3.0
    assert rp.rounds_per_day(2, day, day) is None and rp.rounds_per_day(9, None, None) is None
    assert [rp.major_round(r) for r in ("7.12", "3", "1,8", " 10.2", "?", "", None)] == ["7", "3", "1", "10", None, None, None]


# --- duplicates ---------------------------------------------------------------------------
def dedupe_rows():
    out = []
    for issue, name in ((9001, "twic9001.pgn"), (9002, "twic9002.pgn")):
        for r in rows(name, issue):
            r["id"] = issue * 100 + r["game_no"]
            r["day"] = r["date"] or r["event_date"]
            out.append(r)
    return out


def test_find_duplicates():
    rs = dedupe_rows()
    dups = {d: (k, rule) for d, k, rule in rp.find_duplicates(rs)}
    # The copy in 9002 has other spellings of the names and no ids or ratings: the 9001 copy is kept
    assert dups[900201] == (900101, "exact")
    # A shorter copy (9001, 24 half-moves) of the full game in 9002: the longer one is kept
    assert dups[900102] == (900202, "prefix")
    # A forfeit without moves listed in both issues: the later copy is kept
    assert dups[900104] == (900203, "no_moves")
    # Two games of a match on the same day between the same players, the second a shorter repeat of the first:
    # different rounds, so both stay
    assert 900109 not in dups and 900110 not in dups
    assert len(dups) == 3
    # ... and those two are a same-day rematch (tiebreak-like); the copies left out are not counted
    assert sorted(rp.same_day_rematches(rs, set(dups))) == [900109, 900110]


def test_same_day_rematches():
    a = dict(next(r for r in dedupe_rows() if r["id"] == 900101))
    b = dict(a, id=2, white=a["black"], black=a["white"], white_fide_id=a["black_fide_id"],
             black_fide_id=a["white_fide_id"], round="1.4")                       # colours swapped: still the same pair
    assert sorted(rp.same_day_rematches([a, b])) == [2, 900101]
    assert rp.same_day_rematches([a, b], skip={2}) == []                          # b is a copy that was left out
    assert rp.same_day_rematches([a, dict(b, date=date(2024, 3, 2))]) == []       # another day: a classical match
    assert rp.same_day_rematches([a, dict(b, event="Other Open")]) == []          # another event
    assert rp.same_day_rematches([a, dict(b, date=None), dict(a, id=3, date=None)]) == []   # no date: unknown
    c = dict(a, id=4, black="Someone,Else", black_fide_id=None)
    assert rp.same_day_rematches([a, c]) == []                                    # another opponent (a double round)


def test_duplicates_need_the_same_players_and_day():
    rs = dedupe_rows()
    a = next(r for r in rs if r["id"] == 900101)
    b = dict(a, id=1, issue=9002, white_fide_id=1000099)                 # same moves, another White (by FIDE id)
    c = dict(a, id=2, issue=9002, day="2024-03-02")                       # same moves, another day
    d = dict(a, id=3, issue=9002, white="Doe,Jane", white_fide_id=None)   # same surname, no id: counts as the same
    assert rp.find_duplicates([a, b, c]) == []
    assert rp.find_duplicates([a, d]) == [(3, 900101, "exact")]
    short = dict(a, id=4, issue=9002, n_plies=10, first40=" ".join(a["first40"].split()[:10]), moves_hash="x")
    assert rp.find_duplicates([a, short]) == []                           # too short to call it a copy
    # only the result in an earlier issue, the game in a later one: a copy if event and result agree
    result = dict(a, id=5, issue=9000, n_plies=0, first40="", moves_hash="")
    assert rp.find_duplicates([a, result]) == [(5, 900101, "result_only")]
    assert rp.find_duplicates([a, dict(result, result="0-1")]) == []
    assert rp.player_key("Gukesh,D") == rp.player_key("Gukesh D") == "gukesh"
    assert rp.player_key("van Foreest,Jorden") == "vanforeest" and rp.player_key("Wei Yi") == "wei"


def test_copies_with_other_round_labels():
    assert rp.rounds_compatible("3", "3.12") and rp.rounds_compatible(None, "3.1")
    assert rp.rounds_compatible(rp._round_known("1,8"), rp._round_known("1.8"))
    assert not rp.rounds_compatible("3.1", "3.12") and not rp.rounds_compatible("2", "3")
    a = dict(next(r for r in dedupe_rows() if r["id"] == 900101), round="1.2")
    assert a["n_plies"] >= rp.MIN_PREFIX_PLIES
    # '1' and '1.2' are the same round: the usual rules apply (here a shorter copy)
    short = dict(a, id=1, issue=9002, round="1", n_plies=30, moves_hash="y", first40=" ".join(a["first40"].split()[:30]))
    assert rp.find_duplicates([a, short]) == [(1, 900101, "prefix")]
    # another round or board label in a later issue, same full game: a relabelled copy (the later issue is kept)
    later = dict(a, id=2, issue=9002, round="2.7")
    assert rp.find_duplicates([a, later]) == [(900101, 2, "exact_relabelled")]
    # ... but not within one issue (an online match repeating a draw), and not for a short game
    assert rp.find_duplicates([a, dict(a, id=3, round="1.4")]) == []
    s = dict(a, round="1.2", n_plies=12, moves_hash="z", first40=" ".join(a["first40"].split()[:12]))
    assert rp.find_duplicates([s, dict(s, id=4, issue=9002, round="2.7")]) == []
    # a shorter copy under another label is not enough: only identical games are relabelled copies
    assert rp.find_duplicates([a, dict(short, round="2.7")]) == []


# --- Olympiad games -----------------------------------------------------------------------
def olympiad_records():
    """The four games of Panama v USA (2024 Open, round 1, table 1) as the Olympiad database holds them."""
    out = []
    for b, g in enumerate(op.parse_file(FIX / "twic" / "olym24.pgn"), 1):
        h = g.headers
        out.append({"year": 2024, "section": "open", "start_date": date(2024, 9, 11), "round": 1, "match_no": 1,
                    "board": b, "white": h["White"], "black": h["Black"], "white_fide_id": op._fide(h["WhiteFideId"]),
                    "black_fide_id": op._fide(h["BlackFideId"]), "n_plies": len(g.plies),
                    "first40": " ".join(p.san for p in g.plies[:40])})
    return out


def weekly_copy(o, **change):
    """A weekly-issue copy of an Olympiad game: TWIC weekly spelling of names, Round 'r.table', no board."""
    r = {"id": o["board"], "day": date(2024, 9, 11), "round": "1.1", "white": o["white"].replace(", ", ","),
         "black": o["black"].replace(", ", ","), "white_fide_id": o["white_fide_id"], "black_fide_id": o["black_fide_id"],
         "first40": o["first40"], "n_plies": o["n_plies"]}
    r.update(change)
    return r


def test_match_olympiad():
    olys = olympiad_records()
    refs = [weekly_copy(o) for o in olys]
    assert rp.match_olympiad(refs, olys) == {b: (2024, "open", 1, 1, b) for b in (1, 2, 3, 4)}
    o = olys[0]
    moves = o["first40"].split()
    other_moves = " ".join(moves[:10] + ["h4"] + moves[11:])
    misses = [
        weekly_copy(o, id=11, first40=other_moves),                                     # the moves differ
        weekly_copy(o, id=12, round="2.1"),                                              # another round
        weekly_copy(o, id=13, day=date(2024, 10, 30)),                                   # after the Olympiad
        weekly_copy(o, id=14, white_fide_id=None, black_fide_id=None, white="Somebody,E"),  # other player, no ids
    ]
    assert rp.match_olympiad(misses, olys) == {}
    # Without FIDE ids the names decide; with a broadcast that stopped early, the moves that exist must agree
    no_ids = weekly_copy(o, id=15, white_fide_id=None, black_fide_id=None, n_plies=12,
                         first40=" ".join(moves[:12]))
    assert rp.match_olympiad([no_ids], olys) == {15: (2024, "open", 1, 1, 1)}


# --- database -----------------------------------------------------------------------------
@pytest.mark.skipif(not os.environ.get("TEST_DATABASE_URL"), reason="no TEST_DATABASE_URL")
def test_build_reference_tables(tmp_path, capsys):
    import psycopg
    dsn = os.environ["TEST_DATABASE_URL"]
    dbname = psycopg.conninfo.conninfo_to_dict(dsn).get("dbname", "")
    assert dbname.endswith("_test"), f"refusing to wipe database {dbname!r}: its name must end in _test"
    with psycopg.connect(dsn) as c:
        c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public;")
    op.load(dsn, FIX)                                                    # the Olympiad fixtures: 2010 and 2024 Open
    # Issue 9001 as a ZIP, with the four Olympiad games of the 2024 fixture in it as well; issue 9002 as a plain PGN
    folder = tmp_path / rp.WEEKLY_DIR
    folder.mkdir()
    text = (WEEKLY / "twic9001.pgn").read_bytes() + b"\n\n" + (FIX / "twic" / "olym24.pgn").read_bytes()
    (folder / "twic9001g.zip").write_bytes(zip_bytes("twic9001.pgn", text))
    shutil.copy(WEEKLY / "twic9002.pgn", folder / "twic9002.pgn")
    rp.load(dsn, tmp_path, jobs=1)
    rp.load(dsn, tmp_path, jobs=1)                                       # loading twice changes nothing
    with psycopg.connect(dsn) as c:
        q = lambda s: c.execute(s).fetchall()
        assert q("SELECT issue, n_games, n_kept FROM ref_issues ORDER BY issue") == [(9001, 14, 12), (9002, 4, 3)]
        assert q("SELECT count(*) FROM ref_games") == [(15,)]
        assert dict(q("SELECT rule, count(*) FROM ref_duplicates GROUP BY rule")) == {"exact": 1, "prefix": 1, "no_moves": 1}
        # The kept copy of the Ruy Lopez is the one from 9001, and it knows about the other copy
        assert q("""SELECT issue, game_no, first_issue, n_copies, white FROM ref_games
                    WHERE event = 'Test Open 2024' AND round = '1'""") == [(9001, 1, 9001, 2, "Doe,John")]
        assert q("""SELECT issue, n_plies, first_issue, n_copies FROM ref_games
                    WHERE event = 'Test Open 2024' AND round = '2'""") == [(9002, 50, 9001, 2)]
        classes = dict(q("SELECT event, event_type || CASE WHEN online THEN ' online' ELSE '' END || "
                         "CASE WHEN variant THEN ' variant' ELSE '' END || CASE WHEN simul THEN ' simul' ELSE '' END "
                         "FROM ref_games"))
        assert classes == {"Test Open 2024": "individual classical", "Titled Tue 5th Mar Early": "individual blitz online",
                           "Bundesliga 2023-24": "team classical", "Test Rapid 2024": "individual rapid",
                           "Freestyle Test 2024": "individual other variant", "Test Match 2024": "individual rapid",
                           "45th Olympiad 2024": "team classical", "Kasparov Simul 2024": "individual classical simul"}
        # The two games of the Test Match are on the same day between the same players: tiebreak-like, so rapid
        assert q("SELECT time_class, class_rule FROM ref_games WHERE event = 'Test Match 2024'") == [
            ("rapid", "time:default team:default game:rematch")] * 2
        assert q("SELECT count(*) FROM ref_games WHERE classical_individual") == [(4,)]   # the 4 Test Open games
        # The Olympiad games are flagged with the stable key of the game in the Olympiad database
        assert q("""SELECT olympiad_year, olympiad_section, olympiad_round, olympiad_match_no, olympiad_board, white
                    FROM ref_games WHERE is_olympiad ORDER BY olympiad_board""") == [
            (2024, "open", 1, 1, b, w) for b, w in enumerate(
                ["Sanchez Alvarez, Roberto Carlos", "Dominguez Perez, Leinier", "Mendez Machado, Andre", "Robson, Ray"], 1)]
    rp.report(dsn, tmp_path)
    out = capsys.readouterr().out
    assert "Games per year" in out and "Olympiad start dates" in out and "Issues loaded: 2 (9001-9002)" in out
    # Rebuilding the Olympiad tables leaves the reference tables alone
    op.load(dsn, FIX, rebuild=True)
    with psycopg.connect(dsn) as c:
        assert c.execute("SELECT count(*), count(*) FILTER (WHERE is_olympiad) FROM ref_games").fetchone() == (15, 4)
