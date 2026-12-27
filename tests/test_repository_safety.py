"""No credential, .env, certificate or saved API answer in this repository or its history, and proof
that the scanner behind that claim (tools/scan_secrets.py) cannot pass when it did not look.

Also here: the strict test command (tests/__main__.py), the GitHub Actions workflow, and what the
scripts import. Every repository that a test changes is a temporary one."""
import ast
import contextlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zlib
from unittest import mock

from tests import _support as s
from tools import scan_secrets as scan
from tools.scan_secrets import scan_bytes, scan_name

SCANNER = os.path.join(s.ROOT, "tools", "scan_secrets.py")


def without_git_settings():
    """The environment for tests' own Git commands: no GIT_ setting of the caller's reaches them."""
    return {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}


class ThisRepository(unittest.TestCase):
    """Not skipped when there is no Git or no history: that would look like a pass."""

    @classmethod
    def setUpClass(cls):
        cls.scan = scan.Scan(s.ROOT).run()

    def test_files(self):
        self.assertGreater(self.scan.files, 0, self.scan.gaps)
        self.assertEqual([x for x in self.scan.findings if not x.startswith("history")], [])

    def test_history(self):
        self.assertEqual(self.scan.gaps, [], "the repository was NOT fully scanned")
        self.assertGreater(self.scan.commits, 0)
        self.assertGreater(self.scan.objects, self.scan.commits)
        self.assertEqual(self.scan.findings, [])
        self.assertEqual(self.scan.result, scan.FULL_PASS)

    def ignored(self, path):
        code = subprocess.run(["git", "-C", s.ROOT, "check-ignore", "-q", "--no-index", path], env=without_git_settings()).returncode
        self.assertIn(code, (0, 1))
        return code == 0

    def test_private_files_are_ignored(self):
        for path in (".env", ".env.local", "tests/.env", "server.pem", "certs/a.p12", "a.pfx", "my.key",
                     "data/cache/football-data/a.json", "data/clubs/2526_E0.csv", "premier_league_2025_26_matches.csv",
                     "run.log", "__pycache__/a.pyc", ".ipynb_checkpoints/a.ipynb", ".pytest_cache/a", ".coverage"):
            self.assertTrue(self.ignored(path), path)

    def test_project_files_are_not(self):
        tracked = subprocess.run(["git", "-C", s.ROOT, "ls-files", "-z"], env=without_git_settings(), stdout=subprocess.PIPE, check=True).stdout
        for path in (".env.example", "config.json", "data/teams.json", "docs/meta.json", "tests/fixtures/expected_predictions.json",
                     "notebook.ipynb", "LICENSE", ".github/workflows/ci.yml", *filter(None, tracked.decode().split("\0"))):
            self.assertFalse(self.ignored(path), path)


class Hidden(unittest.TestCase):
    def assertHidden(self, planted, report):
        """No run of 8 characters from a planted secret is in the report."""
        report = str(report)
        for secret in re.findall(rb"[\w\-]{8,}", planted):
            if re.search(rb"\d", secret):
                text = secret.decode()
                self.assertFalse(any(text[i:i + 8] in report for i in range(len(text) - 7)), "the report shows a (made-up) secret")


