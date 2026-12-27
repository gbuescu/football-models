"""Look for credentials and private files in this repository and its history.

    python -B tools/scan_secrets.py            this repository
    python -B tools/scan_secrets.py FOLDER     another checkout

Result       Exit code  Meaning
FULL PASS    0          every required check finished, and nothing was found
FAIL         1          a credential or a prohibited file was found
INCOMPLETE   2          something could not be inspected, so this is not a pass

What is looked at: the files Git tracks or would add, what is staged, and everything reachable
from the checked-out commit: commit messages, file contents and file names, plus the messages of
tags on those commits. Not looked at: other branches, files Git ignores (such as your own .env),
and the inside of archives or other compressed files.

A finding says where and what kind, never the value. The name of a file that is itself a finding
is not shown either. It knows common key formats and values assigned to key-like names. It cannot
recognise every possible secret, so even a FULL PASS is not proof that there is none.

It only reads: it writes no files, changes nothing in Git, and downloads nothing."""
import hashlib
import os
import re
import subprocess
import sys

FULL_PASS, FAIL, INCOMPLETE = "FULL PASS", "FAIL", "INCOMPLETE"
EXIT_CODES = {FULL_PASS: 0, FAIL: 1, INCOMPLETE: 2}
CHECKS = ("repository", "current files", "staged files", "history", "tags", "same commit at the end")

PLACEHOLDER = re.compile(rb"(?i)your[_-]|example|placeholder|dummy|synthetic|changeme|x{6,}|<")
NOT_A_VALUE = ("private key", "certificate")            # recognised by their heading alone
PATTERNS = {
    # football-data.org and API-Football keys. Checksums are 64 characters and commit ids 40.
    "32-character hexadecimal key": rb"(?<![0-9A-Za-z])([0-9a-fA-F]{32})(?![0-9A-Za-z])",
    "value given to a key, token or password": rb"(?i)(?:key|token|secret|passw(?:or)?d)[\"']?\s*[:=,]\s*[\"']?([A-Za-z0-9_\-]{16,})",
    # ghs_ tokens come in two forms: the older letters and digits, and ghs_<app id>_<JSON web token>.
    "GitHub token": rb"(?<![0-9A-Za-z])(gh[opur]_[A-Za-z0-9]{36,}|ghs_[A-Za-z0-9_.\-]{36,}|github_pat_[A-Za-z0-9_]{50,})",
    "GitLab token": rb"(?<![0-9A-Za-z])(glpat-[A-Za-z0-9_\-]{20,})",
    "AWS access key": rb"(?<![0-9A-Za-z])((?:AKIA|ASIA)[0-9A-Z]{16})(?![0-9A-Za-z])",
    "Google API key": rb"(?<![0-9A-Za-z])(AIza[0-9A-Za-z_\-]{35})",
    "Slack token": rb"(?<![0-9A-Za-z])(xox[abeprs]-[0-9A-Za-z\-]{10,})",
    "secret API key": rb"(?<![0-9A-Za-z])(sk-[A-Za-z0-9_\-]{20,}|[sr]k_live_[A-Za-z0-9]{16,})",
    "package registry token": rb"(?<![0-9A-Za-z])(npm_[A-Za-z0-9]{36}|pypi-[A-Za-z0-9_\-]{50,})",
    "JSON web token": rb"(?<![0-9A-Za-z])(eyJ[\w\-]{10,}\.[\w\-]{10,}\.[\w\-]{10,})",
    "password in an address": rb"\w://[^/\s:@\"'{]+:([^/\s@\"'{]{6,})@",
    "private key": rb"(-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----|PuTTY-User-Key-File-\d)",
    "certificate": rb"(-----BEGIN (?:[A-Z0-9]+ )*CERTIFICATE-----)",
}
PATTERNS = {kind: re.compile(p) for kind, p in PATTERNS.items()}
FORBIDDEN = {
    "environment file": r"(^|/)(\.env(?!\.example$)([.~_\-][^/]*)?|[^/]+\.env|\.envrc)$",
    "private key or certificate file": r"\.(pem|p12|pfx|p8|key|ppk|jks|keystore|crt|cer|der)$|(^|/)id_(rsa|dsa|ecdsa|ed25519)$",
    "credentials file": r"(^|/)([._]netrc|\.pypirc|\.npmrc|\.git-credentials|\.htpasswd|\.aws/credentials)$",
    "downloaded or exported match data": r"^data/(cache|clubs)/|_matches\.csv$",
}
FORBIDDEN = {kind: re.compile(p, re.I) for kind, p in FORBIDDEN.items()}


def scan_bytes(data):
    """-> [(line, kind and length)]"""
    if b"\0" in data:                        # UTF-16 or UTF-32: without the zero bytes, keys are plain text again
        return sorted({*scan_text(data), *scan_text(data.replace(b"\0", b""))})
    return scan_text(data)


