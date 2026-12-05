#!/usr/bin/env python3
"""
Reference games from individual tournaments: the weekly issues of The Week in Chess (TWIC).

Every Monday TWIC publishes the games of the past week's tournaments as one PGN file. These
files are the reference set for the Olympiad study: opening statistics (how drawish a line is),
the players' earlier meetings, and the comparison between team and individual events.

Source
  https://theweekinchess.com/zips/twic{n}g.zip, issues 920 (25 June 2012) to the latest.
  Earlier issues have no PGN download on the site. They can be added by hand: put
  twic{n}g.zip or twic{n}.pgn into data/raw/twic_weekly/ and they are loaded like the others.

Usage
  python reference_pipeline.py download            # fetch the issue list and the ZIPs into data/raw/twic_weekly
  python reference_pipeline.py load [--rebuild]    # build ref_issues, ref_games, ref_duplicates
  python reference_pipeline.py report              # coverage tables

The DSN comes from --dsn or DATABASE_URL, as in olympiad_pipeline.py. The tables of
olympiad_pipeline.py are read (to flag the Olympiad games) but never changed.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import io
import json
import os
import re
import sys
import time
import unicodedata
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import olympiad_pipeline as op

DATA_DIR = op.DATA_DIR
WEEKLY_DIR = "twic_weekly"                       # under the data dir
MANIFEST_NAME = "manifest_twic_weekly.json"      # under the data dir; kept in git
INDEX_NAME = "issue_index.json"                  # under data_dir/twic_weekly: issue -> date, from the archive pages
TWIC_SITE = "https://theweekinchess.com"
INDEX_PAGES = [TWIC_SITE + "/twic", TWIC_SITE + "/twic-archive-2"]
ZIP_URL = TWIC_SITE + "/zips/twic{n}g.zip"
FIRST_ZIP_ISSUE = 920                            # the first issue with a PGN download on the site (2012-06-25)
REQUEST_PAUSE_S = 2


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Issue list and download
# ---------------------------------------------------------------------------
_ROW_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_CELL_RE = re.compile(r"<td[^>]*>(.*?)</td>", re.S | re.I)


def parse_issue_index(html: str) -> dict[int, dict]:
    """The issue table of a TWIC archive page: {issue: {"date": "YYYY-MM-DD", "games": int|None, "zip": url|None}}.

    The table has the columns TWIC, Date, Read, PGN, CBV, Games, Stories. Issues before 920 have
    an empty PGN cell."""
    out = {}
    for row in _ROW_RE.findall(html):
        cells = _CELL_RE.findall(row)
        if len(cells) < 2:
            continue
        text = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", c)).strip() for c in cells]
        if not text[0].isdigit() or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text[1]):
            continue
        zip_url = next(iter(re.findall(r'href="([^"]*twic\d+g\.zip)"', row)), None)
        games = int(text[5]) if len(text) > 5 and text[5].isdigit() else None
        out[int(text[0])] = {"date": text[1], "games": games, "zip": zip_url}
    return out


def issue_pgn_bytes(data: bytes) -> bytes:
    """The PGN text inside a TWIC issue ZIP. Raises ValueError if it is not a ZIP with a PGN file."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise ValueError("not a ZIP file") from e
    with z:
        names = sorted(n for n in z.namelist() if n.lower().endswith(".pgn"))
        if not names:
            raise ValueError("no .pgn file in the ZIP")
        parts = [z.read(n) for n in names]
    if not op._is_pgn(parts[0]):
        raise ValueError("the .pgn file does not start with a PGN header")
    return b"\n\n".join(parts)


_ISSUE_FILE_RE = re.compile(r"^twic(\d+)(g\.zip|\.pgn)$", re.I)


def issue_files(data_dir: Path = DATA_DIR) -> list[tuple[int, Path]]:
    """(issue, file) for every issue file in data_dir/twic_weekly, in issue order. A ZIP wins over a PGN of the same issue."""
    found: dict[int, Path] = {}
    folder = data_dir / WEEKLY_DIR
    if not folder.exists():
        return []
    for f in folder.iterdir():
        m = _ISSUE_FILE_RE.match(f.name)
        if not m:
            continue
        n = int(m.group(1))
        if n not in found or f.suffix.lower() == ".zip":
            found[n] = f
    return sorted(found.items())


def read_issue_index(data_dir: Path = DATA_DIR) -> dict[int, dict]:
    path = data_dir / WEEKLY_DIR / INDEX_NAME
    if not path.exists():
        return {}
    return {int(k): v for k, v in json.loads(path.read_text())["issues"].items()}


def write_weekly_manifest(data_dir: Path = DATA_DIR, downloaded: dict[str, tuple[str, str]] | None = None,
                          missing: dict[str, str] | None = None) -> Path:
    """Record issue, date, source, URL, size, SHA-256 and fetch time of every issue file in
    data_dir/manifest_twic_weekly.json, as olympiad_pipeline.write_manifest does for the Olympiad files.

    downloaded: {file name: (URL, fetch time)} for the files fetched in this run. A file that the script did not download and
    that the manifest does not know yet is recorded as `manual`. missing: {issue: reason} for issues
    that could not be downloaded (kept from the previous manifest when not given)."""
    downloaded = downloaded or {}
    path = data_dir / MANIFEST_NAME
    old = json.loads(path.read_text()) if path.exists() else {}
    old_files = old.get("files", {})
    index = read_issue_index(data_dir)
    files = {}
    present = set()
    for n, f in issue_files(data_dir):
        present.add(n)
        rel = f.relative_to(data_dir).as_posix()
        digest = hashlib.sha256(f.read_bytes()).hexdigest()
        known = old_files.get(rel)
        if f.name in downloaded:
            source, (url, fetched) = "twic", downloaded[f.name]
        elif known and known["sha256"] == digest:
            source, url, fetched = known["source"], known.get("url"), known["fetched"]
        else:
            source, url = "manual", None
            fetched = datetime.fromtimestamp(f.stat().st_mtime, timezone.utc).isoformat(timespec="seconds")
        files[rel] = {"issue": n, "issue_date": index.get(n, {}).get("date"), "source": source, "url": url,
                      "bytes": f.stat().st_size, "sha256": digest, "fetched": fetched}
    missing = dict(old.get("missing", {}) if missing is None else missing)
    missing = {k: v for k, v in sorted(missing.items(), key=lambda kv: int(kv[0])) if int(k) not in present}
    doc = {"source": f"The Week in Chess weekly issues, {ZIP_URL}", "files": files, "missing": missing}
    path.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    return path


def _get(url: str, retries: int = 6) -> bytes:
    """Like olympiad_pipeline._get, but with a read timeout of 5 minutes instead of 30: an issue is at most a
    few MB, and a connection that stalls (the server drops it, the laptop sleeps) should be retried, not waited on."""
    import requests
    for attempt in range(retries):
        try:
            r = requests.get(url, headers={"User-Agent": op.USER_AGENT}, timeout=(30, 300))
        except requests.RequestException as e:
            wait = 15 * (attempt + 1)
            print(f"  network error ({type(e).__name__}); retrying in {wait}s", file=sys.stderr, flush=True)
            time.sleep(wait)
            continue
        if r.status_code == 200:
            return r.content
        if r.status_code == 404:
            raise FileNotFoundError(url)
        print(f"  HTTP {r.status_code}; retrying", file=sys.stderr, flush=True)
        time.sleep(30 * (attempt + 1))
    raise RuntimeError(f"giving up on {url}")


