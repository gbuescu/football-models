# -*- coding: utf-8 -*-
"""Premier League model, refined from regular_prediction_model.py.

Runs in two stages. Stage one pulls every finished match of the completed
season and reports the league-wide splits, the final table rebuilt from the
match record, per-team home and away breakdowns, and the common scorelines.
Stage two fits Dixon-Coles ratings on those matches
plus the current season's finished ones (time-decay makes this season count most)
and predicts the API's scheduled fixtures for the next DAYS_AHEAD days (--days N),
unless FIXTURES lists specific games. No file is written unless you ask
for one: --export-csv NAME_matches.csv puts the completed season's matches in a new
file and never replaces an existing one. It is for local use. Every row names the
source, which is not permission to redistribute the data.

What this adds over the standard model: the stage one analysis, a half-time model
built from the free tier's half-time scores, a negative binomial on corner totals,
and the guarded name resolution described below. Promoted sides start from a prior
measured on past sides promoted to the Premier League, where the standard model has
one generic newcomer prior. Time-decay weighting and sample-size shrinkage are the
same in both. Home advantage is the season's own home/away goal split, applied once
(docs/MODEL_CHANGES.md).

The rebuilt table is the fetch sanity check. Arsenal should come out champions
for 2025-26, with West Ham, Burnley and Wolves in the bottom three. If the
champions are wrong, the pull is broken and nothing below it is worth reading.

Two things that look like fussiness but are not:

Season keys. football-data.org keys a season by its starting year, so 2025 is
2025-26. Requesting without the season parameter returns the current season,
which in August has no finished matches and quietly leaves every team on a
neutral 1.0 rating. Hence the season is always passed explicitly, worked out
from today's date (current_season).

Name resolution. Token matching is genuinely dangerous in this league.
"Manchester United" shares 'united' with Leeds United, and both Coventry City
and Hull City share 'city' with Manchester City. Matched naively, Coventry
City resolved to Man City, which would have rated a promoted club as the best
side in the division and still printed RELIABLE. Three guards prevent that:
promoted clubs never reach token matching (they resolve by alias or exact name
to their current-season data, or else go to the prior), an explicit ALIASES
table does the real work, and a match on a weak token alone is rejected rather
than guessed. All three are load-bearing.
"""

import argparse
import csv
import io
import json
import math
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from collections import defaultdict, Counter
from datetime import date, datetime, timedelta, timezone
from http.client import responses


def _clean_key(var, value):
    """Trim a key; "" if it is blank or still the placeholder. A malformed key stops the
    script, and is never repeated: urllib's own error would quote it in full."""
    value = (value or "").strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1].strip()
    if not value or re.match(r"(?i)your[_-]", value):
        return ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
        raise SystemExit(
            var + " is set, but it is not a valid key (value not shown).\n"
            "  Check for spaces, line breaks, stray quotes or anything after the key."
        )
    return value


def _load_api_key(var="FOOTBALL_DATA_KEY", required=True):
    """Read a key from the environment, falling back to a local .env file.
    Parsed by hand rather than with python-dotenv to keep the script
    dependency-free. Never hardcode a key here: see .env.example."""
    val = _clean_key(var, os.environ.get(var))
    if val:
        return val
    here = os.path.dirname(os.path.abspath(__file__))
    for path in (os.path.join(here, ".env"), os.path.join(here, os.pardir, ".env")):
        try:
            with open(path, encoding="utf-8-sig") as fh:
                for line in fh:
                    line = line.strip()
                    if line.startswith(var + "="):
                        val = _clean_key(var, line.split("=", 1)[1])
                        if val or not required:
                            return val
        except UnicodeDecodeError:
            raise SystemExit(".env could not be read: save it as plain UTF-8 text.") from None
        except OSError:
            continue
    if not required:
        return ""
    raise SystemExit(
        var + " is not set.\n"
        "  export " + var + "=your_key   (or: cp .env.example .env and edit it)\n"
        "  Free key: https://www.football-data.org/client/register"
    )


def current_season(today=None):
    """Starting year of the season in progress, as football-data.org keys seasons
    (2026 = 2026-27). From June the next season counts as current: the last one is
    over and the new one has no finished matches yet. Assumes an August-May season."""
    today = today or date.today()
    return today.year if today.month >= 6 else today.year - 1


API_KEY  = None   # read at the first request (api_get), so importing this file needs no key
BASE_URL    = "https://api.football-data.org/v4"
COMPETITION = "PL"           # Premier League (free tier)

# Seasons follow today's date (current_season): SEASON is the last completed one and
# CURRENT the one in progress. To analyse an older season, pin it, e.g. SEASON = 2024.
SEASON      = current_season() - 1   # last completed season (starting year: 2025 = 2025-26)
CURRENT     = SEASON + 1             # season in progress: its finished matches are fitted too
DAYS_AHEAD  = 7              # fixture window in days; override with --days N
FETCH_LIMIT = 400            # a 20-team season is exactly 380, with margin added
MIN_MATCHES = 40             # below this the ratings are meaningless

# Home advantage is not a constant here: the season's own (decay-weighted) home and
# away goal averages already carry it, so it is applied exactly once. A hand-set
# HOME_ADV used to multiply on top and double-count it (docs/MODEL_CHANGES.md).
DECAY       = 0.0035         # time-decay, so late-season form outweighs August (origin not documented)
# Dixon-Coles low-score correction, fixed rather than refitted on each run. 0 means no
# correction (docs/MODEL_CHANGES.md). It stays at 0 after an unpublished walk-forward check
# on openfootball results, 2020-21 to 2025-26: no other fixed value was reliably better, and
# nor was refitting. fit_rho() still runs, and its result is printed for information only.
RHO         = 0.0
# Shrink of each 1X2 probability toward 0.5 (0 = off). It used to be 0.08, which makes every
# favourite less confident (docs/MODEL_CHANGES.md). It stays off after the same check: no
# strength tried was reliably better, for full-time or half-time prices.
ONE_X_TWO_SHRINK = 0.0