def scan_text(data):
    found = {}
    for kind, pattern in PATTERNS.items():
        for m in pattern.finditer(data):
            value = m.group(1)
            if kind not in NOT_A_VALUE and (PLACEHOLDER.search(value) or not re.search(rb"\d", value)):
                continue                     # a placeholder, or a name such as load_api_key_from_file
            found.setdefault(m.start(1), (m.end(1), kind if kind in NOT_A_VALUE else f"{kind} ({len(value)} characters)"))
    if b'"utcDate"' in data and b'"homeTeam"' in data and re.match(rb"(?:\xef\xbb\xbf|\xff\xfe|\xfe\xff)?\s*[{\[]", data):
        found.setdefault(0, (0, "saved API answer"))
    result, covered = [], 0
    for start, (end, what) in sorted(found.items()):
        if start >= covered:                 # not a part of the value before it, which is reported already
            result.append((data.count(b"\n", 0, start) + 1, what))
        covered = max(covered, end)
    return result


def scan_name(path):
    """-> what is wrong with this file name, as a list"""
    return [kind for kind, pattern in FORBIDDEN.items() if pattern.search(path)] + \
           [f"{what} in the file name" for _, what in scan_bytes(path.encode("utf-8", "surrogateescape"))]


def shown(path):
    """The path if it is safe to print, otherwise only how deep it is."""
    if scan_name(path):
        depth = path.count("/")
        return "a file in the main folder (name not shown)" if not depth else \
            f"a file {depth} folder{'s' * (depth > 1)} down (name not shown)"
    return path if path.isprintable() else ascii(path)


class Incomplete(Exception):
    """A required inspection could not be done. The text is shown, so it must hold no path or value."""