def download(data_dir: Path = DATA_DIR, force: bool = False, first: int | None = None, last: int | None = None) -> None:
    """Fetch the issue list from the TWIC archive pages, then every issue ZIP from `first` (default 920)
    to `last` (default: the latest issue listed). Files already present are kept unless force is set."""
    folder = data_dir / WEEKLY_DIR
    folder.mkdir(parents=True, exist_ok=True)
    index: dict[int, dict] = {}
    for url in INDEX_PAGES:
        print(f"issue list: {url}")
        index.update(parse_issue_index(_get(url).decode("utf-8", "replace")))
        time.sleep(REQUEST_PAUSE_S)
    if not index:
        sys.exit("the archive pages list no issues: the page layout may have changed")
    (folder / INDEX_NAME).write_text(json.dumps(
        {"fetched": _now(), "pages": INDEX_PAGES, "issues": {str(k): v for k, v in sorted(index.items())}},
        indent=0) + "\n")
    first = first or FIRST_ZIP_ISSUE
    last = last or max(index)
    print(f"{len(index)} issues listed, latest {max(index)} ({index[max(index)]['date']}); downloading {first}-{last}")

    old = json.loads((data_dir / MANIFEST_NAME).read_text()) if (data_dir / MANIFEST_NAME).exists() else {}
    missing: dict[str, str] = dict(old.get("missing", {}))
    downloaded: dict[str, tuple[str, str]] = {}
    try:
        for n in range(first, last + 1):
            out = folder / f"twic{n}g.zip"
            if out.exists() and not force:
                continue
            url = ZIP_URL.format(n=n)
            try:
                data = _get(url)
                issue_pgn_bytes(data)
            except FileNotFoundError:
                missing[str(n)] = "not on the server (HTTP 404)"
                print(f"  {n}: not on the server")
                continue
            except (ValueError, RuntimeError) as e:
                missing[str(n)] = f"download failed: {e}"
                print(f"  {n}: {e}", file=sys.stderr)
                time.sleep(REQUEST_PAUSE_S)
                continue
            part = out.with_name(out.name + ".part")
            part.write_bytes(data)
            part.replace(out)
            missing.pop(str(n), None)
            downloaded[out.name] = (url, _now())
            if len(downloaded) % 25 == 0:                       # keep the manifest current in case the run is stopped
                write_weekly_manifest(data_dir, downloaded, missing)
                print(f"  {len(downloaded)} downloaded (issue {n})", flush=True)
            time.sleep(REQUEST_PAUSE_S)
    finally:
        path = write_weekly_manifest(data_dir, downloaded, missing)
        print(f"{len(downloaded)} issues downloaded, {len(missing)} missing; file list with checksums in {path}")


# ---------------------------------------------------------------------------
# One row per game
# ---------------------------------------------------------------------------
def decode_pgn(data: bytes) -> tuple[str, int]:
    """Text of a PGN file, and the number of lines that are not UTF-8 and were read as cp1252.
    The fallback is per line because some files mix the two encodings."""
    try:
        return data.decode("utf-8"), 0
    except UnicodeDecodeError:
        pass
    lines, fallback = [], 0
    for line in data.split(b"\n"):
        try:
            lines.append(line.decode("utf-8"))
        except UnicodeDecodeError:
            lines.append(line.decode("cp1252", errors="replace"))
            fallback += 1
    return "\n".join(lines), fallback


def pgn_date(v: str | None) -> str | None:
    """'2024.09.11' -> '2024-09-11'. Partial or impossible dates ('2024.??.??', '2024.02.30') -> None."""
    m = re.fullmatch(r"\s*(\d{4})[.\-/](\d{1,2})[.\-/](\d{1,2})\s*", v or "")
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
    except ValueError:
        return None


def _text(v: str | None) -> str | None:
    v = (v or "").replace("\x00", "").strip()
    return v or None


def _elo(v: str | None) -> int | None:
    e = op._int(v)
    return e if e and e > 0 else None      # 0 means unrated


def moves_hash(sans: list[str]) -> str:
    """Hash of the move sequence, check marks ignored."""
    return hashlib.blake2b(" ".join(op._plain(s) for s in sans).encode(), digest_size=8).hexdigest()


# Columns of the load table, in COPY order
LOAD_COLUMNS = ["issue", "issue_date", "game_no", "event", "site", "round", "event_date", "date", "date_raw",
                "white", "black", "white_fide_id", "black_fide_id", "white_elo", "black_elo",
                "white_title", "black_title", "white_team", "black_team", "result", "white_score", "eco",
                "time_control", "event_type_tag", "setup", "fen", "n_plies", "first40", "moves_hash", "pgn"]


def ref_row(game: op.PgnGame, issue: int, game_no: int, issue_date: str | None) -> dict:
    """The stored fields of one game of an issue. game_no is its position in the file (1 = first)."""
    h = game.headers
    sans = [p.san for p in game.plies]
    variant = _text(h.get("Variant"))
    setup = bool(_text(h.get("FEN")) or h.get("SetUp") == "1" or (variant and variant.lower() not in ("standard", "chess")))
    result = _text(h.get("Result"))
    return {
        "issue": issue, "issue_date": issue_date, "game_no": game_no,
        "event": _text(h.get("Event")), "site": _text(h.get("Site")), "round": _text(h.get("Round")),
        "event_date": pgn_date(h.get("EventDate")), "date": pgn_date(h.get("Date")), "date_raw": _text(h.get("Date")),
        "white": _text(h.get("White")), "black": _text(h.get("Black")),
        "white_fide_id": op._fide(h.get("WhiteFideId")), "black_fide_id": op._fide(h.get("BlackFideId")),
        "white_elo": _elo(h.get("WhiteElo")), "black_elo": _elo(h.get("BlackElo")),
        "white_title": _text(h.get("WhiteTitle")), "black_title": _text(h.get("BlackTitle")),
        "white_team": _text(h.get("WhiteTeam")), "black_team": _text(h.get("BlackTeam")),
        "result": result, "white_score": op.RESULT_SCORE.get(result or ""), "eco": _text(h.get("ECO")),
        "time_control": _text(h.get("TimeControl")), "event_type_tag": _text(h.get("EventType")),
        "setup": setup, "fen": _text(h.get("FEN")),
        "n_plies": len(sans), "first40": " ".join(sans[:40]), "moves_hash": moves_hash(sans),
        "pgn": game.raw.replace("\x00", ""),
    }


def fallback_issue_date(games: list[op.PgnGame]) -> str | None:
    """Issue date when the archive page does not give one: the SourceDate tag, else the latest game date."""
    for g in games[:20]:
        if d := pgn_date(g.headers.get("SourceDate")):
            return d
    dates = [d for g in games if (d := pgn_date(g.headers.get("Date")))]
    return max(dates) if dates else None


def parse_issue(task: tuple[int, Path, str | None]) -> dict:
    """Parse one issue file. Runs in a worker process. Returns the rows as tuples in LOAD_COLUMNS order."""
    issue, path, issue_date = task
    raw = path.read_bytes()
    data = issue_pgn_bytes(raw) if path.suffix.lower() == ".zip" else raw
    text, fallback = decode_pgn(data)
    games = [op.parse_game(g) for g in op.split_pgn(text)]
    issue_date = issue_date or fallback_issue_date(games)
    rows = [tuple(r[c] for c in LOAD_COLUMNS) for i, g in enumerate(games)
            for r in [ref_row(g, issue, i + 1, issue_date)]]
    return {"issue": issue, "file": path.name, "sha256": hashlib.sha256(raw).hexdigest(),
            "issue_date": issue_date, "rows": rows, "cp1252_lines": fallback}


