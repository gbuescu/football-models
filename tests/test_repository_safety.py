"""No credential, .env, certificate or saved API answer in this repository or its history.

Looks at the files Git tracks or would add, what is staged, and every commit behind the one
checked out. Other branches are not looked at. A finding says where and what kind, never the value.

It knows common key formats and values assigned to key-like names. It cannot recognise every
possible secret, so a clean result is not proof that there is none."""
import ast
import os
import re
import subprocess
import sys
import tempfile
import unittest

from tests import _support as s

PLACEHOLDER = re.compile(rb"(?i)your[_-]|example|placeholder|dummy|synthetic|changeme|x{6,}|<")
PATTERNS = {
    # football-data.org and API-Football keys. Checksums are 64 characters and commit ids 40.
    "32-character hexadecimal key": rb"(?<![0-9A-Za-z])([0-9a-fA-F]{32})(?![0-9A-Za-z])",
    "value given to a key, token or password": rb"(?i)(?:key|token|secret|passw(?:or)?d)[\"']?\s*[:=,]\s*[\"']?([A-Za-z0-9_\-]{16,})",
    "GitHub token": rb"\b(gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})",
    "AWS access key": rb"\b((?:AKIA|ASIA)[0-9A-Z]{16})\b",
    "Google API key": rb"\b(AIza[0-9A-Za-z_\-]{35})",
    "Slack token": rb"\b(xox[abprs]-[0-9A-Za-z\-]{10,})",
    "secret API key": rb"\b(sk-[A-Za-z0-9_\-]{20,})",
    "JSON web token": rb"\b(eyJ[\w\-]{10,}\.[\w\-]{10,}\.[\w\-]{10,})",
    "password in an address": rb"\w://[^/\s:@\"'{]+:([^/\s@\"'{]{6,})@",
    "private key": rb"(-----BEGIN [A-Z ]*PRIVATE KEY-----)",
}
PATTERNS = {kind: re.compile(p) for kind, p in PATTERNS.items()}
FORBIDDEN = re.compile(r"(^|/)\.env(?!\.example$)(\.[^/]*)?$|^data/(cache|clubs)/|_matches\.csv$|\.(pem|p12|pfx|key)$", re.I)


def scan_bytes(data):
    """-> [(line, kind and length)]"""
    found = {}
    for kind, pattern in PATTERNS.items():
        for m in pattern.finditer(data):
            value = m.group(1)
            if kind != "private key" and (PLACEHOLDER.search(value) or not re.search(rb"\d", value)):
                continue                     # a placeholder, or a name such as load_api_key_from_file
            found.setdefault(m.start(1), f"{kind} ({len(value)} characters)")
    if b'"utcDate"' in data and b'"homeTeam"' in data and data.lstrip()[:1] in (b"{", b"["):
        found.setdefault(0, "saved API answer")
    return [(data.count(b"\n", 0, at) + 1, what) for at, what in sorted(found.items())]


class Repository:
    def __init__(self, root):
        self.root = root

    def git(self, *args, stdin=None):
        # No index refresh, no replaced objects, and no download of objects a partial clone lacks.
        env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0")
        return subprocess.run(["git", "-C", self.root, *args], input=stdin, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, env=env, check=True).stdout

    def is_checkout(self):
        """True only for this folder's own repository, not one it happens to sit inside."""
        try:
            return self.git("rev-parse", "--show-prefix").strip() == b""
        except (OSError, subprocess.CalledProcessError):
            return False

    def paths(self, *args):
        return sorted({p for p in self.git("ls-files", "-z", *args).decode("utf-8", "replace").split("\0") if p})

    def scan_files(self):
        """-> (findings, number of files). Tracked files, and new ones that are not ignored."""
        found, paths = [], self.paths("--cached", "--others", "--exclude-standard")
        for path in paths:
            if FORBIDDEN.search(path):
                found.append(f"{path}: must not be published")
            try:
                with open(os.path.join(self.root, path), "rb") as f:
                    found += [f"{path}, line {line}: {what}" for line, what in scan_bytes(f.read())]
            except OSError:
                pass                         # deleted, but still tracked: the staged copy is read below
        staged = {line.split()[1]: line.split(b"\t", 1)[1].decode("utf-8", "replace")
                  for line in self.git("ls-files", "-z", "--stage").split(b"\0") if line}
        bodies, _ = self.objects(staged)
        found += [f"{staged[sha]} (staged), line {line}: {what}" for sha, _, body in bodies for line, what in scan_bytes(body)]
        return found, len(paths)

    def objects(self, ids):
        """-> ([(id, type, content)], number missing)"""
        raw, i, out, missing = self.git("cat-file", "--batch", stdin=b"\n".join(ids) + b"\n") if ids else b"", 0, [], 0
        while i < len(raw):
            end = raw.index(b"\n", i)
            head = raw[i:end].split()
            if len(head) != 3:               # "<id> missing"
                missing, i = missing + 1, end + 1
                continue
            size = int(head[2])
            out.append((head[0], head[1].decode(), raw[end + 1:end + 1 + size]))
            i = end + 2 + size
        return out, missing

    def scan_history(self):
        """-> (findings, commits scanned, why it is incomplete or None)"""
        if self.git("rev-parse", "--is-shallow-repository").strip() != b"false":
            return [], 0, "this is a shallow clone, so older commits are missing. Run: git fetch --unshallow"
        try:
            ids = {line.split(b" ", 1)[0].lstrip(b"?"): None for line in
                   self.git("rev-list", "--objects", "--missing=print", "HEAD").splitlines()}
        except subprocess.CalledProcessError:
            return [], 0, "there are no commits, or some cannot be read"
        bodies, missing = self.objects(ids)
        if missing:
            return [], 0, f"{missing} objects are missing, as in a partial clone. Make a full clone"
        found = [f"{kind} {sha.decode()[:10]}, line {line}: {what}" for sha, kind, body in bodies if kind != "tree"
                 for line, what in scan_bytes(body)]
        names = self.git("log", "-m", "--root", "--format=", "--name-only", "-z", "HEAD").decode("utf-8", "replace")
        found += [f"history: {p} was committed" for p in sorted({p.strip("\n") for p in names.split("\0")}) if FORBIDDEN.search(p)]
        return found, sum(kind == "commit" for _, kind, _ in bodies), None