class Scan:
    """One scan of one checkout. Until every check is done, its result is INCOMPLETE."""

    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.findings, self.gaps, self.done = [], [], set()
        self.files = self.commits = self.objects = 0
        self.head = None

    @property
    def result(self):
        if self.findings:
            return FAIL
        return FULL_PASS if not self.gaps and self.done == set(CHECKS) else INCOMPLETE

    def run(self):
        for check, step in zip(CHECKS, (self.check_repository, self.check_files, self.check_staged,
                                        self.check_history, self.check_tags, self.check_head)):
            try:
                before = len(self.gaps)
                step()
                if len(self.gaps) == before:
                    self.done.add(check)
            except Incomplete as e:
                self.gaps.append(str(e))
            except Exception as e:           # its text could hold a path or a value, so only its type is shown
                self.gaps.append(f"unexpected {type(e).__name__} while checking: {check}")
            if check == "repository" and check not in self.done and not self.head:
                break                        # there is nothing that can be read safely
        self.gaps = list(dict.fromkeys(self.gaps))               # not the findings: two hidden names look the same
        return self

    # ------------------------------------------------------------------ Git
    def environment(self):
        """The caller's environment without any GIT_ setting, which could point at another repository."""
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        env.update(GIT_CEILING_DIRECTORIES=os.path.dirname(self.root),       # never a repository further up
                   GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0",
                   GIT_NO_REPLACE_OBJECTS="1", GIT_GRAFT_FILE=os.devnull,    # the history as it really is
                   GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="none")         # no downloads; Git 2.43 knows only the second
        return env

    def git(self, *args, stdin=b"", partial=False):
        """Standard output. Anything Git complains about means that something was not read."""
        try:
            done = subprocess.run(["git", "-C", self.root, "-c", "core.fsmonitor=false", "-c", "core.commitGraph=false",
                                   "-c", "advice.graftFileDeprecated=false", *args],
                                  input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=self.environment())
        except FileNotFoundError:
            raise Incomplete("Git was not found. Install it, or add it to the PATH") from None
        except OSError:
            raise Incomplete("Git could not be started") from None
        if done.returncode or done.stderr:
            why = f"Git reported a problem (git {args[0]}, exit code {done.returncode})"
            if not partial:
                raise Incomplete(why)
            self.gaps.append(why)
        return done.stdout

    def read(self, ids):
        """-> {id: (type, content)} for each object Git returned whole. The content must match its id."""
        ids = list(dict.fromkeys(ids))
        raw = self.git("cat-file", "--batch", stdin=b"".join(i + b"\n" for i in ids), partial=True) if ids else b""
        at, out = 0, {}
        while (end := raw.find(b"\n", at)) >= 0:
            head = raw[at:end].split()
            if len(head) != 3 or not head[2].isdigit():          # "<id> missing"
                at = end + 1
                continue
            body = raw[end + 1:end + 1 + int(head[2])]
            digest = (hashlib.sha1 if len(head[0]) == 40 else hashlib.sha256)(head[1] + b" " + head[2] + b"\0" + body)
            if digest.hexdigest().encode() == head[0]:
                out[head[0]] = head[1].decode(), body
            at = end + 2 + int(head[2])
        return {i: out[i] for i in ids if i in out}

    # --------------------------------------------------------------- checks
    def check_repository(self):
        """Git must be looking at this folder's own repository, with nothing hiding part of it."""
        if not os.path.lexists(os.path.join(self.root, ".git")):
            raise Incomplete("this folder is not a Git checkout, so there is no history to scan (a ZIP download, for example)")
        places = self.git("rev-parse", "--show-toplevel", "--absolute-git-dir", "--git-common-dir").decode("utf-8", "surrogateescape").splitlines()
        if len(places) != 3 or not os.path.samefile(places[0], self.root):
            raise Incomplete("Git is looking at a different folder from the one to scan")
        git_dir, common = (os.path.join(self.root, place) for place in places[1:])
        head = self.git("rev-parse", "--verify", "HEAD^{commit}").strip()
        if not re.fullmatch(rb"[0-9a-f]{40}|[0-9a-f]{64}", head):
            raise Incomplete("the checked-out commit could not be identified")
        self.head = head

        same = lambda a, b: os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))
        for name, own in (("GIT_DIR", git_dir), ("GIT_WORK_TREE", self.root), ("GIT_COMMON_DIR", common),
                          ("GIT_INDEX_FILE", os.path.join(git_dir, "index")), ("GIT_OBJECT_DIRECTORY", os.path.join(common, "objects")),
                          ("GIT_ALTERNATE_OBJECT_DIRECTORIES", None), ("GIT_GRAFT_FILE", None), ("GIT_SHALLOW_FILE", None)):
            value = os.environ.get(name)
            if value and not (own and same(value, own)):
                self.gaps.append(f"the environment variable {name} points Git somewhere else. It was ignored: unset it and scan again")
        if self.git("rev-parse", "--is-shallow-repository").strip() != b"false":
            self.gaps.append("this is a shallow clone, so older commits are missing. Run: git fetch --unshallow")
        grafts = os.path.join(common, "info", "grafts")
        if os.path.lexists(grafts) and (not os.path.isfile(grafts) or os.path.getsize(grafts)):
            self.gaps.append("a grafts file can hide history from Git. Remove .git/info/grafts")
        if self.git("for-each-ref", "--format=%(objectname)", "refs/replace"):
            self.gaps.append("replacement objects can hide history from Git. See: git replace --list")

    def check_files(self):
        """Tracked files, and new ones that are not ignored."""
        listed = lambda *args: {os.fsdecode(p) for p in self.git("ls-files", "-z", *args).split(b"\0") if p}
        tracked, new = listed("--cached"), listed("--others", "--exclude-standard")
        if not tracked:
            raise Incomplete("Git lists no files here")
        for path in sorted(tracked | new):
            self.findings += [f"{shown(path)}: {what}" for what in scan_name(path)]
            full = os.path.join(self.root, path)
            try:
                if os.path.islink(full):     # Git stores where a link points, not what is there
                    data = os.fsencode(os.readlink(full))
                elif os.path.isdir(full):
                    self.gaps.append("a folder inside this one is a Git repository of its own (a submodule, for example), and was not scanned")
                    continue
                else:
                    with open(full, "rb") as f:
                        data = f.read()
            except (FileNotFoundError, NotADirectoryError):
                if path not in tracked:
                    self.gaps.append("a new file disappeared during the scan")
                continue                     # deleted but still tracked: its staged copy is read next
            except OSError:
                self.gaps.append(f"{shown(path)}: could not be read")
                continue
            self.files += 1
            self.findings += [f"{shown(path)}, line {line}: {what}" for line, what in scan_bytes(data)]

    def check_staged(self):
        staged = {}
        for line in self.git("ls-files", "-z", "--stage").split(b"\0"):
            if line:
                info, path = line.split(b"\t", 1)
                mode, sha, _ = info.split()
                if mode == b"160000":
                    self.gaps.append("there is a submodule, and its files were not scanned")
                else:
                    staged.setdefault(sha, os.fsdecode(path))
        bodies = self.read(staged)
        for sha, (_, body) in bodies.items():
            self.findings += [f"{shown(staged[sha])} (staged), line {line}: {what}" for line, what in scan_bytes(body)]
        if len(bodies) < len(staged):
            self.gaps.append(f"{len(staged) - len(bodies)} staged files could not be read")

    def check_history(self):
        """Every object behind the checked-out commit, read and then checked against each other."""
        listed = [line.split(b" ", 1)[0] for line in self.git("rev-list", "--objects", "--missing=print", self.head.decode()).splitlines()]
        present = [i for i in listed if not i.startswith(b"?")]
        known = self.read(present)
        self.objects = len(known)
        lost = len(set(i.lstrip(b"?") for i in listed)) - len(known)
        if lost:
            self.gaps.append(f"{lost} objects in the history are missing or damaged, as in a partial clone. Make a full clone")

        names, seen, unlisted = {}, set(), set()             # names: path -> the oldest commit seen with it
        for sha in reversed([i for i in present if i in known and known[i][0] == "commit"]):
            self.commits += 1
            header = known[sha][1].split(b"\n\n", 1)[0].split(b"\n")
            links = [line.split(b" ")[1] for line in header if line.startswith((b"tree ", b"parent "))]
            unlisted.update(i for i in links if i not in known)
            stack = [(links[0], b"")]
            while stack:
                tree, folder = stack.pop()
                if (tree, folder) in seen or tree not in known:
                    continue
                seen.add((tree, folder))
                for mode, name, child in self.entries(known[tree][1], len(sha) // 2):
                    if mode == b"160000":
                        self.gaps.append("the history contains a submodule, and its files were not scanned")
                        continue
                    if child not in known:
                        unlisted.add(child)
                    if mode == b"40000":
                        stack.append((child, folder + name + b"/"))
                    else:
                        names.setdefault(folder + name, sha)
        if self.head not in known:
            unlisted.add(self.head)
        if unlisted and not lost:
            self.gaps.append(f"{len(unlisted)} objects belong to the history, but Git did not list them")

        for sha, (kind, body) in known.items():
            if kind != "tree":
                self.findings += [f"history: {kind} {sha.decode()[:10]}, line {line}: {what}" for line, what in scan_bytes(body)]
        for path, sha in sorted(names.items()):
            path = os.fsdecode(path)
            self.findings += [f"history: {shown(path)}, in commit {sha.decode()[:10]}: {what}" for what in scan_name(path)]

    @staticmethod
    def entries(body, size):
        """-> (mode, name, id) for each entry of a tree object"""
        at = 0
        while at < len(body):
            space, end = body.index(b" ", at), body.index(b"\0", at)
            yield body[at:space], body[space + 1:end], body[end + 1:end + 1 + size].hex().encode()
            at = end + 1 + size

    def check_tags(self):
        """Messages of tags on the scanned commits. Tags elsewhere are not read."""
        lines = self.git("for-each-ref", "--merged=" + self.head.decode(), "--format=%(objecttype) %(objectname)", "refs/tags").splitlines()
        wanted = {line.split()[1] for line in lines if line.startswith(b"tag ")}
        while wanted:                        # a tag can point at another tag
            bodies = self.read(wanted)
            if len(bodies) < len(wanted):
                self.gaps.append(f"{len(wanted) - len(bodies)} tags could not be read")
            wanted = set()
            for sha, (_, body) in bodies.items():
                self.findings += [f"history: tag {sha.decode()[:10]}, line {line}: {what}" for line, what in scan_bytes(body)]
                if b"\ntype tag\n" in body.split(b"\n\n", 1)[0] + b"\n":
                    wanted.add(body.split(b"\n", 1)[0].split()[1])

    def check_head(self):
        if self.git("rev-parse", "--verify", "HEAD^{commit}").strip() != self.head:
            self.gaps.append("another commit was checked out during the scan")

    # --------------------------------------------------------------- report
    def report(self):
        head = f"commit {self.head.decode()[:10]}" if self.head else "the checked-out commit"
        lines = [f"Scope: current and staged files, and all history reachable from {head}.",
                 "Not covered: other branches, ignored files, and the inside of compressed files.",
                 f"Read: {self.files} files, {self.commits} commits, {self.objects} objects in the history."]
        lines += [f"FOUND: {x}" for x in self.findings] + [f"NOT INSPECTED: {x}" for x in self.gaps]
        if self.findings and self.gaps:
            lines.append("The scan is also incomplete, so there may be more to find.")
        return "\n".join([*lines, f"Result: {self.result}"])


def main(args):
    if len(args) > 1 or args[:1] and args[0].startswith("-"):
        print(__doc__)
        return EXIT_CODES[INCOMPLETE]        # nothing was scanned
    root = args[0] if args else os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    scan = Scan(root).run()
    print(scan.report().encode("ascii", "backslashreplace").decode(), flush=True)
    return EXIT_CODES[scan.result]


if __name__ == "__main__":
    code = EXIT_CODES[INCOMPLETE]
    try:
        code = main(sys.argv[1:])
    except BaseException as error:           # Python's own exit code for a crash is 1, which here means FAIL
        code = EXIT_CODES[INCOMPLETE]
        sys.stdout = None                    # if it is what broke, writing to it again on exit would change the code
        print(f"Result: {INCOMPLETE} (stopped by {type(error).__name__})", file=sys.stderr)
    sys.exit(code)