# ---------------------------------------------------------------------------
# Event classification
# ---------------------------------------------------------------------------
_I = re.I
VARIANT_RE = re.compile(r"\b960\b|chess ?960|\b9lx\b|fischer ?random|freestyle|\bfrc\b|basque|crazyhouse|bughouse|atomic", _I)
SIMUL_RE = re.compile(r"simul", _I)
BLIND_RE = re.compile(r"blind", _I)
ONLINE_SITE_RE = re.compile(r"\bINT\b")       # TWIC writes the site of internet games as "chess.com INT", "lichess.org INT"
ONLINE_NAME_RE = re.compile(
    r"chess\.?com|lichess|chess24|playchess|\bicc\b|titled (?:tue|tuesday|arena)|\b\d+\+?\d*-0 (?:mon|tue|wed|thu|fri|sat|sun)"
    r"|\bbullet\b|banter|champions chess tour|\bcct\b|pro chess league|e-?sports|ladder legends|online|internet"
    r"|speed ?chess ch|hybrid", _I)                # hybrid: played on computers from local venues
BLITZ_RE = re.compile(r"blitz|bullet|lightning|armageddon|\bspeed\b|\bblz\b|\bbl\b", _I)   # TWIC: 'FIDE World Bl Team'
RAPID_RE = re.compile(r"rapid|\bquick|\bactive\b|\bactiv[oa]\b|\brpd\b|\bschnell|\bfast\b", _I)
TIEBREAK_RE = re.compile(r"\btb\b|tie-?breaks?|play-?offs?", _I)
COMPUTER_RE = re.compile(r"\bcomputers?\b|\btcec\b|alpha ?zero|\bengines?\b", _I)   # engine games, not people
TEAM_RE = re.compile(
    r"olympiad|olimpiad|\btch\b|team|\bleague\b|\bliga\b|\bligue\b|bundesliga|interclub|club cup|clubs cup|\becc\b"
    r"|mitropa|4ncl|top ?12|extraliga|ekstraliga|superliga|elitserien|meesterklasse|\bgcl\b|nations cup|scheveningen", _I)
INDIVIDUAL_RE = re.compile(r"individual", _I)

# FIDE limits, minutes per player for a 60-move game: blitz <= 10, rapid < 60, classical >= 60
BLITZ_MAX_MIN, RAPID_MAX_MIN, CORRESPONDENCE_MIN = 10, 60, 24 * 60
# Schedule: rounds per calendar day over the event's dates. A classical game takes up to 4-5 hours, so a
# classical event plays at most 2 rounds a day (3 on an occasional weekend day); 3 or more on average is rapid,
# 10 or more blitz. Needs at least 3 rounds and game dates.
SCHEDULE_RAPID_RPD, SCHEDULE_BLITZ_RPD, SCHEDULE_MIN_ROUNDS = 3.0, 10.0, 3


def major_round(r: str | None) -> str | None:
    """The round number of a Round tag: '7.12' -> '7', '3' -> '3', '1,8' -> '1'; None if there is none."""
    m = re.match(r"\s*(\d+)", (r or "").replace(",", "."))
    return m.group(1) if m else None


def rounds_per_day(n_rounds: int, first: date | None, last: date | None) -> float | None:
    if n_rounds < SCHEDULE_MIN_ROUNDS or first is None or last is None:
        return None
    return n_rounds / ((last - first).days + 1)


def tc_minutes(tc: str | None, online: bool = False) -> float | None:
    """Thinking time per player for a 60-move game, in minutes, from a TimeControl tag. None if not readable.

    The tags come in many forms. PGN standard ('40/5400+30:1800+30', '300', '180+2') counts seconds,
    but TWIC also has '90+30' and '15+5' in minutes, and free text such as
    "120'/40m + 30'/end, 30\"/move from move 41". A plain base number above 150 is read as seconds,
    otherwise as minutes (no event gives more than 150 minutes, and no blitz less than 150 seconds
    is written as such) - except for online events, where 60-150 is read as seconds (bullet: '60+1').
    Increments are seconds; 60 moves at i seconds add i minutes."""
    if not tc:
        return None
    s = tc.strip().lower()
    m = re.fullmatch(r"(?:\d+/)?(\d+(?:\.\d+)?)(?:\s*\+\s*(\d+(?:\.\d+)?))?(?:\s*[:;,].*)?", s)
    if m:
        base, inc = float(m.group(1)), float(m.group(2) or 0)
        if base == 0 and inc == 0:
            return None
        seconds = base > 150 or (online and base >= 30)
        return (base / 60 if seconds else base) + inc
    mb = re.search(r"(\d+(?:\.\d+)?)\s*(?:'|’|′|min\w*|mn\b)", s) or re.search(r"\bg\s*/\s*(\d+)", s)
    hb = re.search(r"(\d+(?:\.\d+)?)\s*(?:h\b|hours?\b|hrs?\b)", s)
    if mb:
        base_min = float(mb.group(1))
    elif hb:
        base_min = 60 * float(hb.group(1))
    else:
        return None
    mi = (re.search(r"(\d+(?:\.\d+)?)\s*(?:\"|''|”|″|s\b|secs?\b|seconds?\b)", s)
          or re.search(r"\+\s*(\d+(?:\.\d+)?)\s*(?:$|[;,/])", s))     # 'G/90;+30': a bare increment is seconds
    return base_min + (float(mi.group(1)) if mi else 0.0)


def time_class_of(minutes: float | None) -> str | None:
    if minutes is None:
        return None
    if minutes >= CORRESPONDENCE_MIN:
        return "other"
    if minutes <= BLITZ_MAX_MIN:
        return "blitz"
    if minutes < RAPID_MAX_MIN:
        return "rapid"
    return "classical"


@dataclass
class EventSummary:
    """What is known about one event (Event, Site, EventDate) across its games."""
    event: str | None
    site: str | None
    n_games: int = 0
    time_controls: collections.Counter = field(default_factory=collections.Counter)   # TimeControl tag -> games
    event_types: collections.Counter = field(default_factory=collections.Counter)     # EventType tag -> games
    with_teams: int = 0     # games with both WhiteTeam and BlackTeam
    with_setup: int = 0     # games that start from a set-up position (FEN)
    n_rounds: int = 0       # distinct round numbers (major_round)
    first_date: date | None = None    # earliest and latest game date
    last_date: date | None = None


@dataclass(frozen=True)
class EventClass:
    team_event: bool
    time_class: str          # classical, rapid, blitz, other
    online: bool
    simul: bool
    blindfold: bool
    variant: bool            # not standard chess (Chess960 and the like)
    rule: str                # which rules decided, e.g. 'time:timecontrol team:team-tags'

    @property
    def event_type(self) -> str:
        return ("team " if self.team_event else "individual ") + self.time_class


def _is_team_eventtype(v: str) -> bool:
    v = v.strip().lower()
    return v.startswith("team") or v in ("schev", "scheveningen")