REPO = Repository(s.ROOT)


@unittest.skipUnless(REPO.is_checkout(), "NOT SCANNED: this copy is not a Git checkout")
class ThisRepository(unittest.TestCase):
    def test_files(self):
        found, n = REPO.scan_files()
        self.assertGreater(n, 0)
        self.assertEqual(found, [])

    def test_history(self):
        found, commits, incomplete = REPO.scan_history()
        self.assertIsNone(incomplete, "the history was NOT fully scanned")
        self.assertGreater(commits, 0)
        self.assertEqual(found, [])

    def ignored(self, path):
        code = subprocess.run(["git", "-C", s.ROOT, "check-ignore", "-q", "--no-index", path]).returncode
        self.assertIn(code, (0, 1))
        return code == 0

    def test_private_files_are_ignored(self):
        for path in (".env", ".env.local", "tests/.env", "server.pem", "certs/a.p12", "a.pfx", "my.key",
                     "data/cache/football-data/a.json", "data/clubs/2526_E0.csv", "premier_league_2025_26_matches.csv",
                     "run.log", "__pycache__/a.pyc", ".ipynb_checkpoints/a.ipynb", ".pytest_cache/a", ".coverage"):
            self.assertTrue(self.ignored(path), path)

    def test_project_files_are_not(self):
        for path in (".env.example", "config.json", "data/teams.json", "docs/meta.json", "tests/fixtures/expected_predictions.json",
                     "notebook.ipynb", "LICENSE", ".github/workflows/ci.yml", *REPO.paths("--cached")):
            self.assertFalse(self.ignored(path), path)


class Detector(unittest.TestCase):
    """Every secret here is made up, and put together at run time so that this file stays clean."""
    HEX = b"0f1e2d3c" * 4
    PLANTED = {
        "football-data.org key": b'API_KEY = "' + HEX + b'"', "in a header": b"{'X-Auth-Token': '" + HEX + b"'}",
        "in .env form": b"FOOTBALL_DATA_KEY=" + HEX, "single quotes": b"k = '" + HEX + b"'", "alone in text": b"use " + HEX + b" please",
        "other format": b'APISPORTS_KEY = "' + b"Zk4w" * 5 + b'"', "password": b"password: " + b"hunter2-" * 3,
        "GitHub": b"gh" + b"p_" + b"A1b2" * 10, "AWS": b"AK" + b"IA" + b"A1B2" * 4, "Google": b"AI" + b"za" + b"A1b2C" * 7,
        "Slack": b"xo" + b"xb-" + b"12345-" * 3, "sk": b"s" + b"k-" + b"a1Z2" * 8, "JWT": b"ey" + b"J" + b"a1B2c3" * 3 + (b"." + b"a1B2c3" * 3) * 2,
        "address": b"https://user:" + b"pa55word" + b"@host.test/", "private key": b"-----BEGIN RSA " + b"PRIVATE KEY-----",
        "API answer": b'{"matches": [{"utc' + b'Date": "", "home' + b'Team": {}}]}',
    }

    def hidden(self, planted, report):
        for secret in re.findall(rb"[\w\-]{8,}", planted):
            if re.search(rb"\d", secret):
                self.assertFalse(secret.decode() in str(report), "the report shows a (made-up) secret")

    def test_finds_each_kind_without_showing_it(self):
        for what, text in self.PLANTED.items():
            with self.subTest(what):
                found = scan_bytes(b"" if what == "API answer" else b"first line\n")
                self.assertEqual(found, [])
                found = scan_bytes(text if what == "API answer" else b"first line\n" + text)
                self.assertEqual([line for line, _ in found], [1 if what == "API answer" else 2])
                self.hidden(text, found)

    def test_ignores_placeholders_checksums_and_code(self):
        for text in (b"FOOTBALL_DATA_KEY=your_football_data_org_key_here", b"export FOOTBALL_DATA_KEY=your_key_here", b"APISPORTS_KEY=",
                     b"API_KEY  = _load_api_key()", b'"X-Auth-Token": API_KEY', b"sha256 " + b"0f1e2d3c" * 8, b"commit " + b"0f1e2d3c" * 5,
                     b"https://www.football-data.org/client/register", b"key = lambda name: name_with_no_digits"):
            self.assertEqual(len(scan_bytes(text)), 0, text)

    def test_forbidden_names(self):
        for path in (".env", "a/.env", ".env.local", "data/clubs/a.csv", "data/cache/x/a.json", "liga_portugal_2025_26_matches.csv", "a.PEM", "a/b.key"):
            self.assertTrue(FORBIDDEN.search(path), path)
        for path in (".env.example", "data/teams.json", "docs/environment.md", "tests/fixtures/a.json", "keys.py"):
            self.assertFalse(FORBIDDEN.search(path), path)


