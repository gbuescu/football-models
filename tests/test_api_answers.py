"""What the scripts accept: answers of the API, and options on the command line.

A value that cannot be right ends the run with an error in our own words, which never shows the value. An
unusable command line ends it before the first request. All answers here are made up."""
import copy
import os
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

from tests import _support as s
from tests.test_api_security import MARK, PerScript, everything, per_script

LEAGUES = ("pl_model", "liga_portugal_model")            # these also read half-time scores, and can write a CSV
CL = "cl_corners_model"
API = "https://api.football-data.org/v4"
UNFINISHED = ("SCHEDULED", "TIMED", "IN_PLAY", "PAUSED", "EXTRA_TIME", "PENALTY_SHOOTOUT", "SUSPENDED", "POSTPONED", "CANCELLED")
UNKNOWN = ("finished", "FINISHED ", "ABANDONED", "", None, 5, True, ["FINISHED"], {}, "x" + MARK)
BAD_NUMBERS = ("2", " 2 ", "", "x" + MARK, True, False, -98765, 98765.5, float("nan"), float("inf"), [2], {"home": 2}, [MARK])
BAD_DATES = (None, 98765, True, "", "yesterday " + MARK, "2025-13-01T15:00:00Z", ["2025-09-01T15:00:00Z"], {MARK: 1})
BAD_NAMES = (98765, True, "   ", [MARK], {MARK: 1})
BAD_LISTS = (None, [], "x" + MARK, 98765, {}, {"error": MARK}, {"matches": None}, {"matches": {}}, {"matches": "x" + MARK})
GONE = object()                                          # stands for a field that is not there


def match(**changes):
    """A finished match. changes: a field path, with __ between its parts, and its new value."""
    out = {"homeTeam": {"name": "Aldmere FC", "shortName": "Aldmere"}, "awayTeam": {"name": "Brackwell FC", "shortName": "Brackwell"},
           "utcDate": "2025-09-01T15:00:00Z", "status": "FINISHED", "stage": "REGULAR_SEASON", "matchday": 4, "competition": {"code": "PL"},
           "score": {"fullTime": {"home": 2, "away": 1}, "halfTime": {"home": 1, "away": 0}}}
    for path, value in changes.items():
        *parents, last = path.split("__")
        part = out
        for key in parents:
            part = part[key]
        if value is GONE:
            del part[last]
        else:
            part[last] = copy.deepcopy(value)
    return out


def coming(**changes):
    """A match still to be played."""
    return match(**{"status": "TIMED", "utcDate": "2026-12-30T12:00:00Z", "score": {"fullTime": {"home": None, "away": None}}, **changes})


GOOD = ("Aldmere", "Brackwell", 2, 1)


class Answers(PerScript):
    def season(self, mod, answer):
        """-> [(home, away, goals, goals), ...] as the script reads this answer for a season"""
        mod.api_get = lambda endpoint, params=None: answer if not isinstance(answer, list) else {"matches": answer}
        with s.captured() as self.out:
            rows = mod.fetch_season("PL", 2025)
        return [(r["home"], r["away"], r["hg"], r["ag"]) if isinstance(r, dict) else tuple(r[:4]) for r in rows]

    def upcoming(self, mod, answer):
        """-> [(home, away, kickoff, ...), ...] for this answer to the request for fixtures"""
        mod.api_get = lambda endpoint, params=None: answer if not isinstance(answer, list) else {"matches": answer}
        with s.captured() as self.out:
            return mod.fetch_fixtures(["PL"], 7)["PL"] if mod.__name__ == CL else mod.fetch_fixtures("PL", 7)

    def assertRefused(self, read, *args, names=""):
        """It ends the run, says which field is wrong, and does not show the value."""
        with self.assertRaises(RuntimeError) as e:
            read(*args)
        text = str(e.exception)
        for part in ("unusable answer from the API", "value not shown", names):
            self.assertIn(part, text)
        text = everything(e.exception) + self.out.getvalue()
        self.assertHidden(text)
        self.assertNotIn("98765", text)