def classify_event(s: EventSummary) -> EventClass:
    """Team or individual, and classical / rapid / blitz / other, for one event.

    Order of the time rules: a variant or an engine event is `other`; an explicit 'blitz' or 'rapid' in the name; the
    TimeControl tags (majority of the games); the EventType tag ('(rapid)', '(blitz)'); the schedule
    (rounds per calendar day, see SCHEDULE_*); a tiebreak or play-off in the name is rapid; an online event
    without any of these is `other`; else classical.
    Team: EventType 'team...'/'schev', or most games carry WhiteTeam/BlackTeam, or a team word in the name
    (Olympiad, TCh, League, Bundesliga, ...) unless the name says 'Individual'."""
    name, site = s.event or "", s.site or ""

    def et_majority(word: str) -> bool:      # most of the event's games carry an EventType tag with this word
        return 2 * sum(n for k, n in s.event_types.items() if k and word in k.lower()) > s.n_games

    variant = bool(VARIANT_RE.search(name)) or 2 * s.with_setup > s.n_games
    simul = bool(SIMUL_RE.search(name)) or et_majority("simul")
    blindfold = bool(BLIND_RE.search(name)) or et_majority("blind")
    online = bool(ONLINE_SITE_RE.search(site) or ONLINE_NAME_RE.search(site) or ONLINE_NAME_RE.search(name))

    votes = collections.Counter()
    for tc, n in s.time_controls.items():
        if c := time_class_of(tc_minutes(tc, online)):
            votes[c] += n
    et_votes = collections.Counter()
    for k, n in s.event_types.items():
        if k and (m := re.search(r"\((rapid|blitz|corr)\)|\b(rapid|blitz)\b", k.lower())):
            v = m.group(1) or m.group(2)
            et_votes["other" if v == "corr" else v] += n
    et_time = et_votes.most_common(1)[0] if et_votes else None
    if et_time and 2 * et_time[1] <= s.n_games:        # one stray tag does not decide the class of an event
        et_time = None
    rpd = rounds_per_day(s.n_rounds, s.first_date, s.last_date)
    if variant:
        time_class, time_rule = "other", "variant"
    elif COMPUTER_RE.search(name):
        time_class, time_rule = "other", "name:computer"
    elif BLITZ_RE.search(name):
        time_class, time_rule = "blitz", "name:blitz"
    elif RAPID_RE.search(name):
        time_class, time_rule = "rapid", "name:rapid"
    elif votes:
        time_class, time_rule = votes.most_common(1)[0][0], "timecontrol"
    elif et_time:
        time_class, time_rule = et_time[0], "eventtype"
    elif rpd is not None and rpd >= SCHEDULE_RAPID_RPD:
        time_class, time_rule = ("blitz" if rpd >= SCHEDULE_BLITZ_RPD else "rapid"), "schedule"
    elif TIEBREAK_RE.search(name):
        time_class, time_rule = "rapid", "name:tiebreak"
    elif online:
        time_class, time_rule = "other", "online:unknown"
    else:
        time_class, time_rule = "classical", "default"

    team_et = sum(n for k, n in s.event_types.items() if k and _is_team_eventtype(k))
    if 2 * team_et > s.n_games:
        team, team_rule = True, "eventtype"
    elif 2 * s.with_teams > s.n_games:
        team, team_rule = True, "team-tags"
    elif TEAM_RE.search(name) and not INDIVIDUAL_RE.search(name):
        team, team_rule = True, "name"
    else:
        team, team_rule = False, "default"

    flags = [f for f, on in (("variant", variant), ("simul", simul), ("blindfold", blindfold), ("online", online)) if on]
    rule = f"time:{time_rule} team:{team_rule}" + (" flags:" + ",".join(flags) if flags else "")
    return EventClass(team, time_class, online, simul, blindfold, variant, rule)


# ---------------------------------------------------------------------------
# Duplicates: the same game in more than one issue
# ---------------------------------------------------------------------------
MIN_PREFIX_PLIES = 20     # a shorter copy counts as the same game only if at least this many half-moves agree
COMPARE_PLIES = 40        # half-moves compared (the stored first40)


def player_key(name: str | None) -> str:
    """Surname, without accents and punctuation: 'Gukesh,D' and 'Gukesh D' -> 'gukesh'."""
    s = unicodedata.normalize("NFKD", name or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).lower()
    head = s.split(",")[0] if "," in s else (s.split() or [""])[0]
    return re.sub(r"[^a-z]", "", head)


def _same_player(fa, ka, fb, kb) -> bool:
    if fa and fb:
        return fa == fb
    return bool(ka) and ka == kb


def _round_known(r: str | None) -> str | None:
    """The Round tag, normalised ('1,8' -> '1.8'), or None if it is not given."""
    r = (r or "").strip().replace(",", ".")
    return None if r in ("", "?", "-") else r


def rounds_compatible(ra: str | None, rb: str | None) -> bool:
    """Two Round tags that can belong to the same game: equal, one not given, or the same round number where
    one tag has no board or game part ('3' and '3.12')."""
    if not ra or not rb or ra == rb:
        return True
    ma, _, sa = ra.partition(".")
    mb, _, sb = rb.partition(".")
    return ma == mb and (not sa or not sb)


def _plain40(first40: str | None) -> list[str]:
    return [op._plain(s) for s in (first40 or "").split()]


def copy_rule(a: dict, b: dict) -> str | None:
    """Why game a is a copy of game b (same day and players already established), or None.

    exact:    the same moves.
    prefix:   the first min(n, 40) half-moves agree and both games have at least 20 (a shorter copy of
              the game, or a copy with a slip further on).
    no_moves: neither copy has moves; same event, round and result.
    result_only: one copy has no moves (only the result was published), the other has; same event, round
              and result.
    These need rounds that fit together (rounds_compatible). Games whose rounds do not fit are another game
    between the same players (a match, a tiebreak, a double round), with one exception:
    exact_relabelled: the same moves, at least 20 half-moves, in different issues - a later issue gave the
              game another round or board label ('2.7' and '1.2'). Within one issue, games with different
              labels are always kept apart (online matches repeat short draws and forfeits)."""
    ra, rb = _round_known(a["round"]), _round_known(b["round"])
    if not rounds_compatible(ra, rb):
        if (a["issue"] != b["issue"] and min(a["n_plies"], b["n_plies"]) >= MIN_PREFIX_PLIES
                and a["n_plies"] == b["n_plies"] and a["moves_hash"] == b["moves_hash"]):
            return "exact_relabelled"
        return None
    if a["n_plies"] == 0 and b["n_plies"] == 0:
        return "no_moves" if (a["event"], a["result"]) == (b["event"], b["result"]) else None
    if a["n_plies"] == 0 or b["n_plies"] == 0:       # results published first, the game itself in a later issue
        return "result_only" if (a["event"], a["result"]) == (b["event"], b["result"]) else None
    if a["n_plies"] == b["n_plies"] and a["moves_hash"] == b["moves_hash"]:
        return "exact"
    if min(a["n_plies"], b["n_plies"]) >= MIN_PREFIX_PLIES:
        n = min(a["n_plies"], b["n_plies"], COMPARE_PLIES)
        if _plain40(a["first40"])[:n] == _plain40(b["first40"])[:n]:
            return "prefix"
    return None


def _preference(r: dict) -> tuple:
    """The copy to keep: most moves, then most filled fields, then the latest issue (corrections come later)."""
    filled = sum(r.get(k) is not None for k in ("white_fide_id", "black_fide_id", "white_elo", "black_elo", "eco",
                                                 "time_control", "date"))
    return (r["n_plies"], filled, r["issue"], -r["game_no"])


def same_day_rematches(rows: list[dict], skip: set[int] = frozenset()) -> list[int]:
    """Ids of games whose two players meet more than once on the same date in the same event.

    A classical game takes most of a day, so two classical games between the same players on one day do not
    happen: these are the rapid and blitz tiebreak games of knock-out events (World Cup, play-offs of national
    championships), which carry the same event name as the classical games. Uses only the date and the
    pairing. rows: dicts with id, date, event, site, event_date and the players; skip: copies already left out."""
    groups: dict[tuple, list[int]] = collections.defaultdict(list)
    for r in rows:
        if r["date"] is None or r["id"] in skip:
            continue
        w = r["white_fide_id"] or "n:" + player_key(r["white"])
        b = r["black_fide_id"] or "n:" + player_key(r["black"])
        groups[(r["event"], r["site"], r["event_date"], r["date"], frozenset((w, b)))].append(r["id"])
    return [i for ids in groups.values() if len(ids) > 1 for i in ids]