# Promoted sides have no top-flight record to fit against. Attack below 1 means
# scores less than league average, defence above 1 means concedes more. The values are
# first-season goals scored / conceded per game vs the league average, 2019-20 to 2025-26
# (21 sides promoted to the PL; was a judgment-call 0.80/1.20). They are
# reproduced by tools/recalculate_priors.py from openfootball/england at commit
# cfb3b0c1c229263591b0cf8d6f95b5d8657d0c8d. Method and limits, including what is
# not known about that data's own sources: docs/PARAMETER_PROVENANCE.md.
# A promoted side starts here and is shrunk toward a target that fades from this
# prior to league average as it plays (docs/MODEL_CHANGES.md). PRIOR_GAMES = 5 is a
# defensible choice within a fairly flat range, not a proven optimum.
PROMOTED_ATT = 0.69
PROMOTED_DEF = 1.25
PRIOR_GAMES  = 5      # the prior is worth about this many games of the side's own results
# Hand-typed FIXTURES only: these display names never reach token matching. API
# fixtures need no list, since a name with no exact match is a side with no match
# yet. Update it each summer if you type fixtures in by hand.
PROMOTED     = {"Coventry City", "Ipswich Town", "Hull City"}   # up for 2026-27

EXPORT_CSV   = None   # no file unless you ask for one: --export-csv NAME_matches.csv
SOURCE       = "Football data provided by the Football-Data.org API"   # in every exported row

# Corner settings: rough values whose exact origin is not documented.
CORNER_BASE       = 5.1    # about 10.2 in total, the league's rough long-run average
                           # (no source is documented for that). Without corner counts two average
                           # sides get 5.1 x 1.10 + 5.1 = 10.71, since HOME_CORNER_ADV is applied too
CORNER_PROXY_BETA = 0.6    # damping when deriving corner form from goal form
HOME_CORNER_ADV   = 1.10   # home sides win slightly more corners
CORNER_DISPERSION = 1.25   # variance/mean for corner totals, re-estimated
                           # from data when real corner counts are available
CORNER_DATA       = []     # optional override: ("Arsenal","Chelsea",7,4,"2026-05-01")

# Fixtures come from the API: every scheduled match in the next DAYS_AHEAD days
# (override with --days N). To predict specific games instead, list them here,
# e.g. ("Arsenal", "Chelsea", "Sat 17 Oct 15:00"); names go through resolve().
FIXTURES = []

# Display name -> the spellings football-data.org might use, best guess first.
ALIASES = {
    "Manchester United":      ["Man United", "Man Utd", "Manchester United"],
    "Manchester City":        ["Man City", "Manchester City"],
    "Tottenham Hotspur":      ["Tottenham", "Spurs", "Tottenham Hotspur"],
    "Newcastle United":       ["Newcastle", "Newcastle United"],
    "Nottingham Forest":      ["Nottingham", "Nott'm Forest", "Nottingham Forest"],
    "Brighton & Hove Albion": ["Brighton Hove", "Brighton", "Brighton & Hove Albion"],
    "AFC Bournemouth":        ["Bournemouth", "AFC Bournemouth"],
    "Leeds United":           ["Leeds United", "Leeds"],
    "Crystal Palace":         ["Crystal Palace"],
    "Aston Villa":            ["Aston Villa"],
    "West Ham United":        ["West Ham", "West Ham United"],
    "Wolverhampton Wanderers":["Wolverhampton", "Wolves"],
    "Coventry City":          ["Coventry City", "Coventry"],
    "Hull City":              ["Hull City", "Hull"],
    "Ipswich Town":           ["Ipswich Town", "Ipswich"],
}