class SeasonResults(Answers):
    @per_script
    def test_a_finished_match_counts_and_an_unfinished_one_is_left_out(self, name):
        mod = s.load(name)
        self.assertEqual(self.season(mod, [match()]), [GOOD])
        self.assertEqual(self.season(mod, []), [])
        for status in UNFINISHED:                        # also with a score, as a match in play has
            with self.subTest(status):
                self.assertEqual(self.season(mod, [match(status=status), match()]), [GOOD])
                self.assertEqual(self.season(mod, [match(), match(status=status, score=None, homeTeam=None, utcDate=None)]), [GOOD])

    @per_script
    def test_an_unknown_or_missing_status_ends_the_run(self, name):
        mod = s.load(name)
        for status in (*UNKNOWN, GONE):
            with self.subTest(repr(status)):
                self.assertRefused(self.season, mod, [match(), match(status=status)], names="match 2): status")

    @per_script
    def test_an_awarded_match_counts_with_a_whole_score_only(self, name):
        mod = s.load(name)
        self.assertEqual(self.season(mod, [match(status="AWARDED", score__fullTime={"home": 3, "away": 0})]), [("Aldmere", "Brackwell", 3, 0)])
        for changes in ({"score__fullTime": {"home": None, "away": None}}, {"score__fullTime": {}}, {"score__fullTime": None},
                        {"score": None}, {"score": GONE}):
            with self.subTest("no score", **changes):
                self.assertEqual(self.season(mod, [match(status="AWARDED", **changes), match()]), [GOOD])
        for side in ("home", "away"):
            for value in (None, GONE):
                with self.subTest("half a score", missing=side):
                    self.assertRefused(self.season, mod, [match(status="AWARDED", **{"score__fullTime__" + side: value})],
                                       names="score.fullTime." + side)

    @per_script
    def test_a_finished_match_needs_both_scores(self, name):
        mod = s.load(name)
        for side in ("home", "away"):
            for value in (None, GONE):
                with self.subTest(missing=side):
                    self.assertRefused(self.season, mod, [match(), match(**{"score__fullTime__" + side: value})],
                                       names=f"match 2): score.fullTime.{side} is missing")
        for changes in ({"score__fullTime": None}, {"score__fullTime": GONE}, {"score": None}, {"score": GONE},
                        {"score__fullTime": [2, 1]}, {"score__fullTime": MARK}, {"score": 98765}, {"score": [MARK]}):
            with self.subTest(**changes):
                self.assertRefused(self.season, mod, [match(**changes)], names="score")

    @per_script
    def test_a_score_is_a_whole_number_of_0_or_more(self, name):
        mod = s.load(name)
        for side in ("home", "away"):
            for value in BAD_NUMBERS:
                with self.subTest(side, value=value):
                    self.assertRefused(self.season, mod, [match(**{"score__fullTime__" + side: value})], names="score.fullTime." + side)
        rows = self.season(mod, [match(score__fullTime={"home": 0, "away": 2.0})])       # 2.0 is how JSON may write 2
        self.assertEqual(rows, [("Aldmere", "Brackwell", 0, 2)])
        self.assertIs(type(rows[0][3]), int)

    @per_script
    def test_a_malformed_list_ends_the_run(self, name):
        mod = s.load(name)
        for answer in BAD_LISTS:
            with self.subTest(answer=answer):
                self.assertRefused(self.season, mod, answer if answer != [] else (), names="PL 2025")    # a list stands for its matches here
        for entry in (None, "x" + MARK, 98765, [match()]):
            with self.subTest(entry=entry):
                self.assertRefused(self.season, mod, [match(), entry], names="matches entry 2")

    @per_script
    def test_a_played_match_has_two_named_teams(self, name):
        mod = s.load(name)
        for side in ("homeTeam", "awayTeam"):
            for team in (None, GONE, {}, {"name": None, "shortName": ""}, MARK, 98765, [MARK]):
                with self.subTest(side, team=team):
                    self.assertRefused(self.season, mod, [match(**{side: team})], names=side)
            for value in BAD_NAMES:
                with self.subTest(side, name=value):
                    self.assertRefused(self.season, mod, [match(**{side + "__shortName": value})], names=side + ".shortName")
        for value in (None, "", GONE):                   # without a short name, the full one is used
            self.assertEqual(self.season(mod, [match(homeTeam__shortName=value)]), [("Aldmere FC", *GOOD[1:])])

    @per_script
    def test_a_played_match_has_a_date(self, name):
        mod = s.load(name)
        for value in (*BAD_DATES, GONE):
            with self.subTest(value=value):
                self.assertRefused(self.season, mod, [match(), match(utcDate=value)], names="match 2): utcDate")

    def test_the_league_scripts_check_half_time_scores_too(self):
        for name in LEAGUES:
            mod = s.load(name)
            for side in ("home", "away"):
                for value in BAD_NUMBERS:
                    with self.subTest(side, script=name, value=value):
                        self.assertRefused(self.season, mod, [match(**{"score__halfTime__" + side: value})], names="score.halfTime." + side)
            for value in ({"home": None, "away": None}, None, GONE):     # they may be missing
                self.assertEqual(self.season(mod, [match(score__halfTime=value)]), [GOOD])
            for value in (MARK, 98765, [1, 0]):
                self.assertRefused(self.season, mod, [match(score__halfTime=value)], names="score.halfTime")