@unittest.skipUnless(REPO.is_checkout(), "Git is not available")
class TemporaryRepositories(unittest.TestCase):
    KEY = b'API_KEY = "' + Detector.HEX + b'"\n'

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = os.path.join(folder.name, "repo")
        os.mkdir(self.dir)
        self.repo = Repository(self.dir)
        self.git("init", "-q")
        self.git("checkout", "-q", "-b", "main")
        self.commit("a.py", b"print(1)\n")

    def git(self, *args, cwd=None):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
                        "-c", "core.autocrlf=false", "-c", "core.hooksPath=", "-c", "protocol.file.allow=always", *args], cwd=cwd or self.dir, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def write(self, path, body):
        full = os.path.join(self.dir, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(body)

    def commit(self, path, body, message="x"):
        self.write(path, body)
        self.git("add", "-f", path)
        self.git("commit", "-q", "-m", message)

    def assertFound(self, found, count, where=""):
        self.assertEqual(len(found), count)
        for x in found:
            self.assertIn(where, x)
        self.assertFalse(Detector.HEX.decode() in str(found), "the report shows a (made-up) secret")

    def test_clean(self):
        self.assertEqual(self.repo.scan_files(), ([], 1))
        self.assertEqual(self.repo.scan_history(), ([], 1, None))

    def test_new_and_tracked_files(self):
        self.write("new.py", self.KEY)
        self.write("a.py", self.KEY)
        self.assertFound(self.repo.scan_files()[0], 2, "line 1")
        self.assertFound(self.repo.scan_history()[0], 0)

    def test_staged_then_cleaned_file(self):
        self.write("a.py", self.KEY)
        self.git("add", "a.py")
        self.write("a.py", b"print(1)\n")
        self.assertFound(self.repo.scan_files()[0], 1, "a.py (staged)")

    def test_removed_from_the_files_but_still_in_history(self):
        self.commit("a.py", self.KEY)
        self.commit("a.py", b"API_KEY = load()\n")
        self.assertFound(self.repo.scan_files()[0], 0)
        self.assertFound(self.repo.scan_history()[0], 1, "blob")

    def test_commit_message_and_deleted_env_file(self):
        self.commit("b.py", b"\n", "use " + Detector.HEX.decode())
        self.assertFound(self.repo.scan_history()[0], 1, "commit")
        self.commit(".env", b"A=1\n")
        self.git("rm", "-q", ".env")
        self.git("commit", "-q", "-m", "x")
        self.assertIn("history: .env was committed", self.repo.scan_history()[0])

    def test_merged_history_is_included_and_other_branches_are_not(self):
        self.git("checkout", "-q", "-b", "side")
        self.commit("s.py", self.KEY)
        self.git("checkout", "-q", "main")
        self.commit("m.py", b"\n")
        self.assertFound(self.repo.scan_history()[0], 0)
        self.git("merge", "-q", "--no-ff", "-m", "x", "side")
        self.assertFound(self.repo.scan_history()[0], 1, "blob")

    def test_shallow_and_partial_clones_are_reported_as_incomplete(self):
        self.commit("a.py", self.KEY)
        self.commit("a.py", b"print(2)\n")
        self.git("config", "uploadpack.allowFilter", "true")
        for option in ("--depth=1", "--filter=blob:none"):
            with self.subTest(option):
                clone = self.dir + option.strip("-").replace("=", "").replace(":", "")
                self.git("clone", "-q", option, "file://" + ("" if self.dir[0] == "/" else "/") + self.dir.replace(os.sep, "/"), clone)
                found, commits, incomplete = Repository(clone).scan_history()
                self.assertEqual((found, commits), ([], 0))
                self.assertTrue(incomplete)


class Dependencies(unittest.TestCase):
    @unittest.skipUnless(hasattr(sys, "stdlib_module_names"), "needs Python 3.10 or later")
    def test_scripts_use_only_the_standard_library(self):
        for name in (*s.SCRIPTS, "club_backtest"):
            used = {(a.name if isinstance(n, ast.Import) else n.module).split(".")[0] for n in ast.walk(ast.parse(s.source(name)))
                    if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
            self.assertEqual(used - set(sys.stdlib_module_names), set(), name)


if __name__ == "__main__":
    unittest.main()
