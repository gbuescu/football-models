"""API keys never reach the output, an exception or another host.

Every key here is made up. Requests go to servers on this computer only."""
import ast
import functools
import os
import tempfile
import time
import unittest
import urllib.request
from unittest import mock

from tests import _support as s

MARK = "Q7Q7Q7"                             # part of every made-up key: must never be shown
REDIRECTS = (301, 302, 303, 307, 308)
SPORTS = "https://v3.football.api-sports.io"
# These read the key at the first request. cl_corners_model reads it when it is loaded, and has the older _open and api_get.
LATE_KEY = ("pl_model", "liga_portugal_model", "regular_prediction_model")
MALFORMED = {"line break inside": "ab\n" + s.FAKE, "Windows line break inside": s.FAKE + "\r\nab",
             "space inside": s.FAKE + " x", "tab inside": "x\t" + s.FAKE, "accent": s.FAKE + "\u00e9",
             "non-Latin character": s.FAKE + "\u20ac", "null": s.FAKE + "\0x", "one quote only": '"' + s.FAKE,
             "mixed quotes": "'" + s.FAKE + '"', "comment after it": s.FAKE + " # mine", "far too long": s.FAKE * 10}


def everything(error):
    """All the text an exception and its causes carry."""
    text = []
    while error is not None:
        text += [str(error), repr(error), repr(error.args), repr(getattr(error, "object", ""))]
        error = error.__cause__ or (None if error.__suppress_context__ else error.__context__)
    return "\n".join(text)


def per_script(test):
    """Run the test once for each script; one failing does not stop the others."""
    @functools.wraps(test)
    def run(self):
        for name in s.SCRIPTS:
            with self.subTest(script=name):
                test(self, name)
    return run


class PerScript(unittest.TestCase):
    def assertHidden(self, text):
        # Not assertNotIn: its failure message would print the text.
        self.assertFalse(MARK in text, "a (made-up) key was shown")


class LoadingTheKey(PerScript):
    def from_file(self, mod, content, var="FOOTBALL_DATA_KEY", encoding="utf-8", **kw):
        with tempfile.TemporaryDirectory() as d:
            here = os.path.join(d, "repo")
            os.mkdir(here)
            with open(os.path.join(here, ".env"), "w", encoding=encoding, newline="") as f:
                f.write(content)
            with mock.patch.object(mod, "__file__", os.path.join(here, "script.py")):
                return mod._load_api_key(var, **kw)

    @per_script
    def test_outer_whitespace_and_matching_quotes_are_removed(self, name):
        mod = s.load(name)
        for value in (s.FAKE, s.FAKE + "\n", s.FAKE + "\r\n", "\n" + s.FAKE, f"  {s.FAKE}\t",
                      f'"{s.FAKE}"', f"'{s.FAKE}'", f' "{s.FAKE}" \n', f'" {s.FAKE} "'):
            with s.environment(FOOTBALL_DATA_KEY=value):
                self.assertTrue(mod._load_api_key() == s.FAKE)
        for line in (f"FOOTBALL_DATA_KEY={s.FAKE}\r\n", f'FOOTBALL_DATA_KEY="{s.FAKE}"\n', f"  FOOTBALL_DATA_KEY= {s.FAKE} \n"):
            with s.environment():
                self.assertTrue(self.from_file(mod, "# comment\n" + line) == s.FAKE)
                self.assertTrue(self.from_file(mod, line, encoding="utf-8-sig") == s.FAKE)     # as Notepad may save it

    @per_script
    def test_malformed_keys_stop_with_a_useful_message_that_hides_the_value(self, name):
        mod = s.load(name)
        for what, value in MALFORMED.items():
            with self.subTest(what), s.environment(FOOTBALL_DATA_KEY=value.replace("\0", "\x01")), s.captured() as out:
                with self.assertRaises(SystemExit) as e:
                    mod._load_api_key()
                self.assertIn("FOOTBALL_DATA_KEY is set, but", str(e.exception))
                self.assertHidden(everything(e.exception) + out.getvalue())

    @per_script
    def test_env_file_in_another_encoding(self, name):
        mod = s.load(name)
        with s.environment(), self.assertRaises(SystemExit) as e:
            self.from_file(mod, f"FOOTBALL_DATA_KEY={s.FAKE}\n", encoding="utf-16")
        self.assertIn("UTF-8", str(e.exception))
        self.assertHidden(everything(e.exception))

    @per_script
    def test_blank_or_placeholder_counts_as_not_set(self, name):
        with open(os.path.join(s.ROOT, ".env.example"), encoding="utf-8") as f:
            example = f.read()
        mod = s.load(name)
        for content in ("", "FOOTBALL_DATA_KEY=\n", 'FOOTBALL_DATA_KEY=""\n', example):
            with s.environment(), self.assertRaises(SystemExit) as e:
                self.from_file(mod, content)
            self.assertIn("FOOTBALL_DATA_KEY is not set", str(e.exception))
            self.assertIn("football-data.org/client/register", str(e.exception))

    @per_script
    def test_environment_comes_before_the_file(self, name):
        mod = s.load(name)
        with s.environment(FOOTBALL_DATA_KEY="fromEnv1"):
            self.assertEqual(self.from_file(mod, "FOOTBALL_DATA_KEY=fromFile1\n"), "fromEnv1")
        with s.environment(FOOTBALL_DATA_KEY=" \n"):
            self.assertEqual(self.from_file(mod, "FOOTBALL_DATA_KEY=fromFile1\n"), "fromFile1")

    def test_optional_second_key(self):
        mod = s.load("regular_prediction_model")
        with s.environment():
            self.assertEqual(self.from_file(mod, "APISPORTS_KEY=\n", "APISPORTS_KEY", required=False), "")
            self.assertTrue(self.from_file(mod, f"APISPORTS_KEY={s.FAKE}\n", "APISPORTS_KEY", required=False) == s.FAKE)
        with s.environment(APISPORTS_KEY="ab\n" + s.FAKE), self.assertRaises(SystemExit) as e:
            mod._load_api_key("APISPORTS_KEY", required=False)
        self.assertHidden(everything(e.exception))