class UpcomingFixtures(Answers):
    @per_script
    def test_only_scheduled_and_timed_matches_are_used(self, name):
        mod = s.load(name)
        for status in ("SCHEDULED", "TIMED"):
            self.assertEqual([tuple(f[:2]) for f in self.upcoming(mod, [coming(status=status)])], [GOOD[:2]])
        for status in (*UNFINISHED[2:], "FINISHED", "AWARDED", *UNKNOWN, GONE):
            with self.subTest(repr(status)):             # and nothing else in such an entry matters
                self.assertEqual(self.upcoming(mod, [coming(status=status), coming(status=status, homeTeam=MARK, utcDate=98765)]), [])
                self.assertEqual(len(self.upcoming(mod, [coming(status=status, utcDate=None), coming()])), 1)

    @per_script
    def test_a_tie_that_is_not_drawn_yet_is_left_out(self, name):
        mod = s.load(name)
        for side in ("homeTeam", "awayTeam"):
            for team in (None, GONE, {}, {"id": None, "name": None, "shortName": None}, {"name": ""}):
                with self.subTest(side, team=team):
                    self.assertEqual([tuple(f[:2]) for f in self.upcoming(mod, [coming(**{side: team}), coming()])], [GOOD[:2]])

    @per_script
    def test_a_wrong_name_or_date_ends_the_run(self, name):
        mod = s.load(name)
        for value in (*BAD_DATES, GONE):
            with self.subTest(date=value):
                self.assertRefused(self.upcoming, mod, [coming(), coming(utcDate=value)], names="utcDate")
        for value in BAD_NAMES:
            with self.subTest(name=value):
                self.assertRefused(self.upcoming, mod, [coming(), coming(awayTeam__name=value)], names="awayTeam.name")
        for value in (MARK, 98765, [MARK]):
            with self.subTest(team=value):
                self.assertRefused(self.upcoming, mod, [coming(homeTeam=value)], names="homeTeam")

    @per_script
    def test_a_malformed_list_ends_the_run(self, name):
        mod = s.load(name)
        for answer in BAD_LISTS:
            with self.subTest(answer=answer):
                self.assertRefused(self.upcoming, mod, answer if answer != [] else (), names="fixtures")
        for entry in (None, "x" + MARK, 98765, [coming()]):
            with self.subTest(entry=entry):
                self.assertRefused(self.upcoming, mod, [coming(), entry], names="matches entry 2")

    def test_champions_league_script_competition_stage_and_matchday(self):
        """Only this script asks for two competitions at once, and prints the stage and the matchday."""
        mod = s.load(CL)
        entries = [coming(), coming(stage=None, matchday=None), coming(stage="LAST_16", matchday=GONE)]
        self.assertEqual([f[3] for f in self.upcoming(mod, entries)], ["Regular season MD4", None, "Last 16"])
        self.assertEqual(len(self.upcoming(mod, [coming(competition={"code": "PPL"}), coming()])), 1)       # one that was not asked for
        for field, values in (("competition", (MARK, 98765, [MARK], {"code": 98765}, {"code": [MARK]}, {"code": None}, None, GONE)),
                              ("stage", (98765, [MARK], {MARK: 1})), ("matchday", ("x" + MARK, -98765, 98765.5, True, [MARK]))):
            for value in values:
                with self.subTest(field, value=value):
                    self.assertRefused(self.upcoming, mod, [coming(**{field: value})], names=field)

    def test_champions_league_script_goes_on_when_one_request_fails(self):
        """It asks for 10 days at a time: the other days are still shown, and the problem is reported."""
        mod = s.load(CL)

        def api(endpoint, params):
            if params["dateFrom"] == "2026-12-28":
                raise RuntimeError("made-up problem")
            return {"matches": [coming(utcDate=params["dateFrom"] + "T12:00:00Z")] if params["dateFrom"] < "2027-01-10" else []}
        mod.api_get = api
        with s.captured() as out:
            self.assertEqual([f[:2] for f in mod.fetch_fixtures(["PL"], 30)["PL"]], [GOOD[:2]])
        self.assertIn("API error: made-up problem", out.getvalue())

    def test_champions_league_script_puts_fixtures_in_order(self):
        """By time, then by the home side's full name, whatever the order of the answer."""
        entries = [coming(utcDate=f"2026-12-{day}T12:00:00Z", homeTeam={"name": full, "shortName": short})
                   for day, full, short in ((31, "A", "One"), (30, "C", "Two"), (30, "B", "Three"), (29, "D", "Four"), (30, None, "Five"))]
        self.assertEqual([f[0] for f in self.upcoming(s.load(CL), entries)], ["Four", "Five", "Three", "Two", "One"])