def find_duplicates(rows: list[dict]) -> list[tuple[int, int, str]]:
    """(id of the copy, id of the game kept, rule) for every copy among rows.

    rows: dicts with id, day, event, round, white, black, white_fide_id, black_fide_id, result, n_plies,
    first40, moves_hash, issue, game_no (and optionally the fields counted by _preference).
    Candidates are games of the same day (date, else event date) between the same players: the same
    FIDE id where both copies have one, else the same surname. Undated games are compared within their event."""
    buckets: dict[tuple, list[dict]] = collections.defaultdict(list)
    for r in rows:
        day = r["day"] if r["day"] is not None else ("undated", r["event"])
        r["_wk"], r["_bk"] = player_key(r["white"]), player_key(r["black"])
        buckets[(day, "names", r["_wk"], r["_bk"])].append(r)
        if r["white_fide_id"] and r["black_fide_id"]:
            buckets[(day, "fide", r["white_fide_id"], r["black_fide_id"])].append(r)
    # join buckets that share a game into candidate groups
    parent: dict[int, int] = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for group in buckets.values():
        for r in group[1:]:
            parent[find(r["id"])] = find(group[0]["id"])
    groups: dict[int, list[dict]] = collections.defaultdict(list)
    for r in rows:
        groups[find(r["id"])].append(r)

    out = []
    for group in groups.values():
        if len(group) < 2:
            continue
        kept: list[dict] = []
        for r in sorted(group, key=_preference, reverse=True):
            for k in kept:
                if (_same_player(r["white_fide_id"], r["_wk"], k["white_fide_id"], k["_wk"])
                        and _same_player(r["black_fide_id"], r["_bk"], k["black_fide_id"], k["_bk"])
                        and (rule := copy_rule(r, k))):
                    out.append((r["id"], k["id"], rule))
                    break
            else:
                kept.append(r)
    return out


# ---------------------------------------------------------------------------
# Olympiad games in the weekly issues
# ---------------------------------------------------------------------------
OLYMPIAD_WINDOW_DAYS = 16        # an Olympiad lasts 11 rounds over about two weeks
OLYMPIAD_NAME_RE = r"olymp|olimp"


def match_olympiad(refs: list[dict], olympiad: list[dict], window_days: int = OLYMPIAD_WINDOW_DAYS) -> dict[int, tuple]:
    """{ref id: (year, section, round, match_no, board)} for the weekly-issue games that are games of our database.

    refs: id, day (date), round, white, black, white_fide_id, black_fide_id, first40, n_plies.
    olympiad: year, section, start_date (date), round, match_no, board, white, black, white_fide_id,
    black_fide_id, first40, n_plies.
    A ref game matches an Olympiad game when its date is within window_days of the start, the round is
    the same, both players are the same (FIDE ids, or names agreeing at least half) and the first
    min(n, 40) half-moves agree."""
    def score(ta: frozenset, tb: frozenset) -> float:          # op.name_score on precomputed tokens
        return len(ta & tb) / min(len(ta), len(tb)) if ta and tb else 0.0

    by_round: dict[tuple, list[dict]] = collections.defaultdict(list)
    by_ids: dict[tuple, list[dict]] = collections.defaultdict(list)
    for o in olympiad:
        o = dict(o, _w=op.name_tokens(o["white"]), _b=op.name_tokens(o["black"]), _moves=_plain40(o["first40"]))
        by_round[(o["start_date"], o["round"])].append(o)
        if o["white_fide_id"] and o["black_fide_id"]:
            by_ids[(o["start_date"], o["round"], o["white_fide_id"], o["black_fide_id"])].append(o)
    starts = sorted({s for s, _ in by_round if s})
    out = {}
    for r in refs:
        day = r["day"]
        if day is None:
            continue
        start = next((s for s in starts if s <= day <= s + timedelta(days=window_days)), None)
        rnd = op._leading_int(r["round"])
        if start is None or rnd is None:
            continue
        mine = _plain40(r["first40"])

        def agree(o):
            n = min(r["n_plies"], o["n_plies"] or 0, COMPARE_PLIES)
            return mine[:n] == o["_moves"][:n]

        # the same FIDE ids on both sides: no need to compare names
        hit = next((o for o in by_ids.get((start, rnd, r["white_fide_id"], r["black_fide_id"]), []) if agree(o)), None)
        if hit is None:
            tw, tb = op.name_tokens(r["white"]), op.name_tokens(r["black"])
            best = None
            for o in by_round.get((start, rnd), []):
                sw, sb = score(tw, o["_w"]), score(tb, o["_b"])
                if sw < 0.5 or sb < 0.5 or not agree(o):
                    continue
                key = (min(r["n_plies"], o["n_plies"] or 0, COMPARE_PLIES), sw + sb)
                if best is None or key > best[0]:
                    best = (key, o)
            hit = best[1] if best else None
        if hit is not None:
            out[r["id"]] = (hit["year"], hit["section"], hit["round"], hit["match_no"], hit["board"])
    return out


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
REF_TABLES = ["ref_issues", "ref_games", "ref_duplicates"]

REF_SCHEMA = """
CREATE TABLE IF NOT EXISTS ref_issues (
    issue         int PRIMARY KEY,
    issue_date    date,
    file          text,
    sha256        text,
    n_games       int,               -- games in the file
    n_kept        int,               -- of which kept in ref_games (the others are copies of games in other issues)
    cp1252_lines  int                -- lines that were not UTF-8
);
CREATE TABLE IF NOT EXISTS ref_games (
    ref_game_id    bigint PRIMARY KEY,   -- changes on every load; outside the database use (issue, game_no)
    issue          int NOT NULL,         -- issue of the copy that is kept
    issue_date     date,
    game_no        int NOT NULL,         -- position in that issue's file (1 = first)
    first_issue    int,                  -- earliest issue with a copy of the game
    n_copies       int NOT NULL DEFAULT 1,
    event          text,
    site           text,
    round          text,
    event_date     date,
    date           date,                 -- NULL if the Date tag is partial or impossible (see date_raw)
    date_raw       text,
    white          text,
    black          text,
    white_fide_id  bigint,
    black_fide_id  bigint,
    white_elo      int,                  -- NULL = unrated (0 or missing in the file)
    black_elo      int,
    white_title    text,
    black_title    text,
    white_team     text,
    black_team     text,
    result         text,
    white_score    numeric(2,1),
    eco            text,
    time_control   text,                 -- TimeControl tag as in the file
    event_type_tag text,                 -- EventType tag as in the file
    setup          boolean,              -- the game starts from a set-up position (FEN tag)
    fen            text,
    n_plies        int,
    first40        text,                 -- first 40 half-moves, SAN, space-separated
    moves_hash     text,                 -- hash of the whole move sequence (check marks ignored)
    team_event     boolean,
    time_class     text,                 -- classical, rapid, blitz, other
    online         boolean,
    simul          boolean,
    blindfold      boolean,
    variant        boolean,              -- not standard chess, or a set-up start position
    event_type     text,                 -- 'individual classical', 'team rapid', ...
    class_rule     text,                 -- the rules that decided the class
    classical_individual boolean,        -- individual, classical, over the board, standard chess: the reference set
    is_olympiad    boolean NOT NULL DEFAULT false,   -- the same game is in our Olympiad database
    olympiad_year  int,
    olympiad_section text,
    olympiad_round int,
    olympiad_match_no int,
    olympiad_board int,
    pgn            text,
    UNIQUE (issue, game_no)
);
CREATE TABLE IF NOT EXISTS ref_duplicates (
    kept_ref_game_id bigint NOT NULL,    -- the copy that is kept
    issue          int NOT NULL,         -- where the copy that was left out is
    game_no        int NOT NULL,
    rule           text NOT NULL         -- exact, prefix, no_moves, result_only, exact_relabelled
);
"""

REF_INDEXES = """
CREATE INDEX IF NOT EXISTS ref_games_white_fide ON ref_games (white_fide_id);
CREATE INDEX IF NOT EXISTS ref_games_black_fide ON ref_games (black_fide_id);
CREATE INDEX IF NOT EXISTS ref_games_date ON ref_games (date);
CREATE INDEX IF NOT EXISTS ref_games_event ON ref_games (event, site, event_date);
CREATE INDEX IF NOT EXISTS ref_games_classical ON ref_games (date) WHERE classical_individual;
CREATE INDEX IF NOT EXISTS ref_duplicates_kept ON ref_duplicates (kept_ref_game_id);
"""

