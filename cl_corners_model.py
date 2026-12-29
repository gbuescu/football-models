"""Champions League and Championship, goals and corners.

Covers both competitions in one run, with simpler output than the league scripts:
no half-time model, and a plain Poisson distribution for corner totals rather than
a negative binomial. It also prints a small correct-score grid, which the league
scripts do not.

Goals: both competitions are fitted with the league scripts' method
(fit_league_ratings), on previous seasons plus the current one so far: CL_HISTORY
previous seasons for the Champions League, one for the Championship. Matches are
time-decayed and ratings are shrunk by sample size. New sides start from priors
that fade as they play; in the Champions League only newcomers from outside the big
five leagues get one. Home advantage comes from the competition's own home/away
goal averages, applied once. One pseudo-goal in each rating ratio stops a side on
0 goals from collapsing to a rating of 0.

Low-score correction (Dixon-Coles rho): the Champions League value is fitted on each
run. The Championship value is fixed at ELC_RHO = 0, which means no correction.

Walk-forward tests on football-data.org results supported fitting earlier Champions
League seasons as well as the current one. The choice of three is only partly
validated (docs/MODEL_CHANGES.md, sections 4 and 7). Champions League clubs play far
fewer matches a season than league clubs, so their ratings rest on less data.

Corners: fit_team_ratings below is used for corner counts only. Without corner data,
corner ratings are derived from the goal ratings.
"""

import argparse
import math
import os
import re
import time
import unicodedata
import urllib.error
import urllib.request
import json
import sys
from collections import defaultdict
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


API_KEY  = None   # read at the first request (api_get), so importing this file needs no key
BASE_URL = "https://api.football-data.org/v4"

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


def current_season(today=None):
    """Starting year of the season in progress, as football-data.org keys seasons
    (2026 = 2026-27). From June the next season counts as current: the last one is
    over and the new one has no finished matches yet. Assumes an August-May season."""
    today = today or date.today()
    return today.year if today.month >= 6 else today.year - 1


DAYS_AHEAD = 7   # fixture window in days; override with --days N

# Fixtures come from the API: every scheduled match in the next DAYS_AHEAD days. To
# predict specific games instead, list them as (home, away, kickoff, note), e.g.
# ("Real Madrid", "Bayern München", "Tue 20:00", "QF leg 1"); names go through resolve().
CL_FIXTURES  = []
ELC_FIXTURES = []

# The Championship is a league, so it is fitted the way the league scripts are: the
# previous season plus the current one so far, time-decayed. The current season alone
# gives very little to go on in August and September (docs/MODEL_CHANGES.md).
ELC_SEASON       = current_season()   # season in progress (starting year), from today's date
ELC_DECAY        = 0.0035   # the league scripts' value (origin: not documented)
# Championship low-score correction (Dixon-Coles rho), fixed rather than refitted on each
# run. 0 means no correction (docs/MODEL_CHANGES.md). It stays at 0 after an unpublished
# walk-forward check on openfootball results, 2020-21 to 2025-26: no other fixed value was
# reliably better, and nor was refitting. The Champions League keeps its fitted rho, which
# does beat 0 there.
ELC_RHO          = 0.0
# Priors for sides new to the division: their ratings start here and are shrunk back
# toward them (not toward average) until their own results take over. The values are
# first-season goals scored / conceded per game relative to the division average, 2019-20
# to 2025-26, 21 sides each way. They are reproduced by tools/recalculate_priors.py from
# openfootball/england at commit cfb3b0c1c229263591b0cf8d6f95b5d8657d0c8d.
# Method and limits, including what is not known about that data's own sources:
# docs/PARAMETER_PROVENANCE.md. PRIOR_GAMES = 5 is a defensible choice within a fairly flat
# range for the Championship, not a proven optimum. The range was not checked for the CL.
ELC_RELEGATED_ATT, ELC_RELEGATED_DEF = 1.18, 0.79   # down from the Premier League
ELC_PROMOTED_ATT,  ELC_PROMOTED_DEF  = 0.88, 1.10   # up from League One
PRIOR_GAMES = 5   # a newcomer's prior fades as it plays, worth about this many games (ELC and CL)

# The CL is fitted on the previous CL_HISTORY seasons plus the current one so far,
# time-decayed like the Championship. Several previous seasons rather than one let
# clubs that qualify regularly but missed a season or two (Porto, Feyenoord, Shakhtar)
# keep a rating from their own CL results instead of a newcomer prior. A newcomer is a
# side with no CL match in the previous CL_HISTORY seasons. Newcomers from outside the big
# five leagues start with a weak prior that fades like the ELC ones: attack 0.63 / defence 1.24.
# These are legacy values that were already in the public script. Their origin has not
# been independently verified, and that they are here says nothing about where they come
# from. Newcomers from the big five stay average: a prior for them was not reliably better
# (docs/MODEL_CHANGES.md). Each team's country comes from the CL team list.
CL_SEASON = current_season()   # season in progress (starting year), from today's date
CL_HISTORY = 3       # previous CL seasons fitted (the free tier serves 2023-24 onward)
CL_BIG5 = {"England", "Spain", "Germany", "Italy", "France"}
CL_LEAGUE_COUNTRY = {"Monaco": "France"}     # AS Monaco plays in Ligue 1
CL_NEWCOMER_ATT, CL_NEWCOMER_DEF = 0.63, 1.24
# Fallback home/away averages, used only when there are fewer than 10 CL matches to fit:
# legacy values as well, whose origin has not been independently verified either.
CL_PRIOR_HOME, CL_PRIOR_AWAY = 1.90, 1.44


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