class ClubList(Answers):
    """The Champions League's list of clubs gives each club's country, for the newcomers' starting ratings."""
    CLUBS = (("Aldmere", "England"), ("Brackwell", "Norway"), ("Corvane", "Spain"), ("Dunholt", "Portugal"))

    def run_with(self, clubs):
        """A whole run on one small season without fixtures. clubs: the answer, or the error, for the list of clubs."""
        def api(endpoint, params=None):
            if endpoint == "/competitions/CL/teams":
                if isinstance(clubs, Exception):
                    raise clubs
                return clubs
            names = [name for name, _ in self.CLUBS] if endpoint == "/competitions/CL/matches" and params.get("season") == 2026 else []
            return {"matches": [match(homeTeam__shortName=a, awayTeam__shortName=b, utcDate=f"2026-09-{i + 1:02}T15:00:00Z")
                                for i, (a, b) in enumerate((a, b) for a in names for b in names if a != b)]}
        mod = s.load(CL)
        mod.api_get = api
        with s.arguments(CL + ".py"), mock.patch.object(mod.time, "sleep"), s.captured() as self.out:
            mod.main()
        found = re.search(r"newcomers outside the big five .*: (\[.*\])", self.out.getvalue())
        return found.group(1)

    def warnings(self):
        """All but the one about the Premier League, which is there because these runs have none of its matches."""
        return [line for line in self.out.getvalue().splitlines() if "[warn]" in line and "Premier League" not in line]

    def club(self, name="Brackwell", area=None):
        return {"name": name + " FC", "shortName": name, "area": area}

    def test_valid(self):
        listed = [self.club(name, {"name": country}) for name, country in self.CLUBS]
        self.assertEqual(self.run_with({"teams": listed}), "['Brackwell', 'Dunholt']")
        self.assertEqual(self.warnings(), [])
        self.assertEqual(self.run_with({"teams": [dict(listed[3], name="Dunholt", shortName=None)]}), "['Dunholt']")
        self.assertEqual(self.run_with({"teams": []}), "[]")                 # a club that is not listed is rated average

    def test_a_club_without_a_country_is_rated_average_with_a_warning(self):
        """The warning gives its place in the list, and nothing that the provider sent."""
        listed = [self.club("Dunholt", {"name": "Portugal"}), self.club(), self.club("Aldmere", {"name": "England"})]
        nowhere = {key: value for key, value in listed[1].items() if key != "area"}
        for club in (listed[1], nowhere, dict(nowhere, area={}), dict(nowhere, area={"name": None, "code": MARK})):
            with self.subTest(club=club):
                self.assertEqual(self.run_with({"teams": [listed[0], club, listed[2]]}), "['Dunholt']")
                self.assertEqual(len(self.warnings()), 1)
                self.assertRegex(self.warnings()[0], r"\b2\b")
                self.assertNotIn("Brackwell", self.warnings()[0])
                self.assertHidden(self.out.getvalue())

    def test_malformed_ends_the_run(self):
        good = self.club(area={"name": "Norway"})
        for answer in (None, [], MARK, 98765, {}, {"error": MARK}, {"teams": None}, {"teams": {MARK: 1}}, {"teams": MARK}):
            with self.subTest(answer=answer):
                self.assertRefused(self.run_with, answer)
        for club in (None, MARK, 98765, [good], self.club(area=MARK), self.club(area=[MARK]), self.club(area={"name": 98765}),
                     self.club(area={"name": [MARK]}), dict(good, shortName=98765), dict(good, shortName=[MARK]), {"area": good["area"]},
                     self.club(area={"name": " "}), self.club(area={"name": ""}), self.club(area={"name": True}), self.club(area=[])):
            with self.subTest(club=club):
                self.assertRefused(self.run_with, {"teams": [good, club]})

    def test_an_api_error_is_a_warning(self):
        self.assertEqual(self.run_with(RuntimeError("made-up problem")), "[]")
        self.assertIn("[warn] CL team list unavailable (made-up problem) -> all CL newcomers rated average.", self.out.getvalue())


