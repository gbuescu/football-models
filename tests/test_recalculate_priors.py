"""tools/recalculate_priors.py: measuring, strict reading, checksums and pinned sources.

The leagues here are made up and written in openfootball's text format. Nothing is downloaded."""
import ast
import hashlib
import io
import math
import os
import re
import sys
import tempfile
import types
import unittest
from unittest import mock

from tests import _support as s

PATH = os.path.join(s.ROOT, "tools", "recalculate_priors.py")
MODELS = (*(name + ".py" for name in s.SCRIPTS), "tests/fixtures/expected_predictions.json")
IN_USE = {   # the ten values, as they were before this script existed
    ("pl_model.py", "PROMOTED_ATT"): 0.69, ("pl_model.py", "PROMOTED_DEF"): 1.25,
    ("liga_portugal_model.py", "PROMOTED_ATT"): 0.78, ("liga_portugal_model.py", "PROMOTED_DEF"): 1.08,
    ("cl_corners_model.py", "ELC_RELEGATED_ATT"): 1.18, ("cl_corners_model.py", "ELC_RELEGATED_DEF"): 0.79,
    ("cl_corners_model.py", "ELC_PROMOTED_ATT"): 0.88, ("cl_corners_model.py", "ELC_PROMOTED_DEF"): 1.10,
    ("regular_prediction_model.py", "NEWCOMER_ATT"): 0.73, ("regular_prediction_model.py", "NEWCOMER_DEF"): 1.16,
}


