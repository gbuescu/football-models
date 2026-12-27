"""Re-measure the starting ratings that the models give to promoted and relegated clubs.

    python tools/recalculate_priors.py                 download the pinned files and measure
    python tools/recalculate_priors.py --from FOLDER   use local copies instead (no internet)

Data: openfootball (https://github.com/openfootball), repositories `england` and `europe`,
at the exact commits in COMMITS and checked against SHA256. Both declare CC0 1.0. No API key
is used. Downloads stay in memory. FOLDER must hold `england/` and `europe/`, laid out as
upstream.

Method. A "new" club plays in a league this season but did not last season. For each one, over
that whole season:

    attack  = its goals scored per game   / the league's average goals per team per game
    defence = its goals conceded per game / the same average      (above 1 = concedes more)

The prior is the geometric mean over all new clubs of a kind, 2019-20 to 2025-26. 2018-19 only
shows who was already there. In the Championship, a new club that was in the Premier League last
season is "relegated"; any other is "promoted" from League One.

The script prints its results beside the values in the model scripts. It changes no file. It
stops with an error, rather than guess, if a line, a round, a score, a fixture or a club does not
fit. Play-off matches are left out, because they are not part of the league season, and counted.
docs/PARAMETER_PROVENANCE.md has the background and the limits."""
import argparse
import ast
import hashlib
import math
import os
import re
import sys
import unicodedata
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
URL = "https://raw.githubusercontent.com/openfootball/{repo}/{commit}/{path}"
COMMITS = {
    "england": "cfb3b0c1c229263591b0cf8d6f95b5d8657d0c8d",
    "europe": "ad0889ecbffdeee33bb2681cb9c7c4e72f1b76ab",
}
SHA256 = {
    "england": {
        "2018-19/1-premierleague.txt": "58db3b0250ae01086f0f1df7a38e1315fc933423da53de94fdd36c7b977ca877",
        "2018-19/2-championship.txt": "f7440c8bc6d1d50d7e3d53ee5d42fcec440972bf5ca1ba54e983fd6aaa877509",
        "2019-20/1-premierleague.txt": "9e711ff4549859ca4cdccf56fd1a1b92663e0f1fc9aa00a66f6d5d983c292c63",
        "2019-20/2-championship.txt": "14d66a27e0583f3050af8f6bf4a3195eec8e9541e3f23d871866ba895aa4a4d4",
        "2020-21/1-premierleague.txt": "2123fa19c676d0194c69380dceb61f9413bfe6b89eb6c538cd269d8d856ba255",
        "2020-21/2-championship.txt": "3e175e6817d215eb130f6e3484f66d71f3e2b1e52c6bc9fdebff2cb2a8dab52d",
        "2021-22/1-premierleague.txt": "592df232fbc7c2f36ec3e643eef608f77fcbf7d8da0706c94c99248d60b932b3",
        "2021-22/2-championship.txt": "cfad00fd132faba713a1c2928670b8df790adafe838989d437d40f716a4c0beb",
        "2022-23/1-premierleague.txt": "c85a2f8ac64975435b8359eb923eaa09e48f33d47672c8b32d2c6e99a8cec5f0",
        "2022-23/2-championship.txt": "043b06a923ac5c049ae9c03bcef858a3836979d29807d078f0aee551cc3e06ec",
        "2023-24/1-premierleague.txt": "0bfb4a7fffe0b1bf7318955686eafeb28fc9676346ae433259e7409d69551450",
        "2023-24/2-championship.txt": "21465cd995e0037ae1ff076b6c8b135708146f09d46974bb96850afc9f94c9d8",
        "2024-25/1-premierleague.txt": "e39716b01af0c8654a9fae7b5555e6b02f506ea05239e0d0eef41936ba80e1e3",
        "2024-25/2-championship.txt": "190a37922f1b261226f63bc86ae8fe07d1d1ac40784ab570ea346e1faf4ceb94",
        "2025-26/1-premierleague.txt": "38c1de56c9e9b6662c7efc1420b7e1fe00dddbb502fe72d8f759e773ba3c093b",
        "2025-26/2-championship.txt": "c782c023638ec960ee58ef65e5c3ddb0ff9b6ef1ee72f972caa7327670baa97d",
    },
    "europe": {
        "portugal/2018-19_pt1.txt": "303807322184d100390847e766ddd8a61f6753ecfea8426a564293fee0914271",
        "portugal/2019-20_pt1.txt": "0e57f8019ed50e449428fec2cad7fa8eb35bd868cbcbc7356eae4af9b678e013",
        "portugal/2020-21_pt1.txt": "381113f27961277c23f9bbc27543a263f6459236860cc3b9c0698e547ab64b12",
        "portugal/2021-22_pt1.txt": "5e5593b409d4b4ca31782960897b4e40917cc55370101cd68fea1af51a2a3b1c",
        "portugal/2022-23_pt1.txt": "fa7d1938a28199b2e714437769c4f56ac28f184e0f1ebdfd2603683c1a850a34",
        "portugal/2023-24_pt1.txt": "7f19ddec6033a465ffa1e76b70103aea3005b63c0d27e3f723d0924c814da511",
        "portugal/2024-25_pt1.txt": "3bb1acda8822a01e1aef1e70f03607650b97fb6722fd0d777f2ef9bf6544ed6c",
        "portugal/2025-26_pt1.txt": "fbcb38444a578dd6c1148e0ea29dc2bf8c20ae4bab60cd37e5a203051cf6bd0b",
    },
}
SEASONS = ["2018-19", "2019-20", "2020-21", "2021-22", "2022-23", "2023-24", "2024-25", "2025-26"]
PL, ELC, PPL = "Premier League", "Championship", "Liga Portugal"
LEAGUES = {   # repository, file, number of clubs
    PL: ("england", "{}/1-premierleague.txt", 20),
    ELC: ("england", "{}/2-championship.txt", 24),
    PPL: ("europe", "portugal/{}_pt1.txt", 18),
}
# kind of new club -> (clubs expected, model script, name of the attack value, name of the defence value)
PRIORS = {
    (PL, "promoted"): (21, "pl_model.py", "PROMOTED_ATT", "PROMOTED_DEF"),
    (PPL, "promoted"): (19, "liga_portugal_model.py", "PROMOTED_ATT", "PROMOTED_DEF"),
    (ELC, "relegated"): (21, "cl_corners_model.py", "ELC_RELEGATED_ATT", "ELC_RELEGATED_DEF"),
    (ELC, "promoted"): (21, "cl_corners_model.py", "ELC_PROMOTED_ATT", "ELC_PROMOTED_DEF"),
}
NEWCOMER = ("regular_prediction_model.py", "NEWCOMER_ATT", "NEWCOMER_DEF")
# Clubs that upstream spells differently from one season to the next. Accents, "FC" and "AFC"
# are handled by club(). A spelling missing here would look like a new club, and the checks on
# the number of new clubs would stop the script.
ALIASES = {
    "SL Benfica": "Sport Lisboa e Benfica",
    "Sporting CP": "Sporting Clube de Portugal",
    "Sporting Braga": "Sporting Clube de Braga",
    "GD Estoril": "GD Estoril Praia",
}