class CornerCounts(Answers):
    """The Champions League script looks for corner counts in the season's answer. The API is not known to send any there."""

    def corners(self, mod, answer):
        mod.api_get = lambda endpoint, params=None: {"matches": answer}
        with s.captured() as self.out:
            mod.fetch_season("PL", 2025)
            return mod.fetch_corner_matches("PL", 2025)

    def counted(self, home, away):
        return dict(match(), statistics={"homeTeam": {"corners": home}, "awayTeam": {"corners": away}})

    def test_usual_answers(self):
        mod = s.load(CL)
        self.assertEqual(self.corners(mod, [match()]), [])
        self.assertIn("No usable corner statistics found", self.out.getvalue())
        self.assertEqual(self.corners(mod, [match(), self.counted(7, 0), self.counted(None, 3)]), [("Aldmere", "Brackwell", 7, 0)])

    def test_a_wrong_count_ends_the_run(self):
        mod = s.load(CL)
        for value in ("x" + MARK, "", True, -98765, 98765.5, float("nan"), [MARK], {MARK: 1}):
            for counts in ((value, 1), (1, value)):
                with self.subTest(counts=counts):
                    self.assertRefused(self.corners, mod, [self.counted(*counts)], names="corners")


def program(name, *args, answer=b'{"matches": [], "teams": []}'):
    """Run the script as `python name.py args...` does. -> (exit code, what it printed, requests)"""
    with s.Server(lambda path, n: (200, {}, answer)) as api:
        main = types.ModuleType("__main__")
        main.__file__ = os.path.join(tempfile.gettempdir(), "no-such-folder", "nested", name + ".py")
        code = 0
        with s.empty_folder() as folder, s.environment(FOOTBALL_DATA_KEY=s.FAKE), s.arguments(name + ".py", *args), \
                mock.patch("time.sleep"), s.captured() as out:
            try:
                exec(compile(s.source(name).replace(API, api.url), name + ".py", "exec"), main.__dict__)
            except SystemExit as e:
                code = e.code
            files = os.listdir(folder)
    return code, out.getvalue(), api.seen, files