def _countries(data, where):
    """A competition's team list -> {club: country}, clubs named as in the matches. The API may send
    null for a country: such a club stays in the list, with None and a warning."""
    countries = {}
    for i, club in enumerate(_matches(data, where, "teams"), 1):
        club_where = f"{where}, club {i}"
        country = _part(club, "area", club_where).get("name")
        if country is None:
            print(f"  [warn] {club_where} has no country -> rated average if it is a newcomer.")
        elif not isinstance(country, str) or not country.strip():
            raise _malformed(club_where, "area.name", "is not a name")
        countries[_team({"team": club}, "team", club_where, needed=True)] = country
    return countries


def days_ahead():
    """--days N on the command line, else DAYS_AHEAD."""
    return OPTIONS.get("days", DAYS_AHEAD)


def fetch_fixtures(competitions, days):
    """Scheduled matches from today through `days` days ahead -> {competition:
    [(home, away, kickoff, note), ...]}, kickoff in local time, note = stage and
    matchday. All competitions come in one request per 10 days (the cross-competition
    endpoint's longest date range). A normal run makes 9 to 12 requests in all: from
    --days 20 that is more than the free tier's 10 a minute (docs/MODEL_CHANGES.md,
    section 8). That endpoint's dateTo is exclusive, so chunks run [lo, hi)."""
    start = datetime.now(timezone.utc).date()
    end = start + timedelta(days=days + 1)
    raw, lo = [], start
    while lo < end:
        hi = min(end, lo + timedelta(days=10))
        label = f"fixtures {lo} to {hi}"
        try:
            data = api_get("/matches", {"competitions": ",".join(competitions),
                                        "dateFrom": lo.isoformat(),
                                        "dateTo": hi.isoformat()})
        except Exception as e:
            print(f"  [{label}] API error: {e}")
            data = {"matches": []}
        raw += [(f"{label}, match {i}", m) for i, m in enumerate(_matches(data, label), 1)]
        lo = hi
    out = {c: [] for c in competitions}
    found = []
    for where, m in raw:
        if m.get("status") not in ("SCHEDULED", "TIMED"):
            continue
        code = _part(m, "competition", where).get("code")
        if not isinstance(code, str) or not code.strip():   # left out quietly, the match would be missing
            raise _malformed(where, "competition.code", "is missing or not text")
        if code not in out:
            continue
        home, away = _team(m, "homeTeam", where), _team(m, "awayTeam", where)
        if not home or not away:
            continue   # knockout ties not yet drawn have no teams
        ko = _moment(m.get("utcDate"), where, "utcDate")
        stage, matchday = m.get("stage"), m.get("matchday")
        if stage is not None and not isinstance(stage, str):
            raise _malformed(where, "stage", "is not text")
        stage = (stage or "").replace("_", " ").capitalize()
        matchday = None if matchday is None else _count(matchday, where, "matchday")
        note = " ".join(x for x in (stage, f"MD{matchday}" if matchday else "") if x)
        found.append(((m["utcDate"], m["homeTeam"].get("name") or ""), code,
                      (home, away, ko.strftime("%a %d %b %H:%M"), note or None)))
    for _, code, fixture in sorted(found, key=lambda f: f[0]):
        out[code].append(fixture)
    for c in competitions:
        print(f"  [{c}] {len(out[c])} scheduled fixtures in the next {days} days.")
    return out


_RAW_MATCHES = {}   # (competition, season) -> the API's match list, reused for corners


def fetch_season(competition, season, limit=600):
    """Finished matches of one season -> [(home, away, hg, ag, utcDate), ...] by date."""
    try:
        data = api_get(f"/competitions/{competition}/matches",
                       {"status": "FINISHED", "season": season, "limit": limit})
    except Exception as e:
        print(f"  [{competition} {season}] API error: {e}")
        return []
    label = f"{competition} {season}"
    raw, out = _matches(data, label), []
    for i, m in enumerate(raw, 1):
        where = f"{label}, match {i}"
        goals = _full_time(m, where)
        if goals is None:
            continue
        _moment(m.get("utcDate"), where, "utcDate")   # only checked: the text itself is kept
        out.append((_team(m, "homeTeam", where, needed=True), _team(m, "awayTeam", where, needed=True),
                    *goals, m["utcDate"]))
    _RAW_MATCHES[(competition, season)] = raw
    out.sort(key=lambda x: x[4])
    print(f"  [{competition} {season}-{season+1}] Fetched {len(out)} finished matches.")
    return out