_LOAD_DDL = """
DROP TABLE IF EXISTS ref_load;
CREATE UNLOGGED TABLE ref_load (
    id bigserial PRIMARY KEY, issue int, issue_date date, game_no int, event text, site text, round text,
    event_date date, date date, date_raw text, white text, black text, white_fide_id bigint, black_fide_id bigint,
    white_elo int, black_elo int, white_title text, black_title text, white_team text, black_team text,
    result text, white_score numeric(2,1), eco text, time_control text, event_type_tag text, setup boolean,
    fen text, n_plies int, first40 text, moves_hash text, pgn text);
"""


def create_ref_schema(conn, rebuild: bool = False) -> None:
    """Create the ref_* tables. rebuild drops them first; nothing else in the database is touched."""
    if rebuild:
        conn.execute("DROP TABLE IF EXISTS " + ", ".join(REF_TABLES) + " CASCADE")
    conn.execute(REF_SCHEMA)


def _imap_bounded(fn, items, jobs: int):
    """map(fn, items) in order, on `jobs` processes, with at most 2*jobs results waiting (bounded memory)."""
    if jobs <= 1:
        yield from map(fn, items)
        return
    from concurrent.futures import ProcessPoolExecutor
    it = iter(items)
    with ProcessPoolExecutor(jobs) as ex:
        pending = collections.deque(ex.submit(fn, x) for _, x in zip(range(2 * jobs), it))
        while pending:
            res = pending.popleft().result()
            nxt = next(it, None)
            if nxt is not None:
                pending.append(ex.submit(fn, nxt))
            yield res


def _dedupe_rows(conn):
    """The key columns of the load table, one day at a time."""
    sql = """SELECT id, COALESCE(date, event_date) AS day, event, site, event_date, round, white, black, white_fide_id, black_fide_id,
                    white_elo, black_elo, eco, time_control, date, result, n_plies, first40, moves_hash, issue, game_no
             FROM ref_load ORDER BY COALESCE(date, event_date) NULLS LAST"""
    with conn.cursor(name="ref_dedupe") as cur:
        cur.itersize = 50_000
        cur.execute(sql)
        cols = [d.name for d in cur.description]
        day, batch = object(), []
        for row in cur:
            r = dict(zip(cols, row))
            if r["day"] != day and batch:
                yield batch
                batch = []
            day = r["day"]
            batch.append(r)
        if batch:
            yield batch


def _event_summaries(conn) -> dict[tuple, EventSummary]:
    summaries: dict[tuple, EventSummary] = {}
    for event, site, event_date, tc, et, n, teams, setups in conn.execute("""
            SELECT l.event, l.site, l.event_date, l.time_control, l.event_type_tag, count(*),
                   count(*) FILTER (WHERE l.white_team IS NOT NULL AND l.black_team IS NOT NULL),
                   count(*) FILTER (WHERE l.setup)
            FROM ref_load l WHERE NOT EXISTS (SELECT 1 FROM ref_dup d WHERE d.dup_id = l.id)
            GROUP BY 1, 2, 3, 4, 5"""):
        s = summaries.setdefault((event, site, event_date), EventSummary(event, site))
        s.n_games += n
        s.time_controls[tc] += n
        s.event_types[et] += n
        s.with_teams += teams
        s.with_setup += setups
    # the schedule: distinct round numbers (as major_round) and the dates the games were played
    for event, site, event_date, n_rounds, first, last in conn.execute("""
            SELECT l.event, l.site, l.event_date,
                   count(DISTINCT substring(replace(l.round, ',', '.') FROM '^\\s*(\\d+)')), min(l.date), max(l.date)
            FROM ref_load l WHERE NOT EXISTS (SELECT 1 FROM ref_dup d WHERE d.dup_id = l.id)
            GROUP BY 1, 2, 3"""):
        s = summaries[(event, site, event_date)]
        s.n_rounds, s.first_date, s.last_date = n_rounds, first, last
    return summaries


OLYMPIAD_GAMES_SQL = """
SELECT e.year, e.section, e.start_date, m.round, m.match_no, g.board,
       pw.name AS white, pb.name AS black, pw.fide_id AS white_fide_id, pb.fide_id AS black_fide_id, g.n_plies,
       (SELECT string_agg(mv.san, ' ' ORDER BY mv.ply) FROM moves mv WHERE mv.game_id = g.game_id AND mv.ply <= 40) AS first40
FROM games g JOIN matches m USING (match_id) JOIN events e USING (event_id)
LEFT JOIN players pw ON pw.player_id = g.white_id
LEFT JOIN players pb ON pb.player_id = g.black_id
"""


def flag_olympiad(conn) -> int:
    """Mark the ref games that are games of the Olympiad database (by stable key). Returns the number marked."""
    have = conn.execute("SELECT to_regclass('games') IS NOT NULL AND to_regclass('moves') IS NOT NULL "
                        "AND to_regclass('events') IS NOT NULL").fetchone()[0]
    conn.execute("UPDATE ref_games SET is_olympiad = false, olympiad_year = NULL, olympiad_section = NULL, "
                 "olympiad_round = NULL, olympiad_match_no = NULL, olympiad_board = NULL WHERE is_olympiad")
    if not have:
        print("  WARNING: the Olympiad tables are not in this database; Olympiad games not flagged", file=sys.stderr)
        return 0
    cur = conn.execute(OLYMPIAD_GAMES_SQL)
    cols = [d.name for d in cur.description]
    olympiad = [dict(zip(cols, r)) for r in cur]
    cur = conn.execute(f"""SELECT ref_game_id AS id, COALESCE(date, event_date) AS day, round, white, black,
                                  white_fide_id, black_fide_id, first40, n_plies
                           FROM ref_games WHERE event ~* '{OLYMPIAD_NAME_RE}'""")
    cols = [d.name for d in cur.description]
    refs = [dict(zip(cols, r)) for r in cur]
    found = match_olympiad(refs, olympiad)
    conn.execute("CREATE TEMP TABLE ref_oly (id bigint, year int, section text, round int, match_no int, board int) ON COMMIT DROP")
    with conn.cursor() as c, c.copy("COPY ref_oly FROM STDIN") as cp:
        for rid, key in found.items():
            cp.write_row((rid, *key))
    conn.execute("""UPDATE ref_games r SET is_olympiad = true, olympiad_year = o.year, olympiad_section = o.section,
                           olympiad_round = o.round, olympiad_match_no = o.match_no, olympiad_board = o.board
                    FROM ref_oly o WHERE r.ref_game_id = o.id""")
    return len(found)