class DataError(Exception):
    """The data is not what this script was written for."""


# ----------------------------- reading ------------------------------------

LEAGUE_ROUND = re.compile(r"(?:Regular, )?Matchday \d+|Regular Season - \d+")
PLAY_OFF_ROUND = re.compile(r"Playoffs|Finals|(?:Finals, )?(?:Semifinals|Final)")
DATE = re.compile(r"(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) [A-Z][a-z]{2} \d{1,2}(?: \d{4})?")
TIME = r"(?:\d{1,2}[:.]\d{2}\s+)?"
SCORE = r"(\d+)-(\d+)(?:\s+\(\d+-\d+\))?"
SCORE_LAST = re.compile(TIME + r"(.+?)\s+v\s+(.+?)\s+" + SCORE)           # A v B  2-1 (1-0)
SCORE_BETWEEN = re.compile(TIME + r"(.+?)\s+" + SCORE + r"\s+(.+)")       # A  2-1 (1-0)  B
NOTE = re.compile(r"\s+(\[[^\]]*\])$")


def club(name):
    name = unicodedata.normalize("NFKD", ALIASES.get(name, name)).encode("ascii", "ignore").decode()
    return " ".join(w for w in name.split() if w not in ("FC", "AFC"))


def read_season(text, clubs, play_offs_allowed=False):
    """-> ([(home, away, home goals, away goals)], play-off matches left out, notes on matches).
    Every line must be understood, and every club must meet every other once at home."""
    matches, play_offs, notes, stated, kind, depth = [], 0, [], None, None, 0
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("="):
            continue
        if depth or line.startswith("("):                    # goalscorers, over one line or more
            depth += line.count("(") - line.count(")")
            continue
        if line.startswith("#"):
            m = re.match(r"# Matches\s+(\d+)$", line)
            stated = int(m.group(1)) if m else stated
            continue
        if line[0] in "\u25aa\u00bb":                          # a round heading
            title = line.strip("\u25aa\u00bb ")
            kind = "league" if LEAGUE_ROUND.fullmatch(title) else "play-off" if PLAY_OFF_ROUND.fullmatch(title) else None
            if kind is None or (kind == "play-off" and not play_offs_allowed):
                raise DataError(f"line {number}: unknown round {title!r}")
            continue
        if DATE.fullmatch(line):
            continue
        if kind == "play-off":
            play_offs += 1
            continue
        note = NOTE.search(line)
        body = line[:note.start()] if note else line
        m = SCORE_LAST.fullmatch(body)
        if m:
            home, away, hg, ag = m.groups()
        else:
            m = SCORE_BETWEEN.fullmatch(body)
            if not m or kind is None:
                raise DataError(f"line {number}: not a finished match in a known round: {line!r}")
            home, hg, ag, away = m.groups()
        matches.append((club(home), club(away), int(hg), int(ag)))
        if note:
            notes.append(f"{matches[-1][0]} v {matches[-1][1]} {hg}-{ag} {note.group(1)}")
    if depth:
        raise DataError("a bracket is never closed, so matches may have been missed")
    names = teams(matches)
    fixtures = {m[:2] for m in matches}
    if len(names) != clubs:
        raise DataError(f"{len(names)} clubs instead of {clubs}: {sorted(names)}")
    if len(fixtures) != len(matches) or fixtures != {(h, a) for h in names for a in names if h != a}:
        raise DataError(f"{len(matches)} matches, but not each of the {clubs * (clubs - 1)} fixtures exactly once")
    if stated is not None and stated != len(matches) + play_offs:
        raise DataError(f"the file says {stated} matches, but {len(matches) + play_offs} were read")
    return matches, play_offs, notes