class Detector(Hidden):
    """Every secret here is made up, and put together at run time so that this file stays clean."""
    HEX = b"0f1e2d3c" * 4
    JWT = b"ey" + b"J" + b"a1B2c3" * 3 + (b"." + b"a1B2c3" * 3) * 2
    PLANTED = {
        "football-data.org key": b'API_KEY = "' + HEX + b'"', "in a header": b"{'X-Auth-Token': '" + HEX + b"'}",
        "in .env form": b"FOOTBALL_DATA_KEY=" + HEX, "single quotes": b"k = '" + HEX + b"'", "alone in text": b"use " + HEX + b" please",
        "other format": b'APISPORTS_KEY = "' + b"Zk4w" * 5 + b'"', "password": b"password: " + b"hunter2-" * 3,
        "GitHub": b"gh" + b"p_" + b"A1b2" * 10, "AWS": b"AK" + b"IA" + b"A1B2" * 4, "Google": b"AI" + b"za" + b"A1b2C" * 7,
        "Slack": b"xo" + b"xb-" + b"12345-" * 3, "sk": b"s" + b"k-" + b"a1Z2" * 8, "JWT": JWT,
        "address": b"https://user:" + b"pa55word" + b"@host.test/", "private key": b"-----BEGIN RSA " + b"PRIVATE KEY-----",
        "API answer": b'{"matches": [{"utc' + b'Date": "", "home' + b'Team": {}}]}',
        "GitHub, older ghs": b"use gh" + b"s_" + b"A1b2" * 9, "GitHub, newer ghs": b"use gh" + b"s_123456_" + JWT,
        "GitHub, other kinds": b"gh" + b"o_" + b"A1b2" * 9, "GitHub, fine-grained": b"github" + b"_pat_" + b"A1b2_" * 12,
        "GitHub, after an underscore": b"x_gh" + b"r_" + b"A1b2" * 9,
        "GitLab": b"glp" + b"at-" + b"A1b2" * 5, "Stripe": b"sk_" + b"live_" + b"A1b2" * 5, "npm": b"np" + b"m_" + b"A1b2" * 9,
        "PyPI": b"py" + b"pi-" + b"A1b2" * 15, "PKCS 8 key": b"-----BEGIN " + b"PRIVATE KEY-----",
        "encrypted key": b"-----BEGIN ENCRYPTED " + b"PRIVATE KEY-----", "PGP key": b"-----BEGIN PGP " + b"PRIVATE KEY BLOCK-----",
        "PuTTY key": b"PuTTY-User-" + b"Key-File-3: ssh-ed25519", "certificate": b"-----BEGIN " + b"CERTIFICATE-----",
    }
    FORBIDDEN = (".env", "a/.env", ".env.local", ".env-old", "prod.env", ".envrc", "data/clubs/a.csv", "data/cache/x/a.json",
                 "liga_portugal_2025_26_matches.csv", "a.PEM", "a/b.key", "a.p12", "a.pfx", "a.p8", "a.crt", "a.jks", "a.keystore", "a.ppk",
                 "id_rsa", ".ssh/id_ed25519", ".netrc", "_netrc", ".pypirc", ".npmrc", ".git-credentials", ".aws/credentials")

    def test_finds_each_kind_without_showing_it(self):
        for what, text in self.PLANTED.items():
            with self.subTest(what):
                found = scan_bytes(b"" if what == "API answer" else b"first line\n")
                self.assertEqual(found, [])
                found = scan_bytes(text if what == "API answer" else b"first line\n" + text)
                self.assertEqual([line for line, _ in found], [1 if what == "API answer" else 2])
                self.assertHidden(text, found)

    def test_finds_each_kind_in_other_text_encodings(self):
        for what, text in self.PLANTED.items():
            for encoding in ("utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "utf-32"):
                with self.subTest(what, encoding=encoding):
                    before = "" if what == "API answer" else "caf\u00e9\r\n"
                    self.assertEqual([line for line, _ in scan_bytes((before + text.decode()).encode(encoding))], [1 if not before else 2])
                    self.assertEqual(scan_bytes("KEY=your_key_here_1234567890\r\n".encode(encoding)), [])

    def test_ignores_placeholders_checksums_and_code(self):
        for text in (b"FOOTBALL_DATA_KEY=your_football_data_org_key_here", b"export FOOTBALL_DATA_KEY=your_key_here", b"APISPORTS_KEY=",
                     b"API_KEY  = _load_api_key()", b'"X-Auth-Token": API_KEY', b"sha256 " + b"0f1e2d3c" * 8, b"commit " + b"0f1e2d3c" * 5,
                     b"https://www.football-data.org/client/register", b"key = lambda name: name_with_no_digits"):
            self.assertEqual(len(scan_bytes(text)), 0, text)

    def test_forbidden_names(self):
        for path in self.FORBIDDEN:
            self.assertEqual(len(scan_name(path)), 1, path)
        for path in (".env.example", "a/.env.example", "data/teams.json", "docs/environment.md", "tests/fixtures/a.json", "keys.py", "idea_rsa.md"):
            self.assertEqual(scan_name(path), [], path)


class Repositories(Hidden):
    """A small clean repository in a temporary folder, copied for each test."""
    KEY = b'API_KEY = "' + Detector.HEX + b'"\n'

    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.start = os.path.join(folder.name, "start")
        os.mkdir(cls.start)
        cls.git("init", "-q", "--template=", cwd=cls.start)
        cls.git("checkout", "-q", "-b", "main", cwd=cls.start)
        with open(os.path.join(cls.start, "a.py"), "wb") as f:
            f.write(b"print(1)\n")
        cls.git("add", "a.py", cwd=cls.start)
        cls.git("commit", "-q", "-m", "x", cwd=cls.start)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.dir = self.copy("repo")

    def copy(self, name):
        return shutil.copytree(self.start, os.path.join(self.folder, name))

    @staticmethod
    def git(*args, cwd, stdin=None):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false",
                               "-c", "core.autocrlf=false", "-c", "core.hooksPath=", "-c", "gc.auto=0", "-c", "protocol.file.allow=always", *args],
                              cwd=cwd, check=True, input=stdin, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=without_git_settings()).stdout.strip()

    def here(self, *args, **kw):
        return self.git(*args, cwd=self.dir, **kw)

    def write(self, path, body):
        full = os.path.join(self.dir, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(body)

    def commit(self, path, body, message="x"):
        self.write(path, body)
        self.here("add", "-f", path)
        self.here("commit", "-q", "-m", message)

    def hide_in_history(self):
        """A key that is gone from the files, but not from the history."""
        self.commit("a.py", self.KEY)
        self.commit("a.py", b"print(2)\n")

    def scan(self, folder=None, **environment):
        """-> (exit code, what is printed), as the command does it"""
        with mock.patch.dict(os.environ, environment), s.captured() as out:
            code = scan.main([folder or self.dir])
        text = out.getvalue()
        self.assertHidden(Detector.HEX, text)
        self.assertEqual(text.rstrip().rsplit("\n", 1)[-1], "Result: " + {0: "FULL PASS", 1: "FAIL", 2: "INCOMPLETE"}[code])
        return code, text

    def assertPass(self, **kw):
        code, text = self.scan(**kw)
        self.assertEqual(code, 0, text)
        return text

    def assertFail(self, *where, count=1, **kw):
        code, text = self.scan(**kw)
        self.assertEqual((code, text.count("FOUND: ")), (1, count), text)
        for x in where:
            self.assertIn(x, text)
        return text

    def assertIncomplete(self, *why, **kw):
        code, text = self.scan(**kw)
        self.assertEqual(code, 2, text)
        self.assertIn("NOT INSPECTED: ", text)
        for x in why:
            self.assertIn(x, text)
        return text


class TemporaryRepositories(Repositories):
    """What is found, and where."""

    def test_clean(self):
        self.assertIn("Read: 1 files, 1 commits, 3 objects", self.assertPass())

    def test_new_and_tracked_files(self):
        self.write("new.py", self.KEY)
        self.write("a.py", self.KEY)
        self.assertFail("FOUND: new.py, line 1: ", "FOUND: a.py, line 1: ", count=2)

    def test_staged_then_cleaned_file(self):
        self.write("a.py", self.KEY)
        self.here("add", "a.py")
        self.write("a.py", b"print(1)\n")
        self.assertFail("FOUND: a.py (staged), line 1: ")

    def test_removed_from_the_files_but_still_in_history(self):
        self.commit("a.py", self.KEY)
        self.commit("a.py", b"API_KEY = load()\n")
        self.assertFail("FOUND: history: blob ")

    def test_commit_message_and_deleted_env_file(self):
        self.commit("b.py", b"\n", "use " + Detector.HEX.decode())
        self.assertFail("FOUND: history: commit ")
        self.commit(".env", b"A=1\n")
        self.here("rm", "-q", ".env")
        self.here("commit", "-q", "-m", "x")
        self.assertNotIn(".env", self.assertFail(": environment file", count=2))

    def test_merged_history_is_included_and_other_branches_are_not(self):
        self.here("checkout", "-q", "-b", "side")
        self.commit("s.py", self.KEY)
        self.here("tag", "-a", "elsewhere", "-m", "use " + Detector.HEX.decode())
        self.here("checkout", "-q", "main")
        self.commit("m.py", b"\n")
        self.assertIn("Not covered: other branches", self.assertPass())
        self.here("merge", "-q", "--no-ff", "-m", "x", "side")
        self.assertFail("history: blob ", "history: tag ", "FOUND: s.py, line 1", "s.py (staged)", count=4)

    def test_shallow_and_partial_clones_are_reported_as_incomplete(self):
        self.hide_in_history()
        self.here("config", "uploadpack.allowFilter", "true")
        for option, why in (("--depth=1", "shallow clone"), ("--filter=blob:none", "missing or damaged"), ("--filter=tree:0", "missing or damaged")):
            with self.subTest(option):
                clone = self.dir + option.strip("-").replace("=", "").replace(":", "")
                self.here("clone", "-q", option, "file://" + ("" if self.dir[0] == "/" else "/") + self.dir.replace(os.sep, "/"), clone)
                before = self.everything_in(clone)
                self.assertIncomplete(why, folder=clone)
                self.assertEqual(self.everything_in(clone), before, "the scan downloaded or wrote something")

    def everything_in(self, folder):
        found = {}
        for where, _, names in os.walk(folder):
            for name in names:
                with open(os.path.join(where, name), "rb") as f:
                    found[os.path.join(where, name)] = f.read()
        return found

    def test_changes_nothing(self):
        self.hide_in_history()
        before = self.everything_in(self.folder)
        self.assertFail()
        self.assertEqual(self.everything_in(self.folder), before)
        root = os.path.realpath(s.ROOT)
        self.assertNotEqual(os.path.commonpath([root, os.path.realpath(self.folder)]) if root[0] == os.path.realpath(self.folder)[0] else "", root)

    def test_each_kind_of_credential_in_a_file_and_in_history(self):
        for i, text in enumerate(Detector.PLANTED.values()):
            self.write(f"f{i}.txt", text)
        self.here("add", "-A")
        n = len(Detector.PLANTED)
        texts = [self.assertFail(count=2 * n)]                       # the file and its staged copy
        self.here("commit", "-q", "-m", "x")
        self.here("rm", "-q", "-r", ".")
        self.commit("a.py", b"print(1)\n")
        texts.append(self.assertFail("history: blob", count=n))
        for text in Detector.PLANTED.values():
            self.assertHidden(text, texts)

    def test_private_files_in_the_folder_and_in_history_are_not_named(self):
        for path in Detector.FORBIDDEN:
            if path != "_netrc":                                     # as .netrc
                self.write(path, b"A=1\n")
        n = len(Detector.FORBIDDEN) - 1
        texts = [self.assertFail("environment file", "private key or certificate file", "credentials file", count=n)]
        self.here("add", "-A")
        self.here("commit", "-q", "-m", "x")
        self.here("rm", "-q", "-r", ".")
        self.commit("a.py", b"print(1)\n")
        texts.append(self.assertFail("history: a file in the main folder (name not shown), in commit ", count=n))
        for path in Detector.FORBIDDEN:
            name = path if path.endswith("/credentials") else path.rsplit("/", 1)[-1]       # "credentials file" is the description
            self.assertFalse(re.search(r"(?<![\w.])" + re.escape(name), "".join(texts)), "a private file was named")

    def test_env_file_renamed_later(self):
        self.commit(".env", b"A=1\n")
        self.here("mv", ".env", "settings.txt")
        self.here("commit", "-q", "-m", "x")
        self.assertFail("history: ", ": environment file")

    def test_placeholders_and_the_example_file(self):
        self.commit(".env.example", b"FOOTBALL_DATA_KEY=your_football_data_org_key_here\n")
        self.commit("b.py", b"API_KEY = 'example-key-1234567890'\nsha = '" + b"0f1e2d3c" * 8 + b"'\n")
        self.assertPass()

    def test_other_encodings(self):
        self.commit("notes.txt", self.KEY.decode().encode("utf-16"))
        self.assertFail("FOUND: notes.txt, line 1", "history: blob", "(staged)", count=3)

    def test_key_in_a_file_name(self):
        self.commit("k/" + Detector.HEX.decode() + ".txt", b"\n")
        self.assertFail("FOUND: a file 1 folder down (name not shown): 32-character", "FOUND: history: a file 1 folder down", count=2)

    def test_tag_messages_on_the_scanned_history(self):
        self.here("tag", "-a", "v1", "-m", "use " + Detector.HEX.decode())
        self.assertFail("history: tag ")
        self.here("tag", "-a", "v2", "-m", "x", "v1")                # reached only through the second tag
        self.here("tag", "-d", "v1")
        self.assertFail("history: tag ")

    def test_link_is_not_followed(self):
        self.write("a.py", b"print(1)\n")
        with mock.patch("os.path.islink", lambda path: path.endswith("a.py")), mock.patch("os.readlink", lambda path: "/" + Detector.HEX.decode()):
            self.assertFail("FOUND: a.py, line 1")

    def test_control_characters_in_a_name_are_not_printed(self):
        self.assertEqual(scan.shown("a\n::error::x"), "'a\\n::error::x'")


class IncompleteScans(Repositories):
    """Whatever cannot be inspected, the exit code is 2: never 0."""

    def test_not_a_git_folder(self):
        self.write("a.py", self.KEY)
        shutil.rmtree(os.path.join(self.dir, ".git"), onerror=lambda f, path, _: (os.chmod(path, 0o700), f(path)))
        self.assertIncomplete("not a Git checkout")
        inside = os.path.join(self.copy("outer"), "inside")          # a plain folder inside someone else's repository
        os.mkdir(inside)
        self.assertIncomplete("not a Git checkout", folder=inside)
        self.assertIncomplete("not a Git checkout", folder=os.path.join(self.folder, "nowhere"))

    def test_git_is_missing_or_cannot_be_started(self):
        self.hide_in_history()
        nothing = os.path.join(self.folder, "nothing")
        os.mkdir(nothing)
        self.assertIncomplete("Git was not found", PATH=nothing)
        with mock.patch.object(scan.subprocess, "run", side_effect=PermissionError(13, "denied")):
            self.assertIncomplete("Git could not be started")

    def test_git_refuses_to_read_the_repository(self):
        self.hide_in_history()
        real = scan.Scan.environment
        other_owner = dict(GIT_TEST_ASSUME_DIFFERENT_OWNER="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        with mock.patch.object(scan.Scan, "environment", lambda self: {**real(self), **other_owner}):
            self.assertIncomplete("Git reported a problem (git rev-parse, exit code 128)")

    def test_damaged_git_folder(self):
        for what in ("HEAD", "config", "index", "everything"):
            with self.subTest(what):
                git = os.path.join(self.copy(what), ".git")
                if what == "everything":
                    os.rename(git, git + "-moved")
                    os.mkdir(git)
                else:
                    with open(os.path.join(git, what), "wb") as f:
                        f.write(b"junk")
                self.assertIncomplete("Git reported a problem", folder=os.path.dirname(git))

    def test_no_commits_yet(self):
        os.mkdir(os.path.join(self.folder, "empty"))
        self.git("init", "-q", "--template=", cwd=os.path.join(self.folder, "empty"))
        self.assertIncomplete("Git reported a problem", folder=os.path.join(self.folder, "empty"))

    def damage(self, sha, how):
        path = os.path.join(self.dir, ".git", "objects", sha[:2], sha[2:])
        os.chmod(path, 0o600)
        os.remove(path)
        if how == "a folder in its place":                           # cannot be opened, whoever runs the test
            os.mkdir(path)
        elif how != "missing":
            with open(path, "wb") as f:
                f.write(b"rubbish" if how == "corrupt" else zlib.compress(b"blob 3\0abc"))

    def test_missing_corrupt_and_unreadable_history(self):
        self.commit("old.txt", b"old text\n")
        self.here("rm", "-q", "old.txt")
        self.here("commit", "-q", "-m", "x")
        whole = self.dir
        for what in ("HEAD~1:old.txt", "HEAD~1^{tree}", "HEAD~1"):
            sha = self.git("rev-parse", what, cwd=whole).decode()
            for how in ("missing", "corrupt", "swapped for another", "a folder in its place"):
                with self.subTest(what, how=how):
                    self.dir = shutil.copytree(whole, os.path.join(self.folder, "damaged"))
                    self.damage(sha, how)
                    self.assertIncomplete()
                    shutil.rmtree(self.dir, onerror=lambda f, path, _: (os.chmod(path, 0o700), f(path)))

    def test_missing_staged_file(self):
        self.write("b.py", b"print(3)\n")
        self.here("add", "b.py")
        self.damage(self.here("rev-parse", ":b.py").decode(), "missing")
        self.assertIncomplete("1 staged files could not be read")

    def test_git_stops_half_way(self):
        """Git 2.43 stops at the first missing object of a partial clone, where newer versions carry on."""
        self.hide_in_history()
        real = scan.Scan.git
        for keep in (0, 40, 400):
            def git(scanner, *args, **kw):
                out = real(scanner, *args, **kw)
                if args[0] == "cat-file":
                    scanner.gaps.append("Git reported a problem (git cat-file, exit code 128)")
                    return out[:keep]
                return out
            with self.subTest(keep), mock.patch.object(scan.Scan, "git", git):
                self.assertIncomplete("git cat-file, exit code 128", "missing or damaged")

    def test_git_leaves_out_part_of_the_history(self):
        self.commit("b.py", b"print(3)\n")
        real = scan.Scan.git
        left_out = self.here("rev-parse", "HEAD:b.py")
        with mock.patch.object(scan.Scan, "git", lambda scanner, *args, **kw: b"\n".join(
                line for line in real(scanner, *args, **kw).split(b"\n") if args[0] != "rev-list" or not line.startswith(left_out))):
            self.assertIncomplete("Git did not list them")

    def test_environment_that_points_somewhere_else(self):
        other = self.copy("other")
        self.hide_in_history()
        git = os.path.join(other, ".git")
        away = {"GIT_DIR": git, "GIT_WORK_TREE": other, "GIT_COMMON_DIR": git, "GIT_INDEX_FILE": os.path.join(git, "index"),
                "GIT_OBJECT_DIRECTORY": os.path.join(git, "objects"), "GIT_ALTERNATE_OBJECT_DIRECTORIES": os.path.join(git, "objects"),
                "GIT_GRAFT_FILE": os.path.join(git, "grafts"), "GIT_SHALLOW_FILE": os.path.join(git, "shallow")}
        # This history holds a key and the other one does not: each setting is ignored, so the key is found.
        self.assertIn("The scan is also incomplete", self.assertFail("history: blob ", *away, **away))
        for name, value in away.items():                             # and on a clean repository it is still no pass
            with self.subTest(name):
                self.assertIncomplete(f"the environment variable {name} points", folder=self.start, **{name: value})

    def test_environment_that_points_here_is_fine(self):
        git = os.path.join(self.dir, ".git")                         # as Git itself sets it when it runs a hook
        self.assertPass(GIT_DIR=git, GIT_WORK_TREE=self.dir, GIT_INDEX_FILE=os.path.join(git, "index"), GIT_PREFIX="")

    def test_settings_that_point_somewhere_else(self):
        self.here("config", "core.worktree", self.copy("other"))
        self.assertIncomplete("a different folder")

    def test_grafts_and_replacements_that_hide_history(self):
        self.hide_in_history()
        head, first = self.here("rev-parse", "HEAD").decode(), self.here("rev-list", "--max-parents=0", "HEAD").decode()
        os.makedirs(os.path.join(self.dir, ".git", "info"), exist_ok=True)
        grafts = os.path.join(self.dir, ".git", "info", "grafts")
        with open(grafts, "w") as f:
            f.write(head + "\n")                                     # "this commit has no parents"
        self.assertFail("history: blob ", "grafts file")             # they are ignored, so the key is found
        os.remove(grafts)
        self.here("replace", head, first)
        self.assertFail("history: blob ", "replacement objects")
        self.here("reset", "-q", "--hard", first)
        self.assertIncomplete("replacement objects")                 # nothing to find, and still not a pass

    def test_submodules_and_repositories_inside(self):
        self.here("update-index", "--add", "--cacheinfo", "160000," + "1" * 40 + ",sub")
        self.assertIncomplete("there is a submodule")
        self.here("commit", "-q", "-m", "x")
        self.here("rm", "-q", "--cached", "sub")
        self.here("commit", "-q", "-m", "x")
        self.assertIncomplete("the history contains a submodule")
        self.dir = self.copy("second")
        shutil.copytree(self.start, os.path.join(self.dir, "inside"))
        self.assertIncomplete("a Git repository of its own")

    def test_file_that_cannot_be_read(self):
        self.write("a.py", self.KEY)

        def refuse(path, *args, **kw):
            if str(path).endswith("a.py"):
                raise PermissionError(13, "denied", path)
            return open(path, *args, **kw)
        with mock.patch.object(scan, "open", refuse, create=True):
            self.assertIncomplete("a.py: could not be read")

    def test_deleted_file_is_read_from_git(self):
        os.remove(os.path.join(self.dir, "a.py"))
        self.assertPass()

    def test_any_message_from_git_counts(self):
        real = subprocess.run

        def noisy(args, **kw):
            done = real(args, **kw)
            if "ls-files" in args:
                done.stderr = b"warning: could not open directory 'x/': Permission denied"     # Git still exits with 0
            return done
        with mock.patch.object(scan.subprocess, "run", noisy):
            self.assertNotIn("x/", self.assertIncomplete("git ls-files, exit code 0"))

    def test_commit_changes_during_the_scan(self):
        with mock.patch.object(scan.Scan, "check_tags", lambda scanner: self.commit("b.py", b"\n")):
            self.assertIncomplete("another commit was checked out")

    def test_starts_as_incomplete_and_needs_every_check(self):
        self.assertEqual(scan.Scan(self.dir).result, scan.INCOMPLETE)
        steps = ("check_repository", "check_files", "check_staged", "check_history", "check_tags", "check_head")
        self.assertEqual(len(steps), len(scan.CHECKS))
        for step in steps:
            for error in (scan.Incomplete("x"), RuntimeError(Detector.HEX.decode())):
                with self.subTest(step, error=type(error).__name__), mock.patch.object(scan.Scan, step, side_effect=error):
                    self.assertIncomplete()
        for check in scan.CHECKS:
            done = scan.Scan(self.dir)
            done.done = set(scan.CHECKS) - {check}
            self.assertEqual(done.result, scan.INCOMPLETE, check)

    def command(self, *args, code=None):
        run = [sys.executable, "-B", *(["-c", code] if code else [SCANNER]), *args]
        done = subprocess.run(run, cwd=self.folder, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertHidden(Detector.HEX, done.stdout)
        return done.returncode

    def test_exit_codes_of_the_command(self):
        self.assertEqual(self.command(self.dir), 0)
        self.assertEqual(self.command(self.folder), 2)
        self.assertEqual([self.command("--help"), self.command(self.dir, "extra")], [2, 2])     # nothing was scanned
        crash = "import runpy, sys; sys.argv = ['x', sys.argv[1]]; print()\n" \
                "class Broken:\n    def write(self, text): raise OSError\n    flush = write\n" \
                f"sys.stdout = Broken(); runpy.run_path({SCANNER!r}, run_name='__main__')"
        self.assertEqual(self.command(self.dir, code=crash), 2)
        self.hide_in_history()
        self.assertEqual(self.command(self.dir), 1)


class StrictRunner(unittest.TestCase):
    """python -B -m tests, on small made-up test folders."""
    GOOD = "import unittest\nclass A(unittest.TestCase):\n    def test_a(self):\n        pass\n"

    def run_on(self, **files):
        with tempfile.TemporaryDirectory() as folder:
            tests = os.path.join(folder, "tests")
            os.mkdir(tests)
            shutil.copy(os.path.join(s.ROOT, "tests", "__main__.py"), tests)
            for name, text in {"__init__": "", **files}.items():
                with open(os.path.join(tests, name + ".py"), "w", encoding="utf-8") as f:
                    f.write(text)
            done = subprocess.run([sys.executable, "-B", "-m", "tests"], cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        return done.returncode, done.stdout.decode()

    def test_passes_only_when_everything_ran(self):
        code, out = self.run_on(test_a=self.GOOD, test_b=self.GOOD, helper="x = 1\n")
        self.assertEqual(code, 0, out)
        self.assertIn("Test files: 2. Tests defined: 2. Tests run: 2.", out)
        self.assertIn("Result: ALL TESTS PASSED, none skipped", out)

    def test_every_other_outcome_fails(self):
        test = self.GOOD.replace("        pass", "        {}")
        cases = {"a failure": (test.format("self.fail()"), "failed: "), "an error": (test.format("1 / 0"), "stopped with an error: "),
                 "sys.exit(0) in a test": (test.format("raise SystemExit(0)"), "stopped with an error: "),
                 "a skipped test": (test.format("self.skipTest('x')"), "skipped: "),
                 "a skipped subtest": (test.format("\n        with self.subTest(1):\n            self.skipTest('x')"), "skipped: "),
                 "a skipped class": (self.GOOD.replace("class", "@unittest.skip('x')\nclass"), "skipped: "),
                 "a skipped file": ("import unittest\nraise unittest.SkipTest('x')\n", "could not be imported: SkipTest"),
                 "an expected failure": (test.format("self.fail()").replace("    def", "    @unittest.expectedFailure\n    def"), "was expected to fail: "),
                 "an unexpected success": (self.GOOD.replace("    def", "    @unittest.expectedFailure\n    def"), "passed but was expected"),
                 "a failed import": ("import no_such_module\n", "could not be imported: ModuleNotFoundError"),
                 "sys.exit(0) on import": ("raise SystemExit(0)\n", "could not be imported: SystemExit"),
                 "a syntax error": ("def\n", "could not be read: SyntaxError"), "a file without tests": ("x = 1\n", "has no tests"),
                 "a test outside a class": (self.GOOD + "def test_b():\n    pass\n", "outside a class"),
                 "a class that is not a test case": (self.GOOD + "class B:\n    def test_b(self):\n        pass\n", "never ran: tests.test_b.B.test_b"),
                 "a test defined twice": (self.GOOD + "    def test_a(self):\n        pass\n", "defined twice"),
                 "a test hidden by load_tests": (self.GOOD + "def load_tests(*args):\n    return unittest.TestSuite()\n", "never ran: ")}
        for what, (text, why) in cases.items():
            with self.subTest(what):
                code, out = self.run_on(test_a=self.GOOD, test_b=text)
                self.assertEqual(code, 1, out)
                self.assertIn(why, out)
        code, out = self.run_on(test_a=self.GOOD, more_tests=self.GOOD)
        self.assertEqual((code, "never ran: tests.more_tests.A.test_a" in out), (1, True), out)
        self.assertEqual(self.run_on()[0], 1)


class Workflow(unittest.TestCase):
    """The settings of .github/workflows/ci.yml that keep it safe and complete."""
    ACTIONS = {"actions/checkout": "3d3c42e5aac5ba805825da76410c181273ba90b1", "actions/setup-python": "6d4fd22b20465ccc0f7354476588e8df7c9ca0e0"}

    def setUp(self):
        with open(os.path.join(s.ROOT, ".github", "workflows", "ci.yml"), encoding="utf-8") as f:
            self.text = "\n".join(line.split(" #")[0].rstrip() for line in f if not line.lstrip().startswith("#")) + "\n"

    def test_actions_are_pinned_to_full_commits(self):
        used = re.findall(r"uses:\s*(\S+)", self.text)
        self.assertEqual(sorted(used), sorted(f"{name}@{sha}" for name, sha in self.ACTIONS.items()))

    def test_triggers_and_permissions(self):
        self.assertIn("\non:\n  push:\n    branches: [main]\n  pull_request:\n    branches: [main]\n\npermissions:\n  contents: read\n\njobs:\n", self.text)
        self.assertEqual(self.text.count("permissions:"), 1)
        for text in ("pull_request_target", "workflow_run", "github.token", "GITHUB_TOKEN", ": write", "write-all", "continue-on-error", "|| true"):
            self.assertNotIn(text, self.text)
        self.assertNotRegex(self.text, r"\bsecrets\s*[.\[]")

    def test_nothing_from_the_event_is_put_into_a_command(self):
        self.assertEqual(set(re.findall(r"\$\{\{\s*([\w.\-]+)\s*\}\}", self.text)), {"matrix.os", "matrix.python"})
        for line in re.findall(r"(?m)^\s*(?:- )?run:.*$", self.text):
            self.assertNotIn("${{", line)

    def test_full_history_matrix_and_steps(self):
        for text in ("fetch-depth: 0\n", "persist-credentials: false\n", "timeout-minutes: ", "os: [ubuntu-24.04, windows-2025]\n",
                     'python: ["3.12", "3.15"]\n', "run: python -B tools/scan_secrets.py\n", "run: python -B -m tests\n", "compileall", "import pl_model"):
            self.assertEqual(self.text.count(text), 1, text)

    def test_documents_give_the_same_python_versions(self):
        for path in ("README.md", "SETUP.md", "HANDOFF.md"):
            with open(os.path.join(s.ROOT, path), encoding="utf-8") as f:
                text = " ".join(f.read().split())
            self.assertTrue("Python 3.12 or newer" in text, path)
            self.assertEqual(re.findall(r"\b3\.(?:[6-9]|1[01])\b(?!\.)", text), [], path)
            for part in ("Ubuntu 24.04", "Windows Server 2025", "3.15", "python -B -m tests", "python -B tools/scan_secrets.py"):
                self.assertTrue(part in text, f"{path}: {part}")
            for part in scan.EXIT_CODES:
                self.assertTrue(f"`{part}`" in text, f"{path}: {part}")


class Dependencies(unittest.TestCase):
    def test_scripts_use_only_the_standard_library(self):
        for name in (*s.SCRIPTS, "club_backtest", "tools/recalculate_priors", "tools/scan_secrets", "tests/__main__"):
            used = {(a.name if isinstance(n, ast.Import) else n.module).split(".")[0] for n in ast.walk(ast.parse(s.source(name)))
                    if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
            self.assertEqual(used - set(sys.stdlib_module_names), set(), name)


if __name__ == "__main__":
    unittest.main()
