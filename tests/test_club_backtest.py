"""club_backtest.py works on the user's own CSV files and can never download any.

All matches and odds here are made up."""
import ast
import datetime
import hashlib
import os
import random
import re
import tempfile
import unittest
import urllib.request
from unittest import mock

from tests import _support as s

SITE = "football-data" + ".co.uk"
DOCS = ("README.md", "SETUP.md", "HANDOFF.md", "docs/MODEL_CHANGES.md", "docs/PARAMETER_PROVENANCE.md")
# The one place a document may name that site: the README says that nothing of it is included.
NOT_INCLUDED = ("**Football-Data" + ".co.uk**, a different provider with a similar name: none of its files, and no results "
                "of the withdrawn league backtest, are in the current version.")
HEADER = "Date,HomeTeam,AwayTeam,FTHG,FTAG,PSH,PSD,PSA,PSCH,PSCD,PSCA,P>2.5,P<2.5,PC>2.5,PC<2.5\n"


def read(path):
    with open(os.path.join(s.ROOT, path), encoding="utf-8-sig") as f:
        return f.read()


def season_csv(clubs, year, seed):
    """Every club at home to every other once, one round of matches a week."""
    rng, rows = random.Random(seed), []
    pairs = [(h, a) for h in clubs for a in clubs if h != a]
    rng.shuffle(pairs)
    for i, (h, a) in enumerate(pairs):
        day = datetime.date(year, 8, 10) + datetime.timedelta(days=7 * (i // 3))
        rows.append(f"{day:%d/%m/%Y},{h},{a},{rng.randint(0, 3)},{rng.randint(0, 2)},"
                    "2.10,3.40,3.60,2.05,3.45,3.70,1.95,1.90,1.92,1.93\n")
    return HEADER + "".join(rows)


class InProcess:
    """Stands in for the pool of worker processes."""
    def __init__(self, max_workers=None):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    map = staticmethod(map)


class NoDownloads(unittest.TestCase):
    def test_source_has_no_way_to_reach_the_internet(self):
        source = s.source("club_backtest")
        used = {(a.name if isinstance(n, ast.Import) else n.module).split(".")[0] for n in ast.walk(ast.parse(source))
                if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
        self.assertEqual(used & {"urllib", "http", "socket", "ssl", "ftplib", "asyncio", "subprocess", "webbrowser", "ctypes",
                                 "importlib", "requests", "httpx", "aiohttp"}, set())
        self.assertEqual(re.findall(r"(?i)https?:|ftp:|www\.|fetch_data|--fetch|urlopen|os\.system|" + re.escape(SITE), source), [])

    def test_old_option_and_missing_files_stop_without_a_request(self):
        for args in (("club_backtest.py",), ("club_backtest.py", "--fetch")):
            with self.subTest(args), tempfile.TemporaryDirectory() as d, s.arguments(*args), s.captured(), \
                    mock.patch.object(urllib.request, "urlopen", side_effect=AssertionError("a request was made")), \
                    mock.patch("socket.socket.connect", side_effect=AssertionError("a connection was made")):
                m = s.load("club_backtest")
                m.DATA_DIR = os.path.join(d, "clubs")
                m.REPORT_PATH = os.path.join(d, "report.md")
                with self.assertRaises(SystemExit) as stop:
                    m.main()
                self.assertIsInstance(stop.exception.code, str)      # a message, and a failing exit code
                self.assertEqual(os.listdir(d), [])

    def test_the_message_says_what_to_supply(self):
        with tempfile.TemporaryDirectory() as d:
            m = s.load("club_backtest")
            m.DATA_DIR = d
            for name in m.FILES:
                if name != "2425_P1.csv":
                    open(os.path.join(d, name), "w").close()
            with self.assertRaises(SystemExit) as stop:
                m.check_data()
        for text in ("1 of the 24", "2425_P1.csv", "data/clubs/", "does not download", "your own copies", "HomeTeam", "PSCH"):
            self.assertIn(text, stop.exception.code)
        self.assertNotIn("2425_E0.csv", stop.exception.code)


class LocalFiles(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.m = s.load("club_backtest")
        self.m.DATA_DIR = folder.name
        self.m.REPORT_PATH = os.path.join(folder.name, "out", "report.md")
        self.m.SEASONS = ["2324", "2425", "2526"]
        # One club goes up and one comes down each season; "Down" was in the top league the year before.
        clubs = {"E0": ["A B C P0", "A B C P1", "A B C P2"], "E1": ["K L M X0", "K L P0 X1", "K L P1 X2"],
                 "P1": ["R S T Q0", "R S T Q1", "R S T Q2"]}
        self.m.FILES = {}
        for div, seasons in clubs.items():
            for i, names in enumerate(seasons):
                name, body = f"{self.m.SEASONS[i]}_{div}.csv", season_csv(names.split(), 2023 + i, f"{div}{i}").encode()
                with open(os.path.join(folder.name, name), "wb") as f:
                    f.write(body)
                self.m.FILES[name] = hashlib.sha256(body).hexdigest()

    def test_checksums(self):
        with s.captured() as out:
            self.m.check_data()
        self.assertEqual(out.getvalue(), "")
        self.m.FILES["2425_E1.csv"] = "0" * 64
        with s.captured() as out:
            self.m.check_data()                              # a different copy is allowed, with a warning
        self.assertIn("[warn] 1 file(s) differ", out.getvalue())
        self.assertIn("2425_E1.csv", out.getvalue())

    def test_reads_matches_and_odds(self):
        league = self.m.load_league("E1")
        self.assertEqual([len(ms) for ms in league.values()], [12, 12, 12])
        match = league["2324"][0]
        self.assertEqual((match.day, match.open1x2, match.close_ou), (datetime.date(2023, 8, 10), (2.10, 3.40, 3.60), (1.92, 1.93)))
        self.assertEqual(self.m.newcomers(self.m.load_league("E0"), league, "2324", "2425"), {"P0": "relegated", "X1": "promoted"})

    def test_whole_backtest_runs_on_local_files(self):
        scripts = {name: s.load(name) for name in s.SCRIPTS}
        with mock.patch.dict("sys.modules", scripts), mock.patch.object(self.m, "ProcessPoolExecutor", InProcess), \
                s.arguments("club_backtest.py"), s.captured() as out:
            self.m.main()
        with open(self.m.REPORT_PATH, encoding="utf-8") as f:
            report = f.read()
        for label, *_ in self.m.CONFIGS:
            self.assertIn(f"| {label} | 24 | ", report)      # both tested seasons, 12 matches each
        self.assertIn("user-supplied CSV files", report)
        self.assertIn("Report written to", out.getvalue())


class Publication(unittest.TestCase):
    def test_reports_go_where_git_ignores_them(self):
        path = os.path.relpath(s.load("club_backtest").REPORT_PATH, os.path.join(tempfile.gettempdir(), "no-such-folder", "nested"))
        self.assertEqual(path.replace(os.sep, "/"), "outputs/club_backtest_results.md")
        self.assertIn("outputs/", read(".gitignore").split())
        self.assertFalse(os.path.exists(os.path.join(s.ROOT, "docs", "CLUB_BACKTEST_RESULTS.md")))

    def test_documents(self):
        for path in DOCS:
            text = " ".join(read(path).split())
            if path == "README.md":
                self.assertEqual(text.count(NOT_INCLUDED), 1)
                text = text.replace(NOT_INCLUDED, "")
            self.assertEqual(re.findall(r"--fetch|CLUB_BACKTEST_RESULTS|(?i:" + re.escape(SITE) + ")", text), [], path)
        for path in ("README.md", "HANDOFF.md", "docs/MODEL_CHANGES.md"):
            self.assertIn("Historical predictive performance does not establish a reliable betting edge. "
                          "No market-edge claim is made by this public validation.", " ".join(read(path).split()), path)


if __name__ == "__main__":
    unittest.main()