class Output(PerScript):
    """What a user sees, from loading the script to a failed or successful download."""

    def run_with(self, name, key, answer):
        with s.Server(answer) as api, s.captured() as out:
            try:
                mod = s.load(name, key)
                mod.BASE_URL = api.url
                mod.fetch_season("PL", 2025)
            except SystemExit as e:
                print(everything(e))
        return out.getvalue(), api.seen

    @per_script
    def test_key_with_a_line_break_is_cleaned_and_never_shown(self, name):
        for key in (s.FAKE + "\n", s.FAKE + "\r\n", "\n" + s.FAKE):
            out, seen = self.run_with(name, key, lambda path, n: (200, {}, b'{"matches": []}'))
            self.assertHidden(out)
            self.assertEqual(len(seen), 1)
            self.assertTrue(seen[0][1].get("X-Auth-Token") == s.FAKE)

    @per_script
    def test_malformed_key_is_never_shown_or_sent(self, name):
        for what, key in MALFORMED.items():
            with self.subTest(what):
                out, seen = self.run_with(name, key.replace("\0", "\x01"), lambda path, n: (200, {}, b'{"matches": []}'))
                self.assertHidden(out)
                self.assertEqual(len(seen), 0, "a request was sent")

    @per_script
    def test_api_failures_do_not_show_the_key(self, name):
        for answer in ((400, {}, b"{}"), (401, {}, b"{}"), (403, {}, b"{}"), (404, {}, b"{}"), (500, {}, b""), (200, {}, b"not json")):
            out, _ = self.run_with(name, s.FAKE, lambda path, n: answer)
            self.assertIn("API error", out)
            self.assertHidden(out)

    @per_script
    def test_key_is_not_in_the_address(self, name):
        _, seen = self.run_with(name, s.FAKE, lambda path, n: (200, {}, b'{"matches": []}'))
        self.assertHidden(seen[0][0])


class Redirects(PerScript):
    def destinations(self, other):
        return {"another host": f"http://localhost:{other.port}/take", "another port": f"{other.url}/take",
                "same host": "/v4/moved", "lookalike host": "https://api.football-data.org.example.invalid/v4/",
                "local file": "file:///etc/hosts", "nonsense": "http://[broken", "none given": None}

    def check(self, call, header):
        """call(address) makes one authenticated request through the script."""
        for code in REDIRECTS:
            with s.Server(lambda path, n: (200, {}, b"{}")) as other:
                for what, where in self.destinations(other).items():
                    with self.subTest(code=code, to=what), \
                            s.Server(lambda path, n: (code, {} if where is None else {"Location": where}, b"")) as api:
                        with s.captured() as out, self.assertRaises(Exception) as e:
                            call(api.url)
                        self.assertEqual(len(other.seen), 0, "the other host was contacted")
                        self.assertEqual(len(api.seen), 1, "the redirect was followed")
                        self.assertTrue(api.seen[0][1].get(header) == s.FAKE)
                        text = everything(e.exception) + out.getvalue()
                        self.assertIn(f"redirect (HTTP {code})", text)
                        self.assertHidden(text)
                        self.assertNotIn("example.invalid", text)

    @per_script
    def test_football_data_org(self, name):
        mod = s.load(name)

        def call(address):
            mod.BASE_URL = address
            mod.api_get("/x")
        self.check(call, "X-Auth-Token")

    def test_api_football(self):
        mod = s.load("regular_prediction_model")
        mod.CORNER_API_KEY = s.FAKE
        real = urllib.request.Request

        def call(address):
            with mock.patch("urllib.request.Request", lambda url, *a, **k: real(url.replace(SPORTS, address), *a, **k)):
                mod.fetch_corner_matches(1, 2025)
        self.check(call, "X-Apisports-Key")

    @per_script
    def test_a_script_reports_it_and_carries_on(self, name):
        mod = s.load(name)
        with s.Server(lambda path, n: (302, {"Location": "http://localhost:9/"}, b"")) as api, s.captured() as out:
            mod.BASE_URL = api.url
            self.assertEqual(mod.fetch_season("PL", 2025), [])
        self.assertIn("API error: ", out.getvalue())
        self.assertIn("not followed", out.getvalue())
        self.assertHidden(out.getvalue())