def load(dsn: str, data_dir: Path = DATA_DIR, rebuild: bool = False, issues: list[int] | None = None,
         jobs: int | None = None) -> None:
    """Build ref_issues, ref_games and ref_duplicates from the issue files in data_dir/twic_weekly.

    The tables are always filled from scratch (they are derived from the raw files and, for the Olympiad
    flag, from the Olympiad tables). --rebuild also drops and recreates them, after a schema change."""
    import psycopg

    files = [(n, f) for n, f in issue_files(data_dir) if not issues or n in issues]
    if not files:
        sys.exit(f"no issue files in {data_dir / WEEKLY_DIR} (run download first)")
    index = read_issue_index(data_dir)
    jobs = jobs or max(1, min(6, (os.cpu_count() or 2) - 1))
    t0 = time.time()
    with psycopg.connect(dsn) as conn:
        create_ref_schema(conn, rebuild)
        conn.execute("TRUNCATE " + ", ".join(REF_TABLES))
        conn.execute(_LOAD_DDL)

        # 1. every game of every issue, copies included
        print(f"parsing {len(files)} issues ({files[0][0]}-{files[-1][0]}) on {jobs} processes ...", flush=True)
        issue_rows, n_games = [], 0
        tasks = [(n, f, index.get(n, {}).get("date")) for n, f in files]
        with conn.cursor() as cur:
            for k, res in enumerate(_imap_bounded(parse_issue, tasks, jobs), 1):
                with cur.copy(f"COPY ref_load ({', '.join(LOAD_COLUMNS)}) FROM STDIN") as cp:
                    for row in res["rows"]:
                        cp.write_row(row)
                n_games += len(res["rows"])
                issue_rows.append((res["issue"], res["issue_date"], res["file"], res["sha256"], len(res["rows"]),
                                   res["cp1252_lines"]))
                if res["cp1252_lines"]:
                    print(f"  issue {res['issue']}: {res['cp1252_lines']} lines read as cp1252 (not UTF-8)")
                if k % 50 == 0:
                    print(f"  {k} issues, {n_games:,} games ({time.time() - t0:.0f}s)", flush=True)
        with conn.cursor() as cur, cur.copy("COPY ref_issues (issue, issue_date, file, sha256, n_games, cp1252_lines) FROM STDIN") as cp:
            for row in issue_rows:
                cp.write_row(row)
        print(f"  {n_games:,} games in {len(files)} issues ({time.time() - t0:.0f}s)", flush=True)
        conn.execute("ANALYZE ref_load")

        # 2. copies of the same game in several issues
        print("finding copies ...", flush=True)
        dups, rematches = [], []
        for day_rows in _dedupe_rows(conn):
            day_dups = find_duplicates(day_rows)
            dups += day_dups
            rematches += same_day_rematches(day_rows, {d for d, _, _ in day_dups})
        conn.execute("CREATE TEMP TABLE ref_dup (dup_id bigint PRIMARY KEY, kept_id bigint, rule text) ON COMMIT DROP")
        with conn.cursor() as cur, cur.copy("COPY ref_dup FROM STDIN") as cp:
            for row in dups:
                cp.write_row(row)
        conn.execute("ANALYZE ref_dup")
        conn.execute("CREATE TEMP TABLE ref_rematch (id bigint PRIMARY KEY) ON COMMIT DROP")
        with conn.cursor() as cur, cur.copy("COPY ref_rematch FROM STDIN") as cp:
            for i in rematches:
                cp.write_row((i,))
        rules = collections.Counter(r for _, _, r in dups)
        print(f"  {len(dups):,} copies left out ({dict(rules)}) ({time.time() - t0:.0f}s)", flush=True)

        # 3. event classes
        print("classifying events ...", flush=True)
        summaries = _event_summaries(conn)
        conn.execute("""CREATE TEMP TABLE ref_class (event_k text, site_k text, event_date_k date, team_event boolean,
                            time_class text, online boolean, simul boolean, blindfold boolean, variant boolean,
                            event_type text, class_rule text) ON COMMIT DROP""")
        with conn.cursor() as cur, cur.copy("COPY ref_class FROM STDIN") as cp:
            for (event, site, event_date), s in summaries.items():
                c = classify_event(s)
                cp.write_row((event or "", site or "", event_date or date(1, 1, 1), c.team_event, c.time_class,
                              c.online, c.simul, c.blindfold, c.variant, c.event_type, c.rule))
        conn.execute("ANALYZE ref_class")
        print(f"  {len(summaries):,} events ({time.time() - t0:.0f}s)", flush=True)

        # 4. the table, one row per game
        print("writing ref_games ...", flush=True)
        cols = [c for c in LOAD_COLUMNS if c != "pgn"]
        conn.execute("""CREATE TEMP TABLE ref_cp ON COMMIT DROP AS
                        SELECT d.kept_id, count(*) + 1 AS n_copies, min(l.issue) AS min_issue
                        FROM ref_dup d JOIN ref_load l ON l.id = d.dup_id GROUP BY d.kept_id""")
        conn.execute("ALTER TABLE ref_cp ADD PRIMARY KEY (kept_id)")
        conn.execute("ANALYZE ref_cp")
        # Whole-table joins: the planner misjudges the join on the COALESCE'd event key and picks a nested loop,
        # which rescans the inner side once per game (hours on the full set). Hash joins take a minute.
        conn.execute("SET LOCAL enable_nestloop = off")
        conn.execute(f"""
            INSERT INTO ref_games (ref_game_id, first_issue, n_copies, {', '.join(cols)}, team_event, time_class,
                                   online, simul, blindfold, variant, event_type, class_rule, classical_individual, pgn)
            SELECT l.id, LEAST(l.issue, cp.min_issue), COALESCE(cp.n_copies, 1), {', '.join('l.' + c for c in cols)},
                   k.team_event, k.time_class, k.online, k.simul, k.blindfold, k.variant OR l.setup, k.event_type,
                   k.class_rule,
                   NOT k.team_event AND k.time_class = 'classical' AND NOT k.online AND NOT k.simul
                       AND NOT k.blindfold AND NOT (k.variant OR l.setup),
                   l.pgn
            FROM ref_load l
            JOIN ref_class k ON k.event_k = COALESCE(l.event, '') AND k.site_k = COALESCE(l.site, '')
                            AND k.event_date_k = COALESCE(l.event_date, DATE '0001-01-01')
            LEFT JOIN ref_cp cp ON cp.kept_id = l.id
            WHERE NOT EXISTS (SELECT 1 FROM ref_dup d WHERE d.dup_id = l.id)""")
        # tiebreak games inside events classed classical: rapid (or blitz), game by game
        n_rematch = conn.execute("""
            UPDATE ref_games g SET time_class = 'rapid', classical_individual = false,
                   event_type = CASE WHEN g.team_event THEN 'team rapid' ELSE 'individual rapid' END,
                   class_rule = g.class_rule || ' game:rematch'
            FROM ref_rematch r WHERE g.ref_game_id = r.id AND g.time_class = 'classical'""").rowcount
        print(f"  {n_rematch:,} games of players meeting twice on one day in a classical event: rapid", flush=True)
        conn.execute("""INSERT INTO ref_duplicates (kept_ref_game_id, issue, game_no, rule)
                        SELECT d.kept_id, l.issue, l.game_no, d.rule FROM ref_dup d JOIN ref_load l ON l.id = d.dup_id""")
        conn.execute("""UPDATE ref_issues i SET n_kept = COALESCE(k.n, 0)
                        FROM ref_issues i2 LEFT JOIN (SELECT issue, count(*) AS n FROM ref_games GROUP BY issue) k
                             ON k.issue = i2.issue
                        WHERE i2.issue = i.issue""")
        conn.execute("RESET enable_nestloop")
        conn.execute("DROP TABLE ref_load")
        conn.execute(REF_INDEXES)
        print(f"  done ({time.time() - t0:.0f}s)", flush=True)

        # 5. the Olympiad games themselves
        n_oly = flag_olympiad(conn)
        print(f"  {n_oly:,} games flagged as games of the Olympiad database")
        conn.commit()
        conn.execute("ANALYZE ref_games")
        kept = conn.execute("SELECT count(*), count(*) FILTER (WHERE classical_individual) FROM ref_games").fetchone()
    print(f"load complete: {kept[0]:,} games ({kept[1]:,} classical individual) in {time.time() - t0:.0f}s")


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------
REPORT_QUERIES = [
    ("Games per year (date of the game, else of the event)", """
        SELECT COALESCE(extract(year FROM COALESCE(date, event_date))::int::text, 'undated') AS year,
               count(*) AS games,
               round(avg((white_elo IS NOT NULL AND black_elo IS NOT NULL)::int), 3) AS both_rated,
               round(avg((white_fide_id IS NOT NULL AND black_fide_id IS NOT NULL)::int), 3) AS both_fide_ids,
               count(*) FILTER (WHERE classical_individual) AS classical_indiv,
               round(avg(COALESCE(white_elo >= 2400 AND black_elo >= 2400, false)::int)
                     FILTER (WHERE classical_individual), 3) AS ci_both_2400,
               count(*) FILTER (WHERE classical_individual AND white_elo >= 2400 AND black_elo >= 2400) AS ci_both_2400_n
        FROM ref_games GROUP BY 1 ORDER BY 1"""),
    ("All years", """
        SELECT count(*) AS games,
               round(avg((white_elo IS NOT NULL AND black_elo IS NOT NULL)::int), 3) AS both_rated,
               round(avg((white_fide_id IS NOT NULL AND black_fide_id IS NOT NULL)::int), 3) AS both_fide_ids,
               count(*) FILTER (WHERE classical_individual) AS classical_indiv,
               round(avg(COALESCE(white_elo >= 2400 AND black_elo >= 2400, false)::int)
                     FILTER (WHERE classical_individual), 3) AS ci_both_2400,
               count(*) FILTER (WHERE classical_individual AND white_elo >= 2400 AND black_elo >= 2400) AS ci_both_2400_n,
               count(*) FILTER (WHERE date IS NULL) AS no_full_date
        FROM ref_games"""),
    ("Event classes", """
        SELECT event_type, online, simul, blindfold, variant, count(*) AS games,
               count(DISTINCT (event, site, event_date)) AS events
        FROM ref_games GROUP BY 1, 2, 3, 4, 5 ORDER BY games DESC"""),
    ("Rule that set the time class", """
        SELECT COALESCE(substring(class_rule FROM 'game:(\\S+)'), substring(class_rule FROM 'time:(\\S+)')) AS time_rule,
               time_class, count(*) AS games,
               count(DISTINCT (event, site, event_date)) AS events
        FROM ref_games GROUP BY 1, 2 ORDER BY games DESC"""),
    ("Rule that set team / individual", """
        SELECT substring(class_rule FROM 'team:(\\S+)') AS team_rule, team_event, count(*) AS games,
               count(DISTINCT (event, site, event_date)) AS events
        FROM ref_games GROUP BY 1, 2 ORDER BY games DESC"""),
    ("Copies left out", """
        SELECT rule, count(*) AS copies FROM ref_duplicates GROUP BY 1
        UNION ALL SELECT 'total', count(*) FROM ref_duplicates
        UNION ALL SELECT 'games in the files', sum(n_games) FROM ref_issues"""),
    ("Olympiad games found in the weekly issues", """
        WITH f AS (SELECT olympiad_year, olympiad_section, count(*) AS n FROM ref_games WHERE is_olympiad GROUP BY 1, 2)
        SELECT e.year, e.section, count(*) AS db_games, COALESCE(min(f.n), 0) AS flagged
        FROM events e JOIN matches m USING (event_id) JOIN games g USING (match_id)
        LEFT JOIN f ON f.olympiad_year = e.year AND f.olympiad_section = e.section
        GROUP BY e.event_id, e.year, e.section ORDER BY 1, 2"""),
    ("Games with 'Olympiad' in the event name that are not in the database", """
        SELECT event, min(COALESCE(date, event_date)) AS first_day, count(*) AS games, bool_or(team_event) AS team
        FROM ref_games WHERE event ~* 'olymp|olimp' AND NOT is_olympiad
        GROUP BY event ORDER BY games DESC LIMIT 25"""),
    ("Olympiad start dates (events.start_date against the earliest Date tag of the round-1 games)", """
        WITH r1 AS (
            SELECT m.event_id,
                   min(to_date(substring(g.twic_pgn FROM '\\[Date "(\\d{4}\\.\\d{2}\\.\\d{2})"\\]'), 'YYYY.MM.DD')) AS round1_first_date
            FROM games g JOIN matches m USING (match_id) WHERE m.round = 1 GROUP BY m.event_id)
        SELECT e.year, e.section, e.start_date, r1.round1_first_date,
               e.start_date IS NOT NULL AND e.start_date = r1.round1_first_date AS same
        FROM events e LEFT JOIN r1 USING (event_id) ORDER BY 1, 2"""),
]