def text_of(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def fingerprints():
    out = {}
    for path in MODELS:
        with open(os.path.join(s.ROOT, path), "rb") as f:
            out[path] = hashlib.sha256(f.read()).digest()
    return out


def tool():
    mod = types.ModuleType("recalculate_priors")
    mod.__file__ = PATH
    exec(compile(text_of(PATH), PATH, "exec"), mod.__dict__)
    return mod


def season(clubs, score=lambda h, a: (1, 1), extra="", total=None):
    """A season file, alternating the two ways upstream writes a match."""
    pairs = [(h, a) for h in clubs for a in clubs if h != a]
    lines = ["= Made-up League", "", f"# Matches    {total or len(pairs)}", "", "\u25aa Matchday 1", "  Sat Aug 12 2023"]
    for i, (h, a) in enumerate(pairs):
        x, y = score(h, a)
        lines.append(f"    15:00  {h}   v {a}    {x}-{y} (0-0)" if i % 2 else f"           {h}   {x}-{y}  {a}")
        if i == 1:
            lines += ["            (Smith 10', Jones 20' (pen.);", "             Brown 30')"]
    return "\n".join(lines) + "\n" + extra


class Reading(unittest.TestCase):
    CLUBS = ["Alpha FC", "AFC Beta", "Gámma"]

    def setUp(self):
        self.t = tool()

    def refuse(self, text, words, **kwargs):
        with self.assertRaises(self.t.DataError) as e:
            self.t.read_season(text, 3, **kwargs)
        self.assertIn(words, str(e.exception))

    def test_both_layouts_names_and_goalscorers(self):
        matches, play_offs, notes = self.t.read_season(season(self.CLUBS, lambda h, a: (len(h), 0)), 3)
        self.assertEqual((len(matches), play_offs, notes), (6, 0, []))
        self.assertEqual(self.t.teams(matches), {"Alpha", "Beta", "Gamma"})
        self.assertIn(("Gamma", "Beta", 5, 0), matches)

    def test_spellings_that_change_between_seasons(self):
        for a, b in (("SL Benfica", "Sport Lisboa e Benfica"), ("Sporting CP", "Sporting Clube de Portugal"),
                     ("Sporting Braga", "Sporting Clube de Braga"), ("GD Estoril", "GD Estoril Praia"),
                     ("FC Famalicão", "Famalicao"), ("Hull City AFC", "Hull City")):
            self.assertEqual(self.t.club(a), self.t.club(b))
        self.assertNotEqual(self.t.club("Sporting CP"), self.t.club("Sporting Braga"))

    def test_play_offs_are_counted_and_marked_matches_reported(self):
        extra = "\u25aa Finals\n\u25aa\u25aa Final\nSun May 26\n  15:00  Alpha FC  0-1 (0-1)  AFC Beta\n"
        text = season(self.CLUBS, extra=extra, total=7).replace("1-1 (0-0)", "1-1 (0-0)  [awarded]", 1)
        matches, play_offs, notes = self.t.read_season(text, 3, play_offs_allowed=True)
        self.assertEqual((len(matches), play_offs, len(notes)), (6, 1, 1))
        self.assertIn("[awarded]", notes[0])
        self.refuse(text, "unknown round 'Finals'")

    def test_anything_odd_stops_the_script(self):
        good = season(self.CLUBS)
        first = next(line for line in good.splitlines() if "1-1" in line)
        self.refuse(good + "  something else\n", "not a finished match")
        self.refuse(good.replace(first, "    Alpha FC v AFC Beta"), "not a finished match")
        self.refuse(good.replace(first + "\n", ""), "exactly once")
        self.refuse(good + first + "\n", "exactly once")
        self.refuse(good.replace("Matchday 1", "Relegation Group"), "unknown round")
        self.refuse(good.replace("\u25aa Matchday 1\n", ""), "known round")
        self.refuse(good.replace("Brown 30')", "Brown 30'"), "never closed")
        self.refuse(season(self.CLUBS, total=8), "the file says 8")
        self.refuse(season(self.CLUBS + ["Delta"]), "4 clubs instead of 3")
        self.refuse(good.replace("Gámma   v", "Gamna   v", 1).replace("v Gámma", "v Gamna", 1), "clubs instead of 3")


class Measuring(unittest.TestCase):
    """A small pyramid with known answers: three seasons, four clubs a league."""

    def setUp(self):
        self.t = tool()
        self.t.SEASONS = ["2018-19", "2019-20", "2020-21"]
        self.t.LEAGUES = {k: (r, f, 4) for k, (r, f, _) in self.t.LEAGUES.items()}
        clubs = {self.t.PL: ("A B C D", "A B C P1", "A B C P2"), self.t.ELC: ("K L P1 X", "K L D P2", "K L P1 N"),
                 self.t.PPL: ("R S T U", "R S T Q1", "R S T Q2")}
        self.t.PRIORS = {k: (2, *v[1:]) for k, v in self.t.PRIORS.items()}      # two new clubs of each kind
        self.new = {"P1", "P2", "Q1", "Q2"}
        self.texts, self.t.SHA256 = {}, {"england": {}, "europe": {}}
        for league, (repo, pattern, _) in self.t.LEAGUES.items():
            for year, names in zip(self.t.SEASONS, clubs[league]):
                path = pattern.format(year)
                weak = self.new if league != self.t.ELC else set()
                body = season(names.split(), lambda h, a: (0 if h in weak else 2, 0 if a in weak else 2)).encode()
                self.texts[repo, path] = body
                self.t.SHA256[repo][path] = hashlib.sha256(body).hexdigest()

    def folder(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        for (repo, path), body in self.texts.items():
            full = os.path.join(d.name, repo, *path.split("/"))
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "wb") as f:
                f.write(body)
        return d.name

    def test_rates_by_hand(self):
        # 4 matches, 10 goals: 1.25 per team per game. X scores 1 and concedes 3 a game.
        ms = [("X", "Y", 1, 2), ("Y", "X", 4, 1), ("Y", "Z", 1, 0), ("Z", "Y", 1, 0)]
        self.assertEqual(self.t.rates(ms, "X"), (0.8, 2.4))
        self.assertAlmostEqual(self.t.geometric_mean([0.5, 2.0, 8.0]), 2.0)

    def test_who_is_new_and_of_which_kind(self):
        data, _ = self.t.read_all(self.folder())
        found = {k: [r[:2] for r in v] for k, v in self.t.new_clubs(data).items()}
        self.assertEqual(found, {
            (self.t.PL, "promoted"): [("2019-20", "P1"), ("2020-21", "P2")],
            (self.t.PPL, "promoted"): [("2019-20", "Q1"), ("2020-21", "Q2")],
            (self.t.ELC, "relegated"): [("2019-20", "D"), ("2020-21", "P1")],
            (self.t.ELC, "promoted"): [("2019-20", "P2"), ("2020-21", "N")]})

    def test_measured_values(self):
        # In the Championship every match is 2-2, so everyone is average.
        measured = self.t.measure(self.level(1))
        self.assertEqual(measured[self.t.ELC, "relegated"], (2, 1.0, 1.0))
        clubs, attack, defence = measured[self.t.PL, "promoted"]
        average = (6 * 1 + 18 * 2) / 24         # the newcomer scores 1 in each of its 6 games, the others 2
        self.assertEqual(clubs, 2)
        self.assertAlmostEqual(attack, 1 / average)
        self.assertAlmostEqual(defence, 2 / average)

    def level(self, weak_goals):
        data, _ = self.t.read_all(self.folder())
        return {lg: {y: [(h, a, weak_goals if h in self.new and lg != self.t.ELC else 2,
                          weak_goals if a in self.new and lg != self.t.ELC else 2) for h, a, *_ in ms]
                     for y, ms in seasons.items()} for lg, seasons in data.items()}

    def test_unmatched_clubs_stop_the_script(self):
        data = self.level(1)
        ms = data[self.t.ELC]["2019-20"]
        data[self.t.ELC]["2019-20"] = [tuple("Dee" if x == "D" else x for x in m) for m in ms]
        with self.assertRaisesRegex(self.t.DataError, "left the Premier League"):
            self.t.measure(data)
        data = self.level(1)
        data[self.t.PPL]["2020-21"] = [tuple("Arr" if x == "R" else x for x in m) for m in data[self.t.PPL]["2020-21"]]
        with self.assertRaisesRegex(self.t.DataError, "3 new clubs instead of 2"):
            self.t.measure(data)

    def test_run_reports_a_difference_and_changes_nothing(self):
        folder = self.folder()
        before = fingerprints()
        self.t.geometric_mean = lambda values: 0.5                # the made-up clubs never score
        with s.captured() as out:
            code = self.t.main(["--from", folder])
        self.assertEqual(code, 1)
        self.assertIn("NOT reproduced", out.getvalue())
        self.assertEqual(before, fingerprints())
        self.assertEqual(sum(len(f) for *_, f in os.walk(folder)), 9)

    def test_wrong_checksum_stops_the_script(self):
        folder = self.folder()
        with open(os.path.join(folder, "england", "2019-20", "2-championship.txt"), "ab") as f:
            f.write(b"\n")
        with s.captured() as out:
            self.assertEqual(self.t.main(["--from", folder]), 2)
        self.assertIn("checksum is wrong", out.getvalue())

    def test_downloads_only_the_pinned_files_without_a_key(self):
        asked = []

        def answer(request, timeout=None):
            asked.append(request)
            repo, path = re.fullmatch(r"https://raw\.githubusercontent\.com/openfootball/(england|europe)/[0-9a-f]{40}/(.+)", request.full_url).groups()
            return io.BytesIO(self.texts[repo, path])

        with mock.patch.object(self.t.urllib.request, "urlopen", answer), s.environment(FOOTBALL_DATA_KEY=s.FAKE):
            self.t.read_all()
        self.assertEqual(len(asked), 9)
        for request in asked:
            repo = request.full_url.split("/")[4]
            self.assertIn(f"/{self.t.COMMITS[repo]}/", request.full_url)
            self.assertEqual(request.header_items(), [("User-agent", "recalculate-priors")])


class Provenance(unittest.TestCase):
    def setUp(self):
        self.t = tool()

    def test_values_in_use_are_unchanged(self):
        for (script, name), value in IN_USE.items():
            self.assertEqual(self.t.value_in_script(script, name), value, f"{script} {name}")
            self.assertEqual(getattr(s.load(script[:-3]), name), value)
        listed = {(p[1], n) for p in self.t.PRIORS.values() for n in p[2:]} | {(self.t.NEWCOMER[0], n) for n in self.t.NEWCOMER[1:]}
        self.assertEqual(listed, set(IN_USE))

    def test_newcomer_convention(self):
        self.assertEqual([f"{v:.2f}" for v in self.t.newcomer((0.69, 1.25), (0.78, 1.08))], ["0.73", "1.16"])
        self.assertAlmostEqual(self.t.newcomer((0.69, 1.25), (0.78, 1.08))[0], math.sqrt(0.69 * 0.78))

    def test_every_file_is_pinned_and_documented(self):
        paths = {(repo, pattern.format(y)) for repo, pattern, _ in self.t.LEAGUES.values() for y in self.t.SEASONS}
        self.assertEqual(paths, {(r, p) for r, files in self.t.SHA256.items() for p in files})
        self.assertEqual(len(paths), 24)
        self.assertTrue(all(re.fullmatch(r"[0-9a-f]{64}", h) for files in self.t.SHA256.values() for h in files.values()))
        document = text_of(os.path.join(s.ROOT, "docs", "PARAMETER_PROVENANCE.md"))
        for commit in self.t.COMMITS.values():
            self.assertIn(commit, document)
        self.assertIn("does not independently establish", " ".join(document.split()))

    def test_source_is_self_contained(self):
        source = text_of(PATH)
        tree = ast.parse(source)
        used = {(a.name if isinstance(n, ast.Import) else n.module).split(".")[0] for n in ast.walk(tree)
                if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
        if hasattr(sys, "stdlib_module_names"):
            self.assertEqual(used - set(sys.stdlib_module_names), set())
        for call in (n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "open"):
            mode = call.args[1].value if len(call.args) > 1 else "r"
            self.assertIn(mode, ("r", "rb"))                      # it never opens a file for writing
        self.assertEqual(re.findall(r"(?i)environ|getenv|_KEY\b|football-data", source), [])


if __name__ == "__main__":
    unittest.main()
