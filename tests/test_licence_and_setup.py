"""The licence, the football-data.org attribution, and key instructions that match the scripts.

Keys here are made up, and requests go to a server on this computer only."""
import ast
import contextlib
import csv
import gc
import hashlib
import io
import os
import re
import socket
import tempfile
import types
import unittest
import warnings
from unittest import mock

from tests import _support as s
from tests.test_models import fake_api

ATTRIBUTION = "Football data provided by the Football-Data.org API"
NOTICE = "Copyright (c) 2026 gbuescu"
API = "https://api.football-data.org/v4"
DOCS = ("README.md", "SETUP.md", "HANDOFF.md")
LEAGUES = ("pl_model", "liga_portugal_model")            # these can also write a CSV


def read(path):
    with open(os.path.join(s.ROOT, path), encoding="utf-8") as f:
        return f.read()


def flat(text):
    return " ".join(text.split())


@contextlib.contextmanager
def streams():
    """Standard output and standard error, kept apart.

    Python warns on standard error about a socket that nobody closed, at whatever moment it clears
    the object away. After a request that timed out in an earlier test that could be in here, so
    such leftovers are cleared away first. Anything the script itself writes is still caught."""
    gc.collect()
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        yield out, err


class Licence(unittest.TestCase):
    def test_complete_mit_text(self):
        text = read("LICENSE")
        self.assertTrue(text.startswith("MIT License\n\n" + NOTICE + "\n\nPermission is hereby granted, free of charge,"))
        self.assertEqual(re.findall(r"(?i)copyright \(c\).*", text), [NOTICE])
        # Everything but the notice, whatever the line breaks: the standard wording, as SPDX publishes it.
        self.assertEqual(hashlib.sha256(flat(text.replace(NOTICE, "")).encode()).hexdigest(),
                         "7c9b48b52decb9837c70f608678129e1ac79e056829c8d1e82e8cdd8aed562f8")

    def test_readme_says_what_it_covers(self):
        section = flat(read("README.md").split("\n## Licence\n")[1].split("\n## ")[0])
        for text in ("[MIT License](LICENSE)", NOTICE, "original code", "no rights over third-party datasets, API content, "
                     "trademarks, logos", "claims no ownership"):
            self.assertIn(text, section)

    def test_readme_on_third_party_data(self):
        section = flat(read("README.md").split("\n## Third-party data\n")[1].split("\n## ")[0])
        for text in ("https://www.football-data.org/about", "confidential", "attribution", "no right to redistribute",
                     "CC0 1.0", "docs/PARAMETER_PROVENANCE.md"):
            self.assertIn(text, section)


class Attribution(unittest.TestCase):
    def test_documents(self):
        for path in DOCS:
            self.assertIn(ATTRIBUTION, read(path), path)
        for path in ("README.md", "SETUP.md"):
            self.assertIn("\n## Data attribution\n\n**" + ATTRIBUTION + "**\n", read(path), path)

    def test_shown_once_in_a_normal_run_and_kept_out_of_the_output(self):
        for name in s.SCRIPTS:
            with self.subTest(script=name), streams() as (out, err):
                mod = s.load(name)
                self.assertEqual((out.getvalue(), err.getvalue()), ("", ""), "loading the script printed something")
                mod.api_get = fake_api
                with s.empty_folder() as folder, s.arguments(name + ".py"), mock.patch.object(mod.time, "sleep"):
                    mod.main()
                    self.assertEqual(os.listdir(folder), [], "a file was written without being asked for")
                self.assertEqual(err.getvalue(), ATTRIBUTION + "\n")
                self.assertNotIn(ATTRIBUTION, out.getvalue())
                self.assertIn("1X2", out.getvalue())

    def test_a_csv_only_on_request_and_with_the_source_in_every_row(self):
        for name in LEAGUES:
            with self.subTest(script=name), streams(), s.empty_folder() as folder, \
                    s.arguments(name + ".py", "--export-csv", "my_matches.csv"):
                mod = s.load(name)
                mod.api_get = fake_api
                with mock.patch.object(mod.time, "sleep"):
                    mod.main()
                self.assertEqual(os.listdir(folder), ["my_matches.csv"])
                with open("my_matches.csv", encoding="utf-8", newline="") as f:
                    rows = list(csv.DictReader(f))
                self.assertGreater(len(rows), 0)
                self.assertEqual({row["source"] for row in rows}, {ATTRIBUTION})

    def test_shown_once_when_run_as_a_program_that_gets_no_data(self):
        for name in s.SCRIPTS:
            with self.subTest(script=name), s.Server(lambda path, n: (200, {}, b'{"matches": [], "teams": []}')) as api:
                source = s.source(name)
                self.assertEqual(source.count(API), 1)
                program = types.ModuleType("__main__")
                program.__file__ = os.path.join(tempfile.gettempdir(), "no-such-folder", "nested", name + ".py")
                with s.empty_folder(), s.environment(FOOTBALL_DATA_KEY=s.FAKE), s.arguments(name + ".py"), \
                        mock.patch("time.sleep"), streams() as (out, err):
                    exec(compile(source.replace(API, api.url), name + ".py", "exec"), program.__dict__)
                self.assertGreater(len(api.seen), 0)
                self.assertEqual(err.getvalue(), ATTRIBUTION + "\n")
                self.assertNotIn(ATTRIBUTION, out.getvalue())

    def test_leftovers_of_an_earlier_test_are_not_taken_for_output(self):
        def leave_a_socket():
            loop = [socket.socket()]                     # not closed, and only the garbage collector can find it
            loop.append(loop)
        ignored = io.StringIO()
        with warnings.catch_warnings(), contextlib.redirect_stderr(ignored):
            warnings.simplefilter("always")
            gc.collect()
            gc.disable()                                 # so that it is certainly still there
            try:
                leave_a_socket()
                with streams() as (_, err):
                    gc.collect()
                self.assertEqual(err.getvalue(), "")
                self.assertIn("unclosed", ignored.getvalue())
                with streams() as (_, err):              # one that is left inside is still reported
                    leave_a_socket()
                    gc.collect()
                self.assertIn("unclosed", err.getvalue())
            finally:
                gc.enable()

    def test_only_where_that_data_is_used(self):
        for name in s.SCRIPTS:
            self.assertEqual(s.source(name).count(ATTRIBUTION), 2 if name in LEAGUES else 1, name)      # and in the CSV
        for name in ("club_backtest", "tools/recalculate_priors"):
            self.assertNotIn(ATTRIBUTION, s.source(name), name)