def _print_table(title: str, cols: list[str], rows: list[tuple], markdown: bool) -> None:
    def show(v, col):
        if v is None:
            return ""
        if isinstance(v, int) and not isinstance(v, bool) and not col.endswith(("year", "issue")):
            return f"{v:,}"
        return str(v)
    cells = [[show(v, c) for v, c in zip(r, cols)] for r in rows]
    print(f"\n{'### ' if markdown else ''}{title}\n")
    if markdown:
        print("| " + " | ".join(cols) + " |")
        print("|" + "|".join("---" for _ in cols) + "|")
        for r in cells:
            print("| " + " | ".join(r) + " |")
        return
    widths = [max(len(x) for x in [c] + [r[i] for r in cells]) for i, c in enumerate(cols)]
    print("  ".join(c.rjust(w) for c, w in zip(cols, widths)))
    for r in cells:
        print("  ".join(x.rjust(w) for x, w in zip(r, widths)))


def report(dsn: str, data_dir: Path = DATA_DIR, markdown: bool = False) -> None:
    import psycopg
    with psycopg.connect(dsn) as conn:
        have_oly = conn.execute("SELECT to_regclass('events') IS NOT NULL").fetchone()[0]
        for title, sql in REPORT_QUERIES:
            if not have_oly and ("events e" in sql):
                continue
            cur = conn.execute(sql)
            _print_table(title, [d.name for d in cur.description], cur.fetchall(), markdown)
        issues = [r[0] for r in conn.execute("SELECT issue FROM ref_issues ORDER BY issue")]
        enc = conn.execute("SELECT count(*), sum(cp1252_lines) FROM ref_issues WHERE cp1252_lines > 0").fetchone()
    if issues:
        gaps = sorted(set(range(issues[0], issues[-1] + 1)) - set(issues))
        print(f"\nIssues loaded: {len(issues)} ({issues[0]}-{issues[-1]}); missing in that range: {gaps or 'none'}")
    manifest = data_dir / MANIFEST_NAME
    if manifest.exists():
        missing = json.loads(manifest.read_text()).get("missing", {})
        for n, why in missing.items():
            print(f"  issue {n}: {why}")
    print(f"Issues with lines that are not UTF-8: {enc[0]} ({enc[1] or 0} lines read as cp1252)")


# ---------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["download", "load", "report"])
    ap.add_argument("--dsn", default=os.environ.get("DATABASE_URL"), help="PostgreSQL connection string")
    ap.add_argument("--data-dir", default=str(DATA_DIR))
    ap.add_argument("--force", action="store_true", help="download: fetch files that already exist again")
    ap.add_argument("--from-issue", type=int, help="download: first issue (default 920)")
    ap.add_argument("--to-issue", type=int, help="download: last issue (default: the latest listed)")
    ap.add_argument("--rebuild", action="store_true", help="load: drop and recreate the ref_* tables (after a schema change)")
    ap.add_argument("--issues", type=int, nargs="*", help="load: only these issues (for testing; the tables then hold only them)")
    ap.add_argument("--jobs", type=int, help="load: parallel parsing processes (default: CPUs - 1, at most 6)")
    ap.add_argument("--markdown", action="store_true", help="report: print Markdown tables")
    a = ap.parse_args(argv)
    data_dir = Path(a.data_dir)
    if a.command == "download":
        download(data_dir, a.force, a.from_issue, a.to_issue)
        return
    if not a.dsn:
        ap.error("--dsn or DATABASE_URL is required")
    if a.command == "load":
        load(a.dsn, data_dir, a.rebuild, a.issues, a.jobs)
    if a.command in ("load", "report"):
        report(a.dsn, data_dir, a.markdown)


if __name__ == "__main__":
    main()