# Fixture spelling -> the API's shortName, which uses its own short forms ('Barça',
# 'Atleti', 'Bayern'). An unmatched name would silently get a neutral 1.0 rating.
ALIASES = {
    "Bayern München":      ["Bayern"],
    "Bayern Munich":       ["Bayern"],
    "Barcelona":           ["Barça"],
    "Atletico Madrid":     ["Atleti"],
    "Paris Saint-Germain": ["PSG"],
    "Inter Milan":         ["Inter"],
    "Borussia Dortmund":   ["Dortmund"],
    "Manchester City":     ["Man City"],
    "Manchester United":   ["Man United"],
    "Shakhtar Donetsk":    ["Shaktar"],
    "Slovan Bratislava":   ["Sl. Bratislava"],
    "AEK Athens":          ["PAE AEK"],
    "Bodo/Glimt":          ["Bodø/Glimt"],   # 'ø' has no ASCII decomposition, so _flat drops it
}


def _flat(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode("ascii").lower()
    return "".join(ch for ch in s if ch.isalnum())


def resolve(name, data_teams):
    """Fixture name -> the API's name, or None. Exact, accent/punctuation-insensitive
    or ALIASES matches only; no token guessing (see pl_model.py for why)."""
    flat = {_flat(t): t for t in data_teams}
    for cand in [name] + ALIASES.get(name, []):
        hit = flat.get(_flat(cand))
        if hit:
            return hit
    return None


def resolve_fixtures(label, names, matches):
    """-> {fixture name: data name}. Unmatched names keep their spelling, so they get
    a neutral 1.0 rating, but are flagged rather than passed through silently."""
    data_teams = {t for m in matches for t in m[:2]}
    out = {}
    for nm in sorted(set(names)):
        hit = resolve(nm, data_teams)
        out[nm] = hit or nm
        if hit and hit != nm:
            print(f"  [{label}] {nm} -> {hit}")
        elif not hit and data_teams:
            print(f"  [{label}] [warn] '{nm}' not in this season's data -> neutral 1.0 rating")
    return out


def auto_shrinkage(n_matches):
    """Same schedule as the league scripts: pull harder toward average when data is thin."""
    if   n_matches < 100:  return 0.12
    elif n_matches < 200:  return 0.08
    elif n_matches < 300:  return 0.05
    else:                  return 0.03


def fit_team_ratings(matches, home_advantage=1.0, n_iter=200, lr=0.01):
    """Shared by goals and corners: a corner record is just
    (home, away, home_count, away_count), the same shape as a scoreline."""
    teams = set()
    games = defaultdict(int)
    for h, a, _, _ in matches:
        teams.add(h); teams.add(a)
        games[h] += 1; games[a] += 1
    shrinkage = auto_shrinkage(len(matches))

    attack  = {t: 1.0 for t in teams}
    defence = {t: 1.0 for t in teams}
    avg_home = sum(hg for _, _, hg, _ in matches) / len(matches)
    avg_away = sum(ag for _, _, _, ag in matches) / len(matches)

    for _ in range(n_iter):
        att_num = defaultdict(float); att_den = defaultdict(float)
        def_num = defaultdict(float); def_den = defaultdict(float)

        for h, a, hg, ag in matches:
            lam_h = avg_home * attack[h] * defence[a] * home_advantage
            lam_a = avg_away * attack[a] * defence[h]
            att_num[h] += hg;  att_den[h] += lam_h / attack[h]
            att_num[a] += ag;  att_den[a] += lam_a / attack[a]
            def_num[a] += hg;  def_den[a] += lam_h / defence[a]
            def_num[h] += ag;  def_den[h] += lam_a / defence[h]

        for t in teams:
            shrink_t = shrinkage * (20 / (games[t] + 20))
            # One pseudo-goal at the expected rate in each ratio: (0/x)**lr is 0 whatever
            # lr is, so without it a side on 0 goals after one match collapses to the floor
            # and distorts everyone else's normalised rating. Negligible over a full season.
            if att_den[t] > 0:
                attack[t]  = attack[t] * (((att_num[t] + 1) / (att_den[t] + 1)) ** lr)
                attack[t]  = attack[t] * (1 - shrink_t) + shrink_t
            if def_den[t] > 0:
                defence[t] = defence[t] * (((def_num[t] + 1) / (def_den[t] + 1)) ** lr)
                defence[t] = defence[t] * (1 - shrink_t) + shrink_t
            # Floor: a side on 0 goals scored (or conceded) must never reach 0 and crash log().
            attack[t] = max(attack[t], 0.1); defence[t] = max(defence[t], 0.1)

        att_mean = math.exp(sum(math.log(v) for v in attack.values())  / len(teams))
        def_mean = math.exp(sum(math.log(v) for v in defence.values()) / len(teams))
        attack  = {t: v / att_mean for t, v in attack.items()}
        defence = {t: v / def_mean for t, v in defence.items()}

    return attack, defence, avg_home, avg_away


def fit_league_ratings(matches, priors=None, n_iter=300, lr=0.01, decay=ELC_DECAY):
    """The league scripts' fit (pl_model.py), for the Championship: matches are
    (home, away, hg, ag, date) over two seasons, time-decayed by match order, shrunk
    by sample size, with one pseudo-goal per ratio. Home advantage comes from the
    weighted home/away averages, applied once. `priors` maps a team to (attack,
    defence): it starts there and is shrunk toward a target that slides from the
    prior to 1.0 as the team plays (worth PRIOR_GAMES games), so its own results
    gradually take over."""
    teams = set()
    for h, a, _, _, _ in matches:
        teams.add(h); teams.add(a)
    shrinkage = auto_shrinkage(len(matches))
    priors = priors or {}
    ms = sorted(matches, key=lambda x: x[4])
    n = len(ms)
    weights = [math.exp(-decay * (n - 1 - i)) for i in range(n)]
    avg_home = sum(w * hg for (_, _, hg, _, _), w in zip(ms, weights)) / sum(weights)
    avg_away = sum(w * ag for (_, _, _, ag, _), w in zip(ms, weights)) / sum(weights)
    team_matches = defaultdict(float)
    for (h, a, _, _, _), w in zip(ms, weights):
        team_matches[h] += w; team_matches[a] += w
    fade = {t: PRIOR_GAMES / (PRIOR_GAMES + team_matches[t]) for t in teams}
    a_prior = {t: 1 + (priors.get(t, (1.0, 1.0))[0] - 1) * fade[t] for t in teams}
    d_prior = {t: 1 + (priors.get(t, (1.0, 1.0))[1] - 1) * fade[t] for t in teams}
    # Ratings are still normalised to a geometric mean of 1. Rescaling to the priors'
    # mean (main.py's 4c fix) needs reciprocal attack/defence priors; these are not
    # (0.79 x 1.10 != 1), and doing it cut every match's expected goals by ~1%.
    attack  = dict(a_prior)
    defence = dict(d_prior)
    for _ in range(n_iter):
        att_num = defaultdict(float); att_den = defaultdict(float)
        def_num = defaultdict(float); def_den = defaultdict(float)
        for (h, a, hg, ag, _), w in zip(ms, weights):
            lam_h = avg_home * attack[h] * defence[a]
            lam_a = avg_away * attack[a] * defence[h]
            att_num[h] += w * hg;  att_den[h] += w * lam_h / attack[h]
            att_num[a] += w * ag;  att_den[a] += w * lam_a / attack[a]
            def_num[a] += w * hg;  def_den[a] += w * lam_h / defence[a]
            def_num[h] += w * ag;  def_den[h] += w * lam_a / defence[h]
        for t in teams:
            shrink_t = shrinkage * (20 / (team_matches[t] + 20))
            if att_den[t] > 0:
                attack[t]  = attack[t] * (((att_num[t] + 1) / (att_den[t] + 1)) ** lr)
                attack[t]  = attack[t] * (1 - shrink_t) + shrink_t * a_prior[t]
            if def_den[t] > 0:
                defence[t] = defence[t] * (((def_num[t] + 1) / (def_den[t] + 1)) ** lr)
                defence[t] = defence[t] * (1 - shrink_t) + shrink_t * d_prior[t]
        att_mean = math.exp(sum(math.log(v) for v in attack.values())  / len(teams))
        def_mean = math.exp(sum(math.log(v) for v in defence.values()) / len(teams))
        attack  = {t: v / att_mean for t, v in attack.items()}
        defence = {t: v / def_mean for t, v in defence.items()}
    return attack, defence, avg_home, avg_away


def fit_rho_league(matches, attack, defence, avg_home, avg_away):
    """Dixon-Coles rho by likelihood over the league scripts' grid."""
    best_rho, best_ll = -0.13, float("-inf")
    for rho_test in [-0.25, -0.20, -0.18, -0.15, -0.13, -0.10, -0.08, -0.05, 0.0, 0.05]:
        ll = 0.0
        for h, a, hg, ag, _ in matches:
            lh = avg_home * attack.get(h, 1.0) * defence.get(a, 1.0)
            la = avg_away * attack.get(a, 1.0) * defence.get(h, 1.0)
            p = poisson_pmf(hg, lh) * poisson_pmf(ag, la) * dixon_coles_tau(hg, ag, lh, la, rho_test)
            if p > 0:
                ll += math.log(p)
        if ll > best_ll:
            best_ll, best_rho = ll, rho_test
    return best_rho


def poisson_pmf(k, lam):
    if lam <= 0: return 1.0 if k == 0 else 0.0
    return math.exp(-lam) * (lam ** k) / math.factorial(k)


def dixon_coles_tau(i, j, lh, la, rho=-0.13):
    if   i == 0 and j == 0: return 1 - lh * la * rho
    elif i == 1 and j == 0: return 1 + la * rho
    elif i == 0 and j == 1: return 1 + lh * rho
    elif i == 1 and j == 1: return 1 - rho
    else:                   return 1.0


def build_score_matrix(lh, la, rho=-0.13, max_goals=7):
    ph = [poisson_pmf(i, lh) for i in range(max_goals + 1)]
    pa = [poisson_pmf(j, la) for j in range(max_goals + 1)]
    matrix = [[ph[i] * pa[j] * dixon_coles_tau(i, j, lh, la, rho)
               for j in range(max_goals + 1)]
              for i in range(max_goals + 1)]
    total = sum(matrix[i][j] for i in range(max_goals+1) for j in range(max_goals+1))
    return [[v / total for v in row] for row in matrix]


def summarize_matrix(matrix, max_goals=7):
    s = dict.fromkeys(["home","draw","away",
                        "over_1_5","under_1_5",
                        "over_2_5","under_2_5",
                        "over_3_5","under_3_5",
                        "btts_yes","btts_no"], 0.0)
    for i in range(max_goals + 1):
        for j in range(max_goals + 1):
            p = matrix[i][j]; g = i + j
            if   i > j:  s["home"] += p
            elif i == j: s["draw"] += p
            else:        s["away"] += p
            s["over_1_5"]  += p if g >= 2 else 0
            s["under_1_5"] += p if g <= 1 else 0
            s["over_2_5"]  += p if g >= 3 else 0
            s["under_2_5"] += p if g <= 2 else 0
            s["over_3_5"]  += p if g >= 4 else 0
            s["under_3_5"] += p if g <= 3 else 0
            if i >= 1 and j >= 1: s["btts_yes"] += p
            else:                 s["btts_no"]  += p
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


def print_prediction(home, away, lh, la, league=None, kickoff=None, note=None, rho=-0.13):
    matrix  = build_score_matrix(lh, la, rho)
    summary = summarize_matrix(matrix)

    print("=" * 72)
    tag = f"[{league}]" if league else ""
    ko  = f"[{kickoff}]" if kickoff else ""
    print(f"  {tag} {ko}")
    print(f"  {home}  vs  {away}")
    if note: print(f"  Note: {note}")
    print(f"  xG  {home}: {lh:.2f}   {away}: {la:.2f}   (rho={rho})")
    print("-" * 72)
    print(f"  1X2 :  Home {summary['home']*100:5.1f}% ({prob_to_odds(summary['home'])})  "
          f"Draw {summary['draw']*100:5.1f}% ({prob_to_odds(summary['draw'])})  "
          f"Away {summary['away']*100:5.1f}% ({prob_to_odds(summary['away'])})")
    print(f"  O/U :  O1.5 {summary['over_1_5']*100:5.1f}%  "
          f"O2.5 {summary['over_2_5']*100:5.1f}%  "
          f"O3.5 {summary['over_3_5']*100:5.1f}%")
    print(f"  BTTS:  Yes {summary['btts_yes']*100:5.1f}%   No {summary['btts_no']*100:5.1f}%")
    print("  Likely scores: " + ", ".join(f"{i}-{j} {p*100:.1f}%" for (i, j), p in top_scores(matrix)))

    h4, a4 = home[:4], away[:4]
    print(f"\n  {'':6s}  {a4+'0':7s}{a4+'1':7s}{a4+'2':7s}{a4+'3':7s}")
    for i in range(4):
        row = f"  {h4+str(i):7s}"
        for j in range(4):
            row += f"  {matrix[i][j]*100:4.1f}%"
        print(row)
    print()


# Corners. Real counts come only from what you paste into CORNER_DATA below (used
# when a competition has at least 10 matches). Otherwise the model falls back to a
# goal-rating proxy: sides that out-score and out-concede are projected to win
# more corners, damped.
# fetch_corner_matches() looks for corners in football-data.org's match data, but
# not where the provider documents them, so it is not known to return any.
# This script has no API-Football code. regular_prediction_model.py has some, but
# its normal run never sends a request there; it takes pasted counts through its
# own CORNER_DATA.
# Corner settings: rough values whose exact origin is not documented.
CORNER_BASE       = 5.0    # corners per team, so roughly 10 in an even game
CORNER_PROXY_BETA = 0.6    # damping when deriving corner ratings from goals
HOME_CORNER_ADV   = 1.10   # home sides win slightly more corners

# Optional manual override: {"CL": [("Real Madrid","Bayern München",6,5), ...]}
CORNER_DATA = {}

def fetch_corner_matches(competition, season=None, limit=380):
    """-> [(home, away, home_corners, away_corners), ...], but not known to work.
    It looks for statistics.homeTeam.corners, while the provider documents
    homeTeam.statistics.corner_kicks (and the same under awayTeam), so expect []
    and the goal-rating proxy. It was never tested on a real answer that contains
    statistics. For real counts, paste them into CORNER_DATA.
    Reuses the season's match list if fetch_season already has it."""
    label = f"{competition} corners" if season is None else f"{competition} {season} corners"
    matches = _RAW_MATCHES.get((competition, season))
    if matches is None:
        params = {"status": "FINISHED", "limit": limit}
        if season is not None:
            params["season"] = season
        try:
            data = api_get(f"/competitions/{competition}/matches", params)
        except Exception as e:
            print(f"  [{competition}] corner fetch error: {e}")
            return []
        matches = _matches(data, label)
    out = []
    for i, m in enumerate(matches, 1):
        stats = m.get("statistics")
        if not isinstance(stats, dict):
            continue
        home_s = stats.get("homeTeam") or stats.get("home") or {}
        away_s = stats.get("awayTeam") or stats.get("away") or {}
        hc = home_s.get("corners") if isinstance(home_s, dict) else None
        ac = away_s.get("corners") if isinstance(away_s, dict) else None
        if hc is not None and ac is not None:
            where = f"{label}, match {i}"
            out.append((_team(m, "homeTeam", where, needed=True), _team(m, "awayTeam", where, needed=True),
                        _count(hc, where, "statistics.homeTeam.corners"),
                        _count(ac, where, "statistics.awayTeam.corners")))
    if out:
        print(f"  [{competition}] Fetched corners for {len(out)} matches.")
    else:
        print(f"  [{competition}] No usable corner statistics found; using estimated corner values.")
    return out


def corner_ratings(competition, att, dff, season=None):
    """Return (catt, cconc, avg_hc, avg_ac, source, home_mult). Fits on the real counts
    in CORNER_DATA if there are at least 10 matches, else proxies from goal ratings.
    Fitted averages already carry the home edge (home_mult 1.0); the proxy's neutral
    CORNER_BASE gets HOME_CORNER_ADV once."""
    cmatches = CORNER_DATA.get(competition) or fetch_corner_matches(competition, season)
    if cmatches and len(cmatches) >= 10:
        catt, cconc, avg_hc, avg_ac = fit_team_ratings(cmatches)
        return catt, cconc, avg_hc, avg_ac, f"fitted on {len(cmatches)} corner matches", 1.0
    catt  = {t: att.get(t, 1.0) ** CORNER_PROXY_BETA for t in att}
    cconc = {t: dff.get(t, 1.0) ** CORNER_PROXY_BETA for t in dff}
    return (catt, cconc, CORNER_BASE, CORNER_BASE, "GOAL-RATING PROXY (no corner data)",
            HOME_CORNER_ADV)


def summarize_corners(matrix):
    n = len(matrix)
    exp_h = exp_a = hm = tie = am = 0.0
    home_marg = [0.0]*n; away_marg = [0.0]*n; totals = {}
    for i in range(n):
        for j in range(n):
            p = matrix[i][j]
            exp_h += i*p; exp_a += j*p
            home_marg[i] += p; away_marg[j] += p
            if   i > j:  hm  += p
            elif i == j: tie += p
            else:        am  += p
            totals[i+j] = totals.get(i+j, 0.0) + p
    ou = {L: sum(p for t, p in totals.items() if t > L)
          for L in [7.5, 8.5, 9.5, 10.5, 11.5, 12.5]}
    return {"exp_h": exp_h, "exp_a": exp_a, "exp_tot": exp_h+exp_a,
            "home_more": hm, "tie": tie, "away_more": am, "ou": ou,
            "totals": totals, "home_marg": home_marg, "away_marg": away_marg}


def print_corner_prediction(home, away, lh, la, league=None, kickoff=None, note=None):
    matrix = build_score_matrix(lh, la, 0.0, max_goals=16)   # rho=0 -> indep Poisson
    s = summarize_corners(matrix)
    od = lambda p: f"{1/p:.2f}" if p > 0.0001 else "inf"
    hk = max(1, int(lh)); ak = max(1, int(la))
    p_h = sum(s["home_marg"][x] for x in range(hk, len(s["home_marg"])))
    p_a = sum(s["away_marg"][x] for x in range(ak, len(s["away_marg"])))
    top = sorted(s["totals"].items(), key=lambda x: -x[1])[:3]
    ou = s["ou"]
    print("=" * 72)
    tag = f"[{league}]" if league else ""
    ko  = f"[{kickoff}]" if kickoff else ""
    print(f"  {tag} {ko}")
    print(f"  {home}  vs  {away}   (CORNERS)")
    if note: print(f"  Note: {note}")
    print(f"  xCorners  {home}: {lh:.1f}   {away}: {la:.1f}   total: {s['exp_tot']:.1f}")
    print("-" * 72)
    print(f"  Totals:  O8.5 {ou[8.5]*100:4.1f}% ({od(ou[8.5])})   "
          f"O9.5 {ou[9.5]*100:4.1f}% ({od(ou[9.5])})   "
          f"O10.5 {ou[10.5]*100:4.1f}% ({od(ou[10.5])})   "
          f"O11.5 {ou[11.5]*100:4.1f}% ({od(ou[11.5])})")
    print(f"  Most corners:  {home} {s['home_more']*100:4.1f}%   "
          f"Tie {s['tie']*100:4.1f}%   {away} {s['away_more']*100:4.1f}%")
    print(f"  Team totals:  {home} over {hk-0.5:.1f}: {p_h*100:4.1f}% ({od(p_h)})   "
          f"{away} over {ak-0.5:.1f}: {p_a*100:4.1f}% ({od(p_a)})")
    print(f"  Most likely total: " + ", ".join(f"{t} ({p*100:.0f}%)" for t, p in top))
    print()


def main():
    print("Football data provided by the Football-Data.org API", file=sys.stderr)
    days = days_ahead()
    print(f"Champions League + Championship  |  fixtures in the next {days} days")
    print("Dixon-Coles Poisson Model  (goals + corners)")
    print("=" * 72)

    RHO = -0.13   # Champions League fallback only, when there is no CL data to fit

    print(f"\nFetching Champions League data (previous {CL_HISTORY} seasons + current so far)...")
    cl_prev = [m for back in range(CL_HISTORY, 0, -1) for m in fetch_season("CL", CL_SEASON - back)]
    cl_matches = cl_prev + fetch_season("CL", CL_SEASON)
    cl_prev_teams = {t for m in cl_prev for t in m[:2]}
    try:   # each club's country, to tell big-five newcomers from the rest
        cl_clubs = api_get("/competitions/CL/teams", {"season": CL_SEASON})
    except Exception as e:
        print(f"  [warn] CL team list unavailable ({e}) -> all CL newcomers rated average.")
        cl_clubs = {"teams": []}
    cl_country = _countries(cl_clubs, f"CL {CL_SEASON} clubs")   # after the try: a malformed list ends the run
    time.sleep(0.5)

    def cl_prior(team):
        """(attack, defence) prior: weak for a newcomer from outside the big five, else 1.0."""
        country = CL_LEAGUE_COUNTRY.get(cl_country.get(team), cl_country.get(team))
        if team in cl_prev_teams or country is None or country in CL_BIG5:
            return 1.0, 1.0
        return CL_NEWCOMER_ATT, CL_NEWCOMER_DEF
    print("Fetching Championship data (previous season + current so far)...")
    elc_prev = fetch_season("ELC", ELC_SEASON - 1)
    elc_matches = elc_prev + fetch_season("ELC", ELC_SEASON)
    # Last season's Premier League sides identify who came down this season.
    pl_prev_teams = {t for m in fetch_season("PL", ELC_SEASON - 1) for t in m[:2]}
    elc_prev_teams = {t for m in elc_prev for t in m[:2]}
    if not pl_prev_teams:
        print("  [warn] no Premier League data -> relegated sides get the promoted prior.")
    time.sleep(0.5)

    def elc_prior(team):
        """(attack, defence) prior: relegated, promoted, or 1.0 for last season's sides."""
        if team in pl_prev_teams:
            return ELC_RELEGATED_ATT, ELC_RELEGATED_DEF
        if team not in elc_prev_teams:
            return ELC_PROMOTED_ATT, ELC_PROMOTED_DEF
        return 1.0, 1.0

    if len(cl_matches) >= 10:
        print(f"\nFitting CL team ratings (league method, {CL_HISTORY + 1} seasons)...")
        cl_teams = {t for m in cl_matches for t in m[:2]} | set(cl_country)
        cl_priors = {t: cl_prior(t) for t in cl_teams if cl_prior(t) != (1.0, 1.0)}
        cl_att, cl_def, cl_avg_h, cl_avg_a = fit_league_ratings(cl_matches, priors=cl_priors)
        cl_rho = fit_rho_league(cl_matches, cl_att, cl_def, cl_avg_h, cl_avg_a)
        print(f"  CL rho: {cl_rho}; goal averages home {cl_avg_h:.2f} / away {cl_avg_a:.2f}")
        print(f"  CL newcomers outside the big five (prior {CL_NEWCOMER_ATT}/{CL_NEWCOMER_DEF}): "
              f"{sorted(cl_priors)}")
    else:
        print("  Not enough CL data -- using neutral ratings and long-run CL averages.")
        cl_att = {}; cl_def = {}; cl_avg_h = CL_PRIOR_HOME; cl_avg_a = CL_PRIOR_AWAY; cl_rho = RHO

    if len(elc_matches) >= 10:
        print("Fitting Championship team ratings (league method, two seasons)...")
        elc_teams = {t for m in elc_matches for t in m[:2]}
        elc_att, elc_def, elc_avg_h, elc_avg_a = fit_league_ratings(
            elc_matches, priors={t: elc_prior(t) for t in elc_teams})
        elc_rho = ELC_RHO
        print(f"  Championship rho: fixed at {ELC_RHO} (refitting on this sample alone would give "
              f"{fit_rho_league(elc_matches, elc_att, elc_def, elc_avg_h, elc_avg_a)}; not used)")
        print(f"  Relegated (prior {ELC_RELEGATED_ATT}/{ELC_RELEGATED_DEF}): "
              f"{sorted(t for t in elc_teams if t in pl_prev_teams)}")
        print(f"  Promoted  (prior {ELC_PROMOTED_ATT}/{ELC_PROMOTED_DEF}): "
              f"{sorted(t for t in elc_teams if elc_prior(t) == (ELC_PROMOTED_ATT, ELC_PROMOTED_DEF))}")
    else:
        print("  Not enough ELC data -- using neutral ratings.")
        elc_att = {}; elc_def = {}; elc_avg_h = 1.50; elc_avg_a = 1.15; elc_rho = ELC_RHO

    # Home advantage is applied once: the fitted (or fallback) home/away averages
    # already carry it, so no CL/ELC multiplier goes on top (docs/MODEL_CHANGES.md).
    def lam_cl(home, away):
        # A side with no CL match in the fitted seasons yet uses its newcomer prior.
        h_att = cl_att.get(home, cl_prior(home)[0]); h_def = cl_def.get(home, cl_prior(home)[1])
        a_att = cl_att.get(away, cl_prior(away)[0]); a_def = cl_def.get(away, cl_prior(away)[1])
        return round(cl_avg_h*h_att*a_def,3), round(cl_avg_a*a_att*h_def,3)

    def lam_elc(home, away):
        # A side with no match in either season yet uses its relegated/promoted prior.
        h_att = elc_att.get(home, elc_prior(home)[0]); h_def = elc_def.get(home, elc_prior(home)[1])
        a_att = elc_att.get(away, elc_prior(away)[0]); a_def = elc_def.get(away, elc_prior(away)[1])
        return round(elc_avg_h*h_att*a_def,3), round(elc_avg_a*a_att*h_def,3)

    # Corner ratings are fitted per competition, not shared.
    cl_catt, cl_ccon, cl_chc, cl_cac, cl_csrc, cl_cha = corner_ratings("CL", cl_att, cl_def, CL_SEASON)
    elc_catt, elc_ccon, elc_chc, elc_cac, elc_csrc, elc_cha = corner_ratings("ELC", elc_att, elc_def, ELC_SEASON)

    def clam_cl(home, away):
        return (round(cl_chc*cl_catt.get(home,1.0)*cl_ccon.get(away,1.0)*cl_cha,3),
                round(cl_cac*cl_catt.get(away,1.0)*cl_ccon.get(home,1.0),3))

    def clam_elc(home, away):
        return (round(elc_chc*elc_catt.get(home,1.0)*elc_ccon.get(away,1.0)*elc_cha,3),
                round(elc_cac*elc_catt.get(away,1.0)*elc_ccon.get(home,1.0),3))

    print("\nFixtures:")
    wanted = [c for c, listed in (("CL", CL_FIXTURES), ("ELC", ELC_FIXTURES)) if not listed]
    fetched = fetch_fixtures(wanted, days) if wanted else {}
    cl_fixtures = CL_FIXTURES or fetched.get("CL", [])
    elc_fixtures = ELC_FIXTURES or fetched.get("ELC", [])
    if not cl_fixtures and not elc_fixtures:
        print(f"  Nothing scheduled in the next {days} days (international break?). Try --days 14.")
        return

    print("\nName resolution (fixture name -> API name):")
    cl_names = resolve_fixtures("CL", [t for f in cl_fixtures for t in f[:2]], cl_matches)
    elc_names = resolve_fixtures("ELC", [t for f in elc_fixtures for t in f[:2]], elc_matches)

    if cl_fixtures:
        print(f"\n{'='*72}\nCHAMPIONS LEAGUE -- GOALS\n{'='*72}\n")
        for home, away, ko, note in cl_fixtures:
            lh, la = lam_cl(cl_names[home], cl_names[away])
            print_prediction(home, away, lh, la, league="Champions League", kickoff=ko, note=note, rho=cl_rho)

        print(f"\n{'='*72}\nCHAMPIONS LEAGUE -- CORNERS  ({cl_csrc})\n{'='*72}\n")
        for home, away, ko, note in cl_fixtures:
            lhc, lac = clam_cl(cl_names[home], cl_names[away])
            print_corner_prediction(home, away, lhc, lac, league="Champions League", kickoff=ko, note=note)

    if elc_fixtures:
        print(f"\n{'='*72}\nCHAMPIONSHIP -- GOALS\n{'='*72}\n")
        for home, away, ko, note in elc_fixtures:
            lh, la = lam_elc(elc_names[home], elc_names[away])
            print_prediction(home, away, lh, la, league="Championship", kickoff=ko, note=note, rho=elc_rho)

        print(f"\n{'='*72}\nCHAMPIONSHIP -- CORNERS  ({elc_csrc})\n{'='*72}\n")
        for home, away, ko, note in elc_fixtures:
            lhc, lac = clam_elc(elc_names[home], elc_names[away])
            print_corner_prediction(home, away, lhc, lac, league="Championship", kickoff=ko, note=note)


# Options are read when this file is run. The test is also true for a program that sets sys.argv to
# this script and imports it. Any other importer has arguments of its own, which are left alone.
if sys.argv and os.path.basename(sys.argv[0]) == os.path.basename(__file__):
    OPTIONS.update(read_options(sys.argv[1:], {"--days": _days}))


if __name__ == "__main__":
    main()