class CommandLine(PerScript):
    WRONG = [("--day", "3"), ("--d", "3"), ("-d", "3"), ("--DAYS", "3"), ("--dayz", "3"), ("days", "3"), ("3",), ("--unknown",), ("--league", "x"),
             ("--days", "3", "--days", "4"), ("--days", "3", "--days", "3"), ("--days=3", "--days", "3"), ("--days",), ("--days="), ("--days", ""),
             ("--days", "3", "extra"), *(("--days", x) for x in ("0", "00", "31", "99", "100", "007", "-1", "+3", "3.0", "1e1", " 3", "3 ", "3\n",
                                                                   "three", "\u0663", "\u00b2", "3,4", "0x3"))]

    @per_script
    def test_an_unusable_command_line_stops_before_any_request(self, name):
        wrong = [args if isinstance(args, tuple) else (args,) for args in self.WRONG]
        for args in wrong if name in LEAGUES else (*wrong, ("--export-csv", "my_matches.csv"), ("--days", "3", "--export-csv", "my_matches.csv")):
            with self.subTest(args=args):
                code, out, seen, files = program(name, *args)
                self.assertEqual((code, len(seen), files), (2, 0, []))
                self.assertIn("usage: ", out)
                self.assertNotIn("Football data provided", out)          # it did not even start

    @per_script
    def test_days_from_1_to_30(self, name):
        for args, days in ((("--days", "1"), 1), (("--days", "30"), 30), (("--days=9",), 9), ((), 7)):
            with self.subTest(args=args):
                code, out, seen, files = program(name, *args)
                self.assertEqual((code, files), (0, []))
                self.assertGreater(len(seen), 0)
                self.assertRegex(out, rf"next {days} days")

    @per_script
    def test_days_reach_the_request_for_fixtures(self, name):
        for days in (1, 30):
            with s.arguments(name + ".py", "--days", str(days)):
                mod = s.load(name)
            self.assertEqual(mod.days_ahead(), days)
            asked = []
            mod.api_get = lambda endpoint, params=None: asked.append(params) or {"matches": []}
            with s.captured():
                mod.fetch_fixtures(["CL", "ELC"] if name == CL else "PL", mod.days_ahead())
            self.assertEqual(asked[0]["dateFrom"], "2026-12-28")
            last = s.FixedDate(2026, 12, 28) + s.datetime.timedelta(days=days + (name == CL))    # its request excludes the last day
            self.assertEqual(asked[-1]["dateTo"], last.isoformat())
            self.assertEqual([p["dateTo"] for p in asked[:-1]], [p["dateFrom"] for p in asked[1:]])      # it asks for 10 days at a time

    def test_in_a_new_process(self):
        """As a user starts it, and as another program imports it: in a folder of its own, without a key."""
        with tempfile.TemporaryDirectory() as above:
            folder = os.path.join(above, "repo")
            os.mkdir(folder)
            for name in s.SCRIPTS:
                shutil.copy(os.path.join(s.ROOT, name + ".py"), folder)
            clean = {k: v for k, v in os.environ.items() if k not in s.KEYS}

            def python(*args):
                done = subprocess.run([sys.executable, "-B", *args], cwd=folder, env=clean, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                return done.returncode, done.stdout.decode(), done.stderr.decode()
            for name in s.SCRIPTS:
                with self.subTest(script=name):
                    code, out, err = python(name + ".py", "--days", "31")
                    self.assertEqual((code, out), (2, ""))
                    self.assertIn("needs a whole number from 1 to 30", err)
                    code, out, err = python(name + ".py", "--days", "30")        # accepted: it now asks for the key
                    self.assertEqual(code, 1)
                    self.assertIn("FOOTBALL_DATA_KEY is not set", err)
            imports = "".join(f"import {name}; print({name}.API_KEY, {name}.days_ahead())\n" for name in s.SCRIPTS)
            self.assertEqual(python("-c", imports, "--days", "99", "--verbose"), (0, "None 7\n".replace("\n", os.linesep) * 4, ""))
            self.assertEqual(sorted(os.listdir(folder)), sorted(name + ".py" for name in s.SCRIPTS))


if __name__ == "__main__":
    unittest.main()