def teams(matches):
    return {t for m in matches for t in m[:2]}


def get_file(repo, path, folder=None):
    """The file's bytes, from `folder` or from the pinned commit, only if the checksum is right."""
    if folder:
        with open(os.path.join(folder, repo, *path.split("/")), "rb") as f:
            data = f.read()
    else:
        request = urllib.request.Request(URL.format(repo=repo, commit=COMMITS[repo], path=path),
                                         headers={"User-Agent": "recalculate-priors"})
        with urllib.request.urlopen(request, timeout=60) as response:
            data = response.read()
    if hashlib.sha256(data).hexdigest() != SHA256[repo][path]:
        raise DataError(f"{repo}/{path}: the SHA-256 checksum is wrong, so this is not the pinned file")
    return data


def read_all(folder=None):
    """-> ({league: {season: matches}}, lines about what was left out or marked)"""
    data, remarks = {}, []
    for league, (repo, pattern, clubs) in LEAGUES.items():
        data[league] = {}
        for season in SEASONS:
            path = pattern.format(season)
            try:
                text = get_file(repo, path, folder).decode("utf-8-sig")
                matches, play_offs, notes = read_season(text, clubs, play_offs_allowed=league == ELC)
            except DataError as e:
                raise DataError(f"{league} {season}: {e}") from None
            data[league][season] = matches
            if play_offs:
                remarks.append(f"{league} {season}: {play_offs} play-off matches left out")
            remarks += [f"{league} {season}: included as recorded: {n}" for n in notes]
    return data, remarks


# ----------------------------- measuring ----------------------------------

def rates(matches, team):
    """(goals scored, goals conceded) per game, relative to the average per team per game."""
    average = sum(m[2] + m[3] for m in matches) / (2 * len(matches))
    games = [(m[2], m[3]) if m[0] == team else (m[3], m[2]) for m in matches if team in m[:2]]
    return (sum(g[0] for g in games) / len(games) / average, sum(g[1] for g in games) / len(games) / average)