TIMEOUT = 30   # seconds to wait for the API before giving up


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Follow no redirect: urllib would send the API key on to whatever host it names."""
    def http_error_302(self, req, fp, code, msg, headers):
        return None
    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


def _open(req, _opener=urllib.request.build_opener(_NoRedirect)):
    """Send a request that carries an API key -> the answer, read as JSON.
    A server can repeat the key in its reason, headers or body, so an error keeps only the
    status code or the kind of error, in our own words, and never the original error."""
    try:
        with _opener.open(req, timeout=TIMEOUT) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        e.close()
        if 300 <= e.code < 400:
            error = RuntimeError(f"the API answered with a redirect (HTTP {e.code}); it was not followed, "
                                 "so the key went nowhere else")
        else:
            reset = e.headers.get("X-RequestCounter-Reset")
            if reset is not None:   # keep a plain number of seconds; "" stands for anything else
                reset = str(reset).strip()
                reset = reset if re.fullmatch("[0-9]{1,4}", reset) else ""
            error = urllib.error.HTTPError("", e.code, responses.get(e.code, "unknown status"),
                                           {"X-RequestCounter-Reset": reset}, None)
    except Exception as e:
        cause = e.reason if isinstance(getattr(e, "reason", None), Exception) else e
        error = (TimeoutError("the request timed out") if isinstance(cause, TimeoutError) else
                 RuntimeError(f"no usable answer from the API ({type(cause).__name__})"))
    raise error   # only here: raised above, it would carry the original error along


def api_get(endpoint, params=None):
    global API_KEY
    if API_KEY is None:
        API_KEY = _load_api_key()
    url = f"{BASE_URL}{endpoint}"
    if params:
        url += "?" + "&".join(f"{k}={v}" for k, v in params.items())
    req = urllib.request.Request(url, headers={"X-Auth-Token": API_KEY})
    try:
        return _open(req)
    except urllib.error.HTTPError as e:
        if e.code != 429:
            raise
        if e.headers.get("X-RequestCounter-Reset") == "":
            raise RuntimeError("the API's rate limit was reached (HTTP 429) and its reset time is not usable; "
                               "not retried") from None
        # Over the free tier's 10 requests a minute: wait for the counter to reset and
        # retry once, rather than silently fitting without a season.
        wait = int(e.headers.get("X-RequestCounter-Reset") or 60) + 1
        print(f"  [rate limit] waiting {wait}s...")
        time.sleep(wait)
        return _open(req)


OPTIONS  = {}   # what the command line asked for (options block at the end of this file)
MAX_DAYS = 30   # the longest fixture window that --days accepts


def read_options(args, checks):
    """The command line -> only what was given, e.g. {"days": 14}. checks: {option: the function
    that checks its value}. Anything unknown, repeated or unusable ends the run with a usage message."""
    parser = argparse.ArgumentParser(allow_abbrev=False)
    for option, check in checks.items():
        parser.add_argument(option, type=check, action="append", help=check.__doc__)
    given = {name: values for name, values in vars(parser.parse_args(args)).items() if values}
    for name, values in given.items():
        if len(values) > 1:
            parser.error(f"argument --{name.replace('_', '-')}: given more than once")
    return {name: values[0] for name, values in given.items()}


def _days(text):
    """how many days ahead to look for fixtures, 1 to 30"""
    if re.fullmatch("[0-9]{1,2}", text) and 1 <= int(text) <= MAX_DAYS:
        return int(text)
    raise argparse.ArgumentTypeError(f"needs a whole number from 1 to {MAX_DAYS}")


def _malformed(where, field, problem):
    """The error for an answer that arrived but cannot be right. It names our own request and the
    field, and never the value: a server could have put anything there, the API key included."""
    return RuntimeError(f"unusable answer from the API ({where}): {field} {problem} (value not shown)")


def _matches(data, where, key="matches"):
    """The list of matches in an answer; every entry is an object."""
    if not isinstance(data, dict):
        raise _malformed(where, "the answer", "is not an object")
    found = data.get(key)
    if not isinstance(found, list):
        raise _malformed(where, key, "is missing or not a list")
    for i, entry in enumerate(found, 1):
        if not isinstance(entry, dict):
            raise _malformed(where, f"{key} entry {i}", "is not an object")
    return found


def _part(whole, field, where):
    """The object at the end of a field path such as score.fullTime; {} if it is missing or null."""
    part = whole.get(field.split(".")[-1])
    if part is None:
        return {}
    if not isinstance(part, dict):
        raise _malformed(where, field, "is not an object")
    return part


def _count(value, where, field):
    """A whole number, 0 or more -> int. 2.0 and "2" count as 2, as they always have."""
    number = None
    if type(value) is int or type(value) is float and value.is_integer():   # True, nan and inf are neither
        number = int(value)
    elif isinstance(value, str) and re.fullmatch(r"\s*[0-9]+\s*", value):
        try:
            number = int(value)
        except ValueError:   # more digits than Python converts
            pass
    if number is None or number < 0:
        raise _malformed(where, field, "is not a whole number of 0 or more")
    return number


def _team(match, side, where, needed=False):
    """shortName, or else name, of one side. None if it has neither (a tie not drawn yet), which is
    an error where the side is needed: a match that was played has two teams."""
    team, found = _part(match, side, where), None
    for key in ("name", "shortName"):   # shortName last, so it wins
        name = team.get(key)
        if name is None or name == "":
            continue
        if not isinstance(name, str) or not name.strip():
            raise _malformed(where, f"{side}.{key}", "is not a name")
        found = name
    if needed and found is None:
        raise _malformed(where, side, "has no name")
    return found


def _moment(value, where, field):
    """A date and time as the API writes it, such as 2026-01-05T15:00:00Z -> datetime in local time."""
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone()
        except (ValueError, OverflowError, OSError):   # its text would repeat the value
            pass
    raise _malformed(where, field, "is not a date and time")


def _goals(value, where, field):
    """The goals of one side in a score -> int. Text is refused, "2" as well: the API documents
    that a score is an integer and not a string."""
    if value is None:
        raise _malformed(where, field, "is missing")
    if isinstance(value, str):
        raise _malformed(where, field, "is text and not a number")
    return _count(value, where, field)


def _full_time(match, where):
    """(home, away) goals at full time. None for a match without a result: its status says that it is
    not finished, or it was awarded without a score. A finished match without both scores is an error,
    and so is an unknown status: left out quietly, the match would be missing from the data."""
    status = match.get("status")
    if status in ("SCHEDULED", "TIMED", "IN_PLAY", "PAUSED", "EXTRA_TIME", "PENALTY_SHOOTOUT",
                  "SUSPENDED", "POSTPONED", "CANCELLED"):
        return None
    if status not in ("FINISHED", "AWARDED"):
        raise _malformed(where, "status", "is not one that the API documents")
    score = _part(_part(match, "score", where), "score.fullTime", where)
    home, away = score.get("home"), score.get("away")
    if status == "AWARDED" and home is None and away is None:
        return None
    return _goals(home, where, "score.fullTime.home"), _goals(away, where, "score.fullTime.away")


def fetch_season(competition, season, limit=FETCH_LIMIT):
    """Every finished match of one season, with every field the feed exposes.
    -> [{home, away, hg, ag, hth, hta, date, matchday}, ...]"""
    try:
        data = api_get(f"/competitions/{competition}/matches",
                       {"status": "FINISHED", "season": season, "limit": limit})
    except Exception as e:
        print(f"  [{competition} {season}] API error: {e}")
        return []
    label = f"{competition} {season}"
    raw = _matches(data, label)
    if len(raw) >= limit:
        print(f"  [warn] hit the {limit}-match limit -- results may be truncated.")
    out = []
    for i, m in enumerate(raw, 1):
        where = f"{label}, match {i}"
        goals = _full_time(m, where)
        if goals is None:
            continue
        hg, ag = goals
        ht = _part(_part(m, "score", where), "score.halfTime", where)
        hth, hta, matchday = ht.get("home"), ht.get("away"), m.get("matchday")
        _moment(m.get("utcDate"), where, "utcDate")   # only checked: the text itself is kept
        out.append({
            "home":     _team(m, "homeTeam", where, needed=True),
            "away":     _team(m, "awayTeam", where, needed=True),
            "hg":       hg,
            "ag":       ag,
            "hth":      None if hth is None else _goals(hth, where, "score.halfTime.home"),
            "hta":      None if hta is None else _goals(hta, where, "score.halfTime.away"),
            "date":     m["utcDate"],
            "matchday": None if matchday is None else _count(matchday, where, "matchday"),
        })
    out.sort(key=lambda x: x["date"])
    print(f"  [{competition} {season}-{season+1}] {len(out)} finished matches fetched.")
    return out


def days_ahead():
    """--days N on the command line, else DAYS_AHEAD."""
    return OPTIONS.get("days", DAYS_AHEAD)


def fetch_fixtures(competition, days):
    """Scheduled matches from today through `days` days ahead -> [(home, away,
    kickoff), ...], kickoff in local time. Names are the API's own, so they resolve
    exactly against the fitted data."""
    start = datetime.now(timezone.utc).date()
    try:
        data = api_get(f"/competitions/{competition}/matches",
                       {"dateFrom": start.isoformat(),
                        "dateTo": (start + timedelta(days=days)).isoformat()})
    except Exception as e:
        print(f"  [{competition} fixtures] API error: {e}")
        return []
    label = f"{competition} fixtures"
    out = []
    for i, m in enumerate(_matches(data, label), 1):
        if m.get("status") not in ("SCHEDULED", "TIMED"):
            continue
        where = f"{label}, match {i}"
        home, away = _team(m, "homeTeam", where), _team(m, "awayTeam", where)
        if not home or not away:
            continue
        ko = _moment(m.get("utcDate"), where, "utcDate")
        out.append((home, away, ko.strftime("%a %d %b %H:%M")))
    print(f"  [{competition}] {len(out)} scheduled fixtures in the next {days} days.")
    return out


def _csv_name(text):
    """also write last season's matches to this new file; its name must end in _matches.csv. For
    local use: naming the source is not permission to redistribute the data"""
    if len(text) > 100 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*_matches\.csv", text):
        raise argparse.ArgumentTypeError("needs a plain file name that ends in _matches.csv")
    if os.path.lexists(text):
        raise argparse.ArgumentTypeError("a file with that name exists already, and it is not replaced")
    return text


def export_csv(recs, path):
    """Write the matches to a new file, each row with its source. Does nothing without a path. An
    existing file is never replaced, and a problem is reported without stopping the predictions."""
    if not path:
        return
    if not recs:
        print("  [export] No matches to export: no file was written.")
        return
    cols = ["matchday", "date", "home", "away", "hg", "ag", "hth", "hta", "source"]
    text, created = io.StringIO(newline=""), False
    w = csv.DictWriter(text, fieldnames=cols, extrasaction="ignore")
    w.writeheader()
    w.writerows({**r, "source": SOURCE} for r in recs)
    try:
        data = text.getvalue().encode("utf-8")   # everything is ready before the file exists
        with open(path, "xb") as f:
            created = True
            f.write(data)
    except (OSError, UnicodeError) as e:
        print(f"  [export] {path} could not be written ({type(e).__name__}). The predictions go on without it.")
        if created:   # only ever the unfinished file made here
            try:
                os.remove(path)
            except OSError:
                print(f"  [export] The unfinished {path} could not be removed: do not use it.")
        return
    print(f"  Exported {len(recs)} match records -> {path}")


def goals_view(recs):
    return [(r["home"], r["away"], r["hg"], r["ag"], r["date"]) for r in recs]


def halftime_view(recs):
    return [(r["home"], r["away"], int(r["hth"]), int(r["hta"]), r["date"])
            for r in recs if r["hth"] is not None and r["hta"] is not None]


def _blank():
    return {"pld": 0, "w": 0, "d": 0, "l": 0, "gf": 0, "ga": 0,
            "hw": 0, "hd": 0, "hl": 0, "hgf": 0, "hga": 0,
            "aw": 0, "ad": 0, "al": 0, "agf": 0, "aga": 0,
            "cs": 0, "fts": 0, "btts": 0, "o25": 0}


def analyse_season(recs):
    """Per-team breakdown of every match played."""
    T = defaultdict(_blank)
    for r in recs:
        h, a, hg, ag = r["home"], r["away"], r["hg"], r["ag"]
        H, A = T[h], T[a]
        H["pld"] += 1; A["pld"] += 1
        H["gf"] += hg; H["ga"] += ag; H["hgf"] += hg; H["hga"] += ag
        A["gf"] += ag; A["ga"] += hg; A["agf"] += ag; A["aga"] += hg
        if hg > ag:
            H["w"] += 1; H["hw"] += 1; A["l"] += 1; A["al"] += 1
        elif ag > hg:
            A["w"] += 1; A["aw"] += 1; H["l"] += 1; H["hl"] += 1
        else:
            H["d"] += 1; H["hd"] += 1; A["d"] += 1; A["ad"] += 1
        if ag == 0: H["cs"]  += 1
        if hg == 0: A["cs"]  += 1
        if hg == 0: H["fts"] += 1
        if ag == 0: A["fts"] += 1
        if hg >= 1 and ag >= 1:
            H["btts"] += 1; A["btts"] += 1
        if hg + ag >= 3:
            H["o25"] += 1; A["o25"] += 1
    for t in T:
        T[t]["pts"] = T[t]["w"] * 3 + T[t]["d"]
        T[t]["gd"]  = T[t]["gf"] - T[t]["ga"]
    return dict(T)


def print_season_report(recs, T):
    n   = len(recs)
    hw  = sum(1 for r in recs if r["hg"] > r["ag"])
    dr  = sum(1 for r in recs if r["hg"] == r["ag"])
    aw  = n - hw - dr
    gh  = sum(r["hg"] for r in recs)
    ga  = sum(r["ag"] for r in recs)
    o15 = sum(1 for r in recs if r["hg"] + r["ag"] >= 2)
    o25 = sum(1 for r in recs if r["hg"] + r["ag"] >= 3)
    o35 = sum(1 for r in recs if r["hg"] + r["ag"] >= 4)
    bt  = sum(1 for r in recs if r["hg"] >= 1 and r["ag"] >= 1)
    hv  = [r for r in recs if r["hth"] is not None and r["hta"] is not None]
    pc  = lambda x: f"{x/n*100:5.1f}%"

    print("=" * 78)
    print(f"  STAGE 1 -- ANALYSIS OF ALL {n} MATCHES, {SEASON}-{SEASON+1}")
    print("=" * 78)
    print(f"  Result split : Home {pc(hw)}   Draw {pc(dr)}   Away {pc(aw)}")
    print(f"  Goals        : {(gh+ga)/n:.2f}/game   home {gh/n:.2f}  away {ga/n:.2f}"
          f"   (home/away ratio {gh/max(ga,1):.2f}, applied once as home advantage)")
    print(f"  Over/Under   : O1.5 {pc(o15)}   O2.5 {pc(o25)}   O3.5 {pc(o35)}")
    print(f"  BTTS         : Yes {pc(bt)}   No {pc(n-bt)}")
    if hv:
        hg1 = sum(r["hth"] + r["hta"] for r in hv)
        nil = sum(1 for r in hv if r["hth"] == 0 and r["hta"] == 0)
        print(f"  Half-time    : {hg1/len(hv):.2f} goals/game "
              f"({hg1/max(gh+ga,1)*100:.0f}% of all goals before the break)   "
              f"HT 0-0 {nil/len(hv)*100:.1f}%   [{len(hv)} matches with HT data]")
    sc = Counter((r["hg"], r["ag"]) for r in recs).most_common(6)
    print("  Top scorelines: " + ", ".join(f"{i}-{j} ({c/n*100:.1f}%)" for (i, j), c in sc))
    print()

    order = sorted(T, key=lambda t: (-T[t]["pts"], -T[t]["gd"], -T[t]["gf"]))
    print("-" * 78)
    print(f"  FINAL TABLE {SEASON}-{SEASON+1}  (reconstructed from the match record)")
    print("-" * 78)
    print(f"  {'#':>2}  {'TEAM':<22}{'P':>3}{'W':>4}{'D':>3}{'L':>4}"
          f"{'GF':>5}{'GA':>4}{'GD':>5}{'PTS':>5}")
    for i, t in enumerate(order, 1):
        s = T[t]
        print(f"  {i:>2}  {t:<22}{s['pld']:>3}{s['w']:>4}{s['d']:>3}{s['l']:>4}"
              f"{s['gf']:>5}{s['ga']:>4}{s['gd']:>+5}{s['pts']:>5}")
    print()

    print("-" * 78)
    print("  HOME / AWAY SPLITS AND PER-TEAM RATES")
    print("-" * 78)
    print(f"  {'TEAM':<22}{'HOME WDL':>10}{'AWAY WDL':>10}{'GF/g':>7}{'GA/g':>7}"
          f"{'CS':>4}{'FTS':>5}{'BTTS':>7}{'O2.5':>7}")
    for t in order:
        s = T[t]
        home_rec = f"{s['hw']}-{s['hd']}-{s['hl']}"
        away_rec = f"{s['aw']}-{s['ad']}-{s['al']}"
        print(f"  {t:<22}{home_rec:>10}{away_rec:>10}"
              f"{s['gf']/s['pld']:>7.2f}{s['ga']/s['pld']:>7.2f}"
              f"{s['cs']:>4}{s['fts']:>5}"
              f"{s['btts']/s['pld']*100:>6.0f}%{s['o25']/s['pld']*100:>6.0f}%")
    print()


# Tokens that identify a club type rather than a club. A match on these alone
# means nothing: 'city' does not make Coventry into Manchester City.
WEAK      = {"city", "united", "town", "albion", "wanderers", "hotspur",
             "rovers", "county", "athletic", "afc", "fc"}
STOPWORDS = {"fc", "afc", "and", "the"}


def _flat(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii").lower()
    return "".join(ch for ch in s if ch.isalnum())


def _tokens(name):
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii").lower()
    s = "".join(ch if ch.isalnum() else " " for ch in s)
    return [t for t in s.split() if t and t not in STOPWORDS]


def resolve(name, data_teams, exact_only=False):
    """-> (api_name | None, how). Aliases and exact names do the real work;
    promoted clubs never reach token matching; weak-token-only matches are
    rejected, never guessed. exact_only: the names come from the API, so one with
    no exact match is a side with no match yet (promoted), not a spelling to guess."""
    flat = {}
    for t in data_teams:
        flat.setdefault(_flat(t), t)
    for cand in ALIASES.get(name, []) + [name]:
        hit = flat.get(_flat(cand))
        if hit:
            return hit, "alias"
    if name in PROMOTED or exact_only:
        return None, "promoted"
    qt = _tokens(name)
    scored = []
    for t in data_teams:
        ct = set(_tokens(t))
        s = sum(1.0 if tok not in WEAK else 0.15 for tok in qt if tok in ct)
        if s > 0:
            scored.append((s, t))
    if not scored:
        return None, "no match"
    scored.sort(key=lambda x: -x[0])
    if scored[0][0] < 1.0:
        return None, f"weak-token-only ({scored[0][1]}) -- REJECTED"
    if len(scored) > 1 and abs(scored[0][0] - scored[1][0]) < 1e-9:
        return None, f"AMBIGUOUS ({scored[0][1]} / {scored[1][1]})"
    return scored[0][1], "token"


def auto_shrinkage(n_matches):
    if   n_matches < 100:  return 0.12
    elif n_matches < 200:  return 0.08
    elif n_matches < 300:  return 0.05
    else:                  return 0.03


def fit_team_ratings(matches, home_advantage=1.0, n_iter=300, lr=0.01,
                     decay=DECAY, shrinkage=None, label="", priors=None):
    """matches: [(home, away, home_count, away_count, date), ...]
    Counts are goals, half-time goals or corners -- same machinery either way.
    priors: {team: (attack, defence)} for promoted sides. Such a side starts at its
    prior and is shrunk toward a target fading from it to 1.0 over PRIOR_GAMES games;
    everyone else is shrunk toward 1.0 as before."""
    if shrinkage is None:
        shrinkage = auto_shrinkage(len(matches))
        print(f"  {label}shrinkage {shrinkage} on {len(matches)} matches")
    teams = set()
    for h, a, _, _, _ in matches:
        teams.add(h); teams.add(a)
    ms = sorted(matches, key=lambda x: x[4])
    n = len(ms)
    weights = [math.exp(-decay * (n - 1 - i)) for i in range(n)]
    avg_home = sum(w * hg for (_, _, hg, _, _), w in zip(ms, weights)) / sum(weights)
    avg_away = sum(w * ag for (_, _, _, ag, _), w in zip(ms, weights)) / sum(weights)
    team_matches = defaultdict(float)
    for (h, a, _, _, _), w in zip(ms, weights):
        team_matches[h] += w; team_matches[a] += w
    priors = priors or {}
    fade = {t: PRIOR_GAMES / (PRIOR_GAMES + team_matches[t]) for t in teams}
    a_tgt = {t: 1 + (priors.get(t, (1.0, 1.0))[0] - 1) * fade[t] for t in teams}
    d_tgt = {t: 1 + (priors.get(t, (1.0, 1.0))[1] - 1) * fade[t] for t in teams}
    attack, defence = dict(a_tgt), dict(d_tgt)
    for _ in range(n_iter):
        att_num = defaultdict(float); att_den = defaultdict(float)
        def_num = defaultdict(float); def_den = defaultdict(float)
        for (h, a, hg, ag, _), w in zip(ms, weights):
            lam_h = avg_home * attack[h] * defence[a] * home_advantage
            lam_a = avg_away * attack[a] * defence[h]
            att_num[h] += w * hg;  att_den[h] += w * lam_h / attack[h]
            att_num[a] += w * ag;  att_den[a] += w * lam_a / attack[a]
            def_num[a] += w * hg;  def_den[a] += w * lam_h / defence[a]
            def_num[h] += w * ag;  def_den[h] += w * lam_a / defence[h]
        for t in teams:
            shrink_t = shrinkage * (20 / (team_matches[t] + 20))
            # One pseudo-goal at the expected rate: (0/x)**lr is 0 for any lr, so a side on
            # 0 goals (e.g. promoted, one game in) would collapse (docs/MODEL_CHANGES.md).
            if att_den[t] > 0:
                attack[t]  = attack[t] * (((att_num[t] + 1) / (att_den[t] + 1)) ** lr)
                attack[t]  = attack[t] * (1 - shrink_t) + shrink_t * a_tgt[t]
            if def_den[t] > 0:
                defence[t] = defence[t] * (((def_num[t] + 1) / (def_den[t] + 1)) ** lr)
                defence[t] = defence[t] * (1 - shrink_t) + shrink_t * d_tgt[t]
        att_mean = math.exp(sum(math.log(v) for v in attack.values())  / len(teams))
        def_mean = math.exp(sum(math.log(v) for v in defence.values()) / len(teams))
        attack  = {t: v / att_mean for t, v in attack.items()}
        defence = {t: v / def_mean for t, v in defence.items()}
    return attack, defence, avg_home, avg_away


def fit_rho(matches, attack, defence, avg_home, avg_away, home_advantage):
    best_rho, best_ll = RHO, float("-inf")
    for rho_test in [-0.25, -0.20, -0.18, -0.15, -0.13, -0.10, -0.08, -0.05, 0.0, 0.05]:
        ll = 0.0
        for h, a, hg, ag, _ in matches:
            lh = avg_home * attack.get(h, 1.0) * defence.get(a, 1.0) * home_advantage
            la = avg_away * attack.get(a, 1.0) * defence.get(h, 1.0)
            p = (poisson_pmf(hg, lh) * poisson_pmf(ag, la)
                 * dixon_coles_tau(hg, ag, lh, la, rho_test))
            if p > 0:
                ll += math.log(p)
        if ll > best_ll:
            best_ll, best_rho = ll, rho_test
    return best_rho


def calibrate_probability(p, strength=ONE_X_TWO_SHRINK):
    return p * (1 - strength) + 0.5 * strength


def poisson_pmf(k, lam):
    if lam <= 0:
        return 1.0 if k == 0 else 0.0
    return math.exp(-lam) * (lam ** k) / math.factorial(k)


def nb_pmf(k, mu, phi):
    """Negative binomial by variance/mean ratio phi. phi<=1 -> Poisson.
    Corner counts are over-dispersed, so this widens the tails correctly."""
    if mu <= 0:
        return 1.0 if k == 0 else 0.0
    if phi <= 1.0 + 1e-9:
        return poisson_pmf(k, mu)
    r = mu / (phi - 1.0)
    p = r / (r + mu)
    return math.exp(math.lgamma(k + r) - math.lgamma(r) - math.lgamma(k + 1.0)
                    + r * math.log(p) + k * math.log(1.0 - p))


def dixon_coles_tau(i, j, lh, la, rho=RHO):
    if   i == 0 and j == 0: return 1 - lh * la * rho
    elif i == 1 and j == 0: return 1 + la * rho
    elif i == 0 and j == 1: return 1 + lh * rho
    elif i == 1 and j == 1: return 1 - rho
    else:                   return 1.0


def build_score_matrix(lh, la, rho=RHO, max_goals=7):
    ph = [poisson_pmf(i, lh) for i in range(max_goals + 1)]
    pa = [poisson_pmf(j, la) for j in range(max_goals + 1)]
    m = [[ph[i] * pa[j] * dixon_coles_tau(i, j, lh, la, rho)
          for j in range(max_goals + 1)] for i in range(max_goals + 1)]
    tot = sum(m[i][j] for i in range(max_goals + 1) for j in range(max_goals + 1))
    return [[v / tot for v in row] for row in m]


def summarize_matrix(matrix, calibrate=True):
    n = len(matrix)
    s = dict.fromkeys(["home", "draw", "away", "over_1_5", "over_2_5",
                       "over_3_5", "btts_yes", "btts_no"], 0.0)
    for i in range(n):
        for j in range(n):
            p = matrix[i][j]; g = i + j
            if   i > j:  s["home"] += p
            elif i == j: s["draw"] += p
            else:        s["away"] += p
            if g >= 2: s["over_1_5"] += p
            if g >= 3: s["over_2_5"] += p
            if g >= 4: s["over_3_5"] += p
            if i >= 1 and j >= 1: s["btts_yes"] += p
            else:                 s["btts_no"]  += p
    if calibrate:
        for k in ["home", "draw", "away"]:
            s[k] = calibrate_probability(s[k])
        t = s["home"] + s["draw"] + s["away"]
        if t > 0:
            s["home"] /= t; s["draw"] /= t; s["away"] /= t
    return s


def prob_to_odds(p):
    return f"{1/p:.2f}" if p > 0.0001 else "inf"


def top_scores(matrix, k=3):
    """The k most likely scorelines -> [((home, away), probability), ...]. A single
    'best score' says little: with no low-score correction it is 1-1 whenever both
    expected-goal figures lie between 1 and 2, and the next score is then at least
    70% as likely."""
    cells = [((i, j), p) for i, row in enumerate(matrix) for j, p in enumerate(row)]
    return sorted(cells, key=lambda c: -c[1])[:k]


def confidence_flag(lh, la, promoted):
    if promoted:             return "PRIOR-BASED -- promoted, no PL data to fit yet"
    if lh > 3.5 or la > 3.5: return "OVERFITTED -- goals markets only"
    if lh / max(la, 0.01) > 4 or la / max(lh, 0.01) > 4:
        return "EXTREME RATIO -- result markets unreliable"
    if lh + la > 4.5:        return "HIGH-VARIANCE -- goals likely, result uncertain"
    return "RELIABLE"


def print_prediction(home, away, lh, la, ht=None, kickoff=None,
                     rho=RHO, promoted=False):
    matrix = build_score_matrix(lh, la, rho)
    s = summarize_matrix(matrix)
    print("=" * 78)
    print(f"  [Premier League] [{kickoff}]")
    print(f"  {home}  vs  {away}")
    print(f"  Confidence: {confidence_flag(lh, la, promoted)}")
    print(f"  xG  {home}: {lh:.2f}   {away}: {la:.2f}   (rho={rho})")
    print("-" * 78)
    print(f"  1X2 :  Home {s['home']*100:5.1f}% ({prob_to_odds(s['home'])})  "
          f"Draw {s['draw']*100:5.1f}% ({prob_to_odds(s['draw'])})  "
          f"Away {s['away']*100:5.1f}% ({prob_to_odds(s['away'])})")
    print(f"  O/U :  O1.5 {s['over_1_5']*100:5.1f}%  O2.5 {s['over_2_5']*100:5.1f}%  "
          f"O3.5 {s['over_3_5']*100:5.1f}%")
    print(f"  BTTS:  Yes {s['btts_yes']*100:5.1f}%   No {s['btts_no']*100:5.1f}%")
    print("  Likely scores: " + ", ".join(f"{i}-{j} {p*100:.1f}%" for (i, j), p in top_scores(matrix)))
    print(f"  WDW home: {(s['home']+s['draw'])*100:.1f}%   "
          f"WDW away: {(s['away']+s['draw'])*100:.1f}%")
    if ht:
        lhh, lah = ht
        hm = build_score_matrix(lhh, lah, 0.0, max_goals=5)   # rho=0 at HT
        hs = summarize_matrix(hm, calibrate=True)
        print(f"  HT  :  xG {lhh:.2f}/{lah:.2f}   Home {hs['home']*100:4.1f}%  "
              f"Draw {hs['draw']*100:4.1f}%  Away {hs['away']*100:4.1f}%   "
              f"O0.5 {(1-hm[0][0])*100:4.1f}%  O1.5 {hs['over_1_5']*100:4.1f}%")
    print()


def print_corner_prediction(home, away, lh, la, phi, kickoff=None, source=""):
    # Head-to-head ("most corners") needs the joint grid -> independent Poisson.
    matrix = build_score_matrix(lh, la, 0.0, max_goals=18)
    n = len(matrix)
    hm = tie = am = 0.0
    for i in range(n):
        for j in range(n):
            p = matrix[i][j]
            if   i > j:  hm  += p
            elif i == j: tie += p
            else:        am  += p
    # Totals and team totals -> negative binomial (corners are over-dispersed).
    mu  = lh + la
    tot = [nb_pmf(k, mu, phi) for k in range(41)]
    ou  = {L: sum(p for k, p in enumerate(tot) if k > L)
           for L in [7.5, 8.5, 9.5, 10.5, 11.5, 12.5]}
    hk, ak = max(1, int(lh)), max(1, int(la))
    p_h = sum(nb_pmf(k, lh, phi) for k in range(hk, 41))
    p_a = sum(nb_pmf(k, la, phi) for k in range(ak, 41))
    top = sorted(enumerate(tot), key=lambda x: -x[1])[:3]
    od  = lambda p: f"{1/p:.2f}" if p > 0.0001 else "inf"
    print("=" * 78)
    print(f"  [Premier League] [{kickoff}]   CORNERS   ({source})")
    print(f"  {home}  vs  {away}")
    print(f"  xCorners  {home}: {lh:.1f}   {away}: {la:.1f}   total: {mu:.1f}"
          f"   (dispersion phi={phi:.2f})")
    print("-" * 78)
    print(f"  Totals:  O8.5 {ou[8.5]*100:4.1f}% ({od(ou[8.5])})   "
          f"O9.5 {ou[9.5]*100:4.1f}% ({od(ou[9.5])})   "
          f"O10.5 {ou[10.5]*100:4.1f}% ({od(ou[10.5])})   "
          f"O11.5 {ou[11.5]*100:4.1f}% ({od(ou[11.5])})")
    print(f"  Most corners:  {home} {hm*100:4.1f}%   Tie {tie*100:4.1f}%   "
          f"{away} {am*100:4.1f}%")
    print(f"  Team totals:  {home} over {hk-0.5:.1f}: {p_h*100:4.1f}% ({od(p_h)})   "
          f"{away} over {ak-0.5:.1f}: {p_a*100:4.1f}% ({od(p_a)})")
    print("  Most likely total: " + ", ".join(f"{k} ({p*100:.0f}%)" for k, p in top))
    print()


def print_ratings(att, dff, avg_h, avg_a, rho):
    print("-" * 78)
    print(f"  FITTED DIXON-COLES RATINGS  (decay-weighted mean: "
          f"home {avg_h:.2f} / away {avg_a:.2f}, rho={rho})")
    print("-" * 78)
    print(f"  {'TEAM':<24}{'ATT':>8}{'DEF':>8}{'NET':>8}")
    for t in sorted(att, key=lambda t: -(att[t] / max(dff[t], 0.01))):
        print(f"  {t:<24}{att[t]:>8.3f}{dff[t]:>8.3f}{att[t]/max(dff[t],0.01):>8.2f}")
    print()


def fetch_corner_matches(competition, season, limit=FETCH_LIMIT):
    """Meant to read corner counts from football-data.org, but not known to work.
    It looks for statistics.homeTeam.corners, while the provider documents
    homeTeam.statistics.corner_kicks (and the same under awayTeam), so expect []
    and the estimate in corner_ratings(). It was never tested on a real answer that
    contains statistics. For real counts, paste them into CORNER_DATA."""
    try:
        data = api_get(f"/competitions/{competition}/matches",
                       {"status": "FINISHED", "season": season, "limit": limit})
    except Exception as e:
        print(f"  [corners {season}] API error: {e}")
        return []
    label = f"{competition} {season} corners"
    out = []
    for i, m in enumerate(_matches(data, label), 1):
        stats = m.get("statistics")
        if not isinstance(stats, dict):
            continue
        hs  = stats.get("homeTeam") or stats.get("home") or {}
        as_ = stats.get("awayTeam") or stats.get("away") or {}
        hc = hs.get("corners") if isinstance(hs, dict) else None
        ac = as_.get("corners") if isinstance(as_, dict) else None
        if hc is None or ac is None:
            continue
        where = f"{label}, match {i}"
        _moment(m.get("utcDate"), where, "utcDate")   # only checked: the text itself is kept
        out.append((_team(m, "homeTeam", where, needed=True), _team(m, "awayTeam", where, needed=True),
                    _count(hc, where, "statistics.homeTeam.corners"),
                    _count(ac, where, "statistics.awayTeam.corners"), m["utcDate"]))
    return out


def corner_ratings(competition, season, att, dff):
    """-> (catt, cconc, avg_hc, avg_ac, phi, source, home_mult). Fitted corner averages
    already carry the home edge (home_mult 1.0); the proxy's neutral CORNER_BASE gets
    HOME_CORNER_ADV once. Real counts come from CORNER_DATA (at least 10 matches);
    fetch_corner_matches is not known to return any."""
    cm = list(CORNER_DATA) or fetch_corner_matches(competition, season)
    if len(cm) >= 10:
        catt, cconc, avg_hc, avg_ac = fit_team_ratings(
            cm, label="corners: ")
        totals = [h + a for _, _, h, a, _ in cm]
        mean = sum(totals) / len(totals)
        var  = sum((t - mean) ** 2 for t in totals) / max(len(totals) - 1, 1)
        phi  = min(max(var / max(mean, 0.01), 1.0), 2.0)
        return catt, cconc, avg_hc, avg_ac, phi, f"fitted on {len(cm)} corner matches", 1.0
    # No corner data -> derive corner form from the fitted GOAL ratings.
    catt  = {t: att[t] ** CORNER_PROXY_BETA for t in att}
    cconc = {t: dff[t] ** CORNER_PROXY_BETA for t in dff}
    return (catt, cconc, CORNER_BASE, CORNER_BASE, CORNER_DISPERSION,
            "GOAL-RATING PROXY -- no usable corner statistics found; using estimated corner values", HOME_CORNER_ADV)


def main():
    print("Football data provided by the Football-Data.org API", file=sys.stderr)
    print("=" * 78)
    days = days_ahead()
    print(f"  PREMIER LEAGUE  |  analyse {SEASON}-{SEASON+1} in full, fit it plus "
          f"{CURRENT}-{CURRENT+1} so far, predict the next {days} days")
    print("=" * 78)

    # ---------------- STAGE 1: analyse every match of last season -------------
    recs = fetch_season(COMPETITION, SEASON)
    if len(recs) < MIN_MATCHES:
        print(f"\n  Only {len(recs)} matches -- below MIN_MATCHES={MIN_MATCHES}.")
        print("  Ratings would be meaningless. Check the season param / API plan.")
        return
    export_csv(recs, EXPORT_CSV)
    table = analyse_season(recs)
    print_season_report(recs, table)

    # ---------------- STAGE 2: fit last season + this one so far, and apply -------
    cur = fetch_season(COMPETITION, CURRENT)
    fit_recs = recs + cur      # time-decay weights this season's matches most
    # Promoted: in this season's data but not last season's (no extra API call).
    last_teams = {r["home"] for r in recs} | {r["away"] for r in recs}
    promoted = sorted(({r["home"] for r in cur} | {r["away"] for r in cur}) - last_teams)
    priors = {t: (PROMOTED_ATT, PROMOTED_DEF) for t in promoted}
    print(f"  Promoted sides (prior {PROMOTED_ATT}/{PROMOTED_DEF}, fading over "
          f"{PRIOR_GAMES} games): {promoted or 'none with matches yet'}")
    gv = goals_view(fit_recs)
    att, dff, avg_h, avg_a = fit_team_ratings(gv, label="goals: ", priors=priors)
    rho = RHO
    print(f"  rho fixed at {RHO} (refitting on this sample alone would give "
          f"{fit_rho(gv, att, dff, avg_h, avg_a, 1.0)}; not used)")
    print_ratings(att, dff, avg_h, avg_a, rho)

    hv = halftime_view(fit_recs)
    ht_ok = len(hv) >= MIN_MATCHES
    if ht_ok:
        h_att, h_dff, h_avg_h, h_avg_a = fit_team_ratings(hv, label="half-time: ", priors=priors)
    else:
        print(f"  Half-time scores on only {len(hv)} matches -> HT markets skipped.\n")

    fixtures = FIXTURES or fetch_fixtures(COMPETITION, days)
    if not fixtures:
        print(f"  No scheduled {COMPETITION} fixtures in the next {days} days "
              "(international break?). Try --days 14.")
        return
    data_teams = sorted({r["home"] for r in fit_recs} | {r["away"] for r in fit_recs})
    names = {t for f in fixtures for t in (f[0], f[1])}
    name_map, missing = {}, []
    print("  NAME RESOLUTION")
    for nm in sorted(names):
        hit, how = resolve(nm, data_teams, exact_only=not FIXTURES)
        if hit:
            name_map[nm] = hit
            if _flat(nm) != _flat(hit):
                print(f"    {nm:<24} -> {hit:<18} [{how}]")
        else:
            missing.append(nm)
            print(f"    {nm:<24} -> PRIOR             [{how}]")
    print()

    def ratings_for(name, a_tbl, d_tbl):
        key = name_map.get(name)
        if key is None:
            return PROMOTED_ATT, PROMOTED_DEF, True
        return a_tbl.get(key, PROMOTED_ATT), d_tbl.get(key, PROMOTED_DEF), False

    def lam(home, away, a_tbl, d_tbl, base_h, base_a):
        h_att, h_def, h_new = ratings_for(home, a_tbl, d_tbl)
        a_att, a_def, a_new = ratings_for(away, a_tbl, d_tbl)
        return (round(base_h * h_att * a_def, 3),
                round(base_a * a_att * h_def, 3),
                h_new or a_new)

    print("=" * 78)
    print("  STAGE 2 -- PREDICTIONS: GOALS")
    print("=" * 78)
    for home, away, ko in fixtures:
        lh, la, is_new = lam(home, away, att, dff, avg_h, avg_a)
        ht = None
        if ht_ok:
            hlh, hla, _ = lam(home, away, h_att, h_dff, h_avg_h, h_avg_a)
            ht = (hlh, hla)
        print_prediction(home, away, lh, la, ht=ht, kickoff=ko,
                         rho=rho, promoted=is_new)

    catt, cconc, c_h, c_a, phi, csrc, c_ha = corner_ratings(COMPETITION, SEASON, att, dff)
    print("=" * 78)
    print(f"  STAGE 2 -- PREDICTIONS: CORNERS   ({csrc})")
    print("=" * 78)
    pa_c, pd_c = PROMOTED_ATT ** CORNER_PROXY_BETA, PROMOTED_DEF ** CORNER_PROXY_BETA
    for home, away, ko in fixtures:
        h_ca, h_cd, h_new = ratings_for(home, catt, cconc)
        a_ca, a_cd, a_new = ratings_for(away, catt, cconc)
        if h_new: h_ca, h_cd = pa_c, pd_c
        if a_new: a_ca, a_cd = pa_c, pd_c
        lhc = round(c_h * h_ca * a_cd * c_ha, 3)
        lac = round(c_a * a_ca * h_cd, 3)
        print_corner_prediction(home, away, lhc, lac, phi, kickoff=ko, source=csrc)


# Options are read when this file is run. The test is also true for a program that sets sys.argv to
# this script and imports it. Any other importer has arguments of its own, which are left alone.
if sys.argv and os.path.basename(sys.argv[0]) == os.path.basename(__file__):
    OPTIONS.update(read_options(sys.argv[1:], {"--days": _days, "--export-csv": _csv_name}))
    EXPORT_CSV = OPTIONS.get("export_csv")


if __name__ == "__main__":
    main()