class BringYourOwnKey(unittest.TestCase):
    def test_example_file_holds_placeholders_only(self):
        text = read(".env.example")
        lines = [line for line in text.splitlines() if line.strip() and not line.startswith("#")]
        self.assertEqual(lines, ["FOOTBALL_DATA_KEY=your_football_data_org_key_here"])
        # Not even in a comment: a normal run never uses it.
        self.assertNotIn("APISPORTS_KEY", text.upper())

    def test_documents_name_the_keys_the_scripts_read(self):
        used = set()
        for name in s.SCRIPTS:
            source = s.source(name)
            keys = {"FOOTBALL_DATA_KEY"}                 # the default of _load_api_key
            for call in (n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Call)):
                if getattr(call.func, "id", "") == "_load_api_key" and call.args:
                    keys.add(call.args[0].value)
            self.assertEqual("APISPORTS_KEY" in keys, name == "regular_prediction_model")
            self.assertIn('def _load_api_key(var="FOOTBALL_DATA_KEY"', source)
            self.assertIn('headers={"X-Auth-Token": API_KEY}', source)
            used |= keys
        self.assertEqual(used, set(s.KEYS))
        for path in ("README.md", "SETUP.md"):
            text = read(path)
            self.assertEqual(set(re.findall(r"\b[A-Z]+(?:_[A-Z]+)*_KEY\b", text)) - {"API_KEY"}, used, path)
            self.assertIn("https://www.football-data.org/client/register", text)
        self.assertIn("`X-Auth-Token`", read("SETUP.md"))

    def test_no_instruction_puts_a_key_in_a_command(self):
        for path in DOCS:
            for block in re.findall(r"```\w*\n(.*?)```", read(path), re.S):
                self.assertNotRegex(block, r"(?i)(FOOTBALL_DATA|APISPORTS)_KEY", path)

    def test_places_searched_in_the_documented_order(self):
        places = flat(read("SETUP.md").split("### Where the scripts look\n")[1].split("\n### ")[0])
        self.assertRegex(places, r"1\. The `FOOTBALL_DATA_KEY` environment variable\. 2\. `\.env` in the same folder as the script\. "
                                 r"3\. `\.env` in the folder above")
        for name in s.SCRIPTS:
            mod = s.load(name)
            with self.subTest(script=name), tempfile.TemporaryDirectory() as above:
                beside = os.path.join(above, "repo")
                os.mkdir(beside)
                for folder, key in ((above, "fromAbove1"), (beside, "fromBeside1")):
                    with s.environment(), mock.patch.object(mod, "__file__", os.path.join(beside, "script.py")):
                        with open(os.path.join(folder, ".env"), "w", encoding="utf-8") as f:
                            f.write(f"FOOTBALL_DATA_KEY={key}\n")
                        self.assertEqual(mod._load_api_key(), key)
                        os.environ["FOOTBALL_DATA_KEY"] = "fromEnv1"
                        self.assertEqual(mod._load_api_key(), "fromEnv1")
                        os.environ["FOOTBALL_DATA_KEY"] = "not a key"         # it stops, and does not try the files
                        with self.assertRaises(SystemExit):
                            mod._load_api_key()

    def test_error_messages_are_the_documented_ones(self):
        setup, source = read("SETUP.md"), s.source("pl_model")
        for message in (" is not set", " is set, but it is not a valid key"):
            self.assertIn("`FOOTBALL_DATA_KEY" + message + "`", setup)
            self.assertIn('"' + message, source)
        self.assertIn("`.env could not be read`", setup)
        self.assertIn('".env could not be read', source)


if __name__ == "__main__":
    unittest.main()