def new_clubs(data):
    """-> {(league, kind): [(season, club, attack, defence)]}"""
    found = {key: [] for key in PRIORS}
    for before, season in zip(SEASONS, SEASONS[1:]):
        for league in LEAGUES:
            top_flight = teams(data[PL][before]) if league == ELC else set()
            arrived = teams(data[league][season]) - teams(data[league][before])
            for team in sorted(arrived):
                kind = "relegated" if team in top_flight else "promoted"
                found[league, kind].append((season, team, *rates(data[league][season], team)))
            left = top_flight - teams(data[PL][season])
            if left - arrived:
                raise DataError(f"{season}: left the Premier League but not new in the Championship: {sorted(left - arrived)}")
    return found


def geometric_mean(values):
    return math.exp(math.fsum(math.log(v) for v in values) / len(values))


def measure(data):
    """-> {(league, kind): (clubs, attack, defence)}, not rounded"""
    out = {}
    for key, rows in new_clubs(data).items():
        if len(rows) != PRIORS[key][0]:
            raise DataError(f"{' '.join(key)}: {len(rows)} new clubs instead of {PRIORS[key][0]}: {[r[:2] for r in rows]}")
        out[key] = (len(rows), geometric_mean([r[2] for r in rows]), geometric_mean([r[3] for r in rows]))
    return out


def newcomer(pl, ppl):
    """The standard model's prior: the geometric mean of the two ROUNDED promoted priors. An adopted
    convention that gives the values in use. Not evidence of how they were first chosen."""
    return tuple(math.sqrt(a * b) for a, b in zip(pl, ppl))


def value_in_script(script, name):
    """A number assigned at the top level of a model script. The script is read, never run."""
    with open(os.path.join(ROOT, script), encoding="utf-8-sig") as f:
        tree = ast.parse(f.read())
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                pairs = zip(target.elts, node.value.elts) if isinstance(target, ast.Tuple) else [(target, node.value)]
                for t, v in pairs:
                    if isinstance(t, ast.Name) and t.id == name:
                        return ast.literal_eval(v)
    raise DataError(f"{script} has no {name}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Re-measure the promoted and relegated clubs' priors from openfootball.")
    parser.add_argument("--from", dest="folder", help="folder with local copies of the pinned files; nothing is downloaded")
    folder = parser.parse_args(argv).folder
    try:
        data, remarks = read_all(folder)
        measured = measure(data)
        rows = []
        for (league, kind), (clubs, *values) in measured.items():
            _, script, *names = PRIORS[league, kind]
            rows += [(f"{league}, {kind}", str(clubs), script, n, v) for n, v in zip(names, values)]
        rounded = {key: [float(f"{v:.2f}") for v in m[1:]] for key, m in measured.items()}
        rows += [("Standard model (convention)", "-", NEWCOMER[0], n, v) for n, v in
                 zip(NEWCOMER[1:], newcomer(rounded[PL, "promoted"], rounded[PPL, "promoted"]))]
        rows = [(*r, value_in_script(r[2], r[3])) for r in rows]
    except (DataError, OSError) as e:
        print(f"STOPPED: {e}", file=sys.stderr)
        return 2
    print(f"openfootball/england {COMMITS['england']}\nopenfootball/europe  {COMMITS['europe']}")
    print(f"{sum(len(m) for s in data.values() for m in s.values())} league matches read, all checksums right")
    for line in remarks:
        print(f"  {line}")
    print(f"\n{'New clubs':<28} {'Clubs':>5}  {'Value':<18} {'Measured':>8} {'Rounded':>8} {'In use':>7}")
    same = True
    for label, clubs, _, name, value, current in rows:
        ok = f"{value:.2f}" == f"{current:.2f}"
        same = same and ok
        print(f"{label:<28} {clubs:>5}  {name:<18} {value:>8.4f} {value:>8.2f} {current:>7.2f}{'' if ok else '  DIFFERENT'}")
    print("\nEvery value in use is reproduced." if same else "\nSome values in use are NOT reproduced.")
    print("No file was changed.")
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main())