class Requests(PerScript):
    def test_the_first_request_reads_and_checks_the_key(self):
        """Importing needs no key. It is read once, and one that is malformed is never sent or shown."""
        for name, what, key in ((name, *entry) for name in LATE_KEY for entry in {"good": s.FAKE, **MALFORMED}.items()):
            with self.subTest(script=name, key=what), s.Server(lambda path, n: (200, {}, b"{}")) as api, s.captured() as out:
                mod = s.load(name, key="")
                self.assertIsNone(mod.API_KEY)
                mod.BASE_URL = api.url
                with s.environment(FOOTBALL_DATA_KEY=key.replace("\0", "\x01")):
                    if what == "good":
                        mod.api_get("/x")
                    else:
                        with self.assertRaises(SystemExit) as e:
                            mod.api_get("/x")
                        self.assertHidden(everything(e.exception))
                with s.environment(FOOTBALL_DATA_KEY="another1"):
                    if what == "good":
                        mod.api_get("/x")
                self.assertEqual([h.get("X-Auth-Token") == s.FAKE for _, h in api.seen], [True] * 2 if what == "good" else [])
            self.assertHidden(out.getvalue())

    @per_script
    def test_normal_answer(self, name):
        mod = s.load(name)
        with s.Server(lambda path, n: (200, {}, b'{"ok": [1]}')) as api:
            mod.BASE_URL = api.url
            self.assertEqual(mod.api_get("/x", {"season": 2025, "limit": 5}), {"ok": [1]})
        self.assertEqual([p for p, _ in api.seen], ["/x?season=2025&limit=5"])

    def limited(self, then):
        return lambda path, n: (429, {"X-RequestCounter-Reset": "7"}, b"{}") if n == 1 else then

    @per_script
    def test_waits_and_retries_once_after_429(self, name):
        mod = s.load(name)
        for then, works in (((200, {}, b'{"ok": 1}'), True), ((429, {}, b"{}"), False),
                            ((302, {"Location": "http://localhost:9/"}, b""), False)):
            with s.Server(self.limited(then)) as api, mock.patch.object(mod.time, "sleep") as sleep, s.captured() as out:
                mod.BASE_URL = api.url
                if works:
                    self.assertEqual(mod.api_get("/x"), {"ok": 1})
                else:
                    with self.assertRaises(Exception) as e:
                        mod.api_get("/x")
                    self.assertHidden(everything(e.exception))
            sleep.assert_called_once_with(8)
            self.assertEqual(len(api.seen), 2)
            self.assertHidden(out.getvalue())

    @per_script
    def test_gives_up_on_a_silent_server(self, name):
        mod = s.load(name)
        self.assertEqual(getattr(mod, "TIMEOUT", None), 30)
        mod.TIMEOUT = 0.2
        with s.Server(lambda path, n: (time.sleep(1), (200, {}, b"{}"))[1]) as api, s.captured() as out:
            mod.BASE_URL = api.url
            started = time.monotonic()
            self.assertEqual(mod.fetch_season("PL", 2025), [])
            self.assertLess(time.monotonic() - started, 0.9)
        self.assertIn("timed out", out.getvalue())


class Copies(unittest.TestCase):
    def test_the_four_scripts_share_the_same_key_and_request_code(self):
        """Each script stands alone, so the code is repeated: a fix to one must reach all."""
        for names, scripts in (({"_clean_key", "_load_api_key", "_NoRedirect"}, s.SCRIPTS), ({"_open", "api_get"}, LATE_KEY)):
            copies = []
            for script in scripts:
                found = {n.name: ast.dump(n) for n in ast.parse(s.source(script)).body if getattr(n, "name", None) in names}
                self.assertEqual(set(found), names, script)
                copies.append(found)
            for other in copies[1:]:
                self.assertTrue(other == copies[0])

    def test_no_script_bypasses_it(self):
        for script in s.SCRIPTS:
            self.assertNotIn("urlopen(", s.source(script), script)


if __name__ == "__main__":
    unittest.main()
