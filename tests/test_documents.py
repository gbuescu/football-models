"""What the documents say about the four Champions League values, the CSV option and the limits on requests.

These tests look for facts, not for whole sentences: the wording can change as long as it stays true."""
import io
import os
import re
import tokenize
import unittest

from tests import _support as s

DOCS = ("README.md", "SETUP.md", "HANDOFF.md", "docs/MODEL_CHANGES.md", "docs/PARAMETER_PROVENANCE.md")
VALUES = {"CL_NEWCOMER_ATT": 0.63, "CL_NEWCOMER_DEF": 1.24, "CL_PRIOR_HOME": 1.90, "CL_PRIOR_AWAY": 1.44}
ABOUT_THEM = re.compile(r"CL_NEWCOMER|CL_PRIOR|(?=.*(?:\bCL\b|Champions League))(?=.*\b(?:prior|newcomer|fallback))", re.I | re.S)
CLAIM = re.compile(r"(?<!\bnot )(?<!\bnever )\b(?:re-?)?(?:measured|reproduced|reproducible|recalculated|recalculable)\b", re.I)
UNRESOLVED = re.compile(r"\bunresolved\b|\bunverified\b|\bnot (?:been |yet )*(?:independently )?verified\b", re.I)


def read(path):
    with open(os.path.join(s.ROOT, path), encoding="utf-8") as f:
        return f.read()


def blocks(text):
    """Paragraphs, with each list entry and table row on its own."""
    return [" ".join(b.split()) for b in re.split(r"\n\s*\n|\n(?=\s*(?:[-*|]|\d+\.)\s)", text) if b.strip()]


def comments(source):
    """The sentences in the docstrings and comments of a script. A comment there often covers several values."""
    out, last = [], None
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            text = token.string.lstrip("# ")
            if last is not None and token.start[0] == last + 1:
                out[-1] += " " + text
            else:
                out.append(text)
            last = token.start[0]
        elif token.type == tokenize.STRING and token.string.startswith('"""'):
            out += blocks(token.string.strip('"'))
    return [sentence for b in out for sentence in re.split(r"(?<=[.:;])\s+", " ".join(b.split()))]


class ChampionsLeagueValues(unittest.TestCase):
    """0.63, 1.24, 1.90 and 1.44 were in the script already, and nobody has verified where they come from."""

    def test_they_are_unchanged(self):
        mod = s.load("cl_corners_model")
        self.assertEqual({name: getattr(mod, name) for name in VALUES}, VALUES)

    def test_nothing_calls_them_measured_or_reproduced(self):
        texts = {path: blocks(read(path)) for path in DOCS}
        texts.update((name, comments(s.source(name))) for name in (*s.SCRIPTS, "club_backtest", "tools/recalculate_priors"))
        about = [(path, part) for path, parts in texts.items() for part in parts if ABOUT_THEM.search(part)]
        self.assertGreater(len({path for path, _ in about}), 4)          # it did find the places that mention them
        self.assertEqual([x for x in about if CLAIM.search(x[1]) and not UNRESOLVED.search(x[1])], [])

    def test_the_provenance_document_names_all_four_as_unresolved(self):
        sections = re.split(r"\n(?=## )", read("docs/PARAMETER_PROVENANCE.md"))
        about = [part for part in sections if all(f"`{name}`" in part for name in VALUES)]
        self.assertEqual(len(about), 1)
        for value in VALUES.values():
            self.assertIn(f"{value:.2f}", about[0])
        self.assertRegex(" ".join(about[0].split()), UNRESOLVED)
        for path in DOCS:                                    # and no other document gives them, as if they were established
            for part in blocks(read(path)):
                if ABOUT_THEM.search(part) and not path.endswith("PROVENANCE.md"):
                    self.assertEqual([v for v in VALUES.values() if re.search(rf"(?<![\d.]){v:.2f}(?!\d)", part)], [], f"{path}: {part}")

    def test_the_script_says_so_where_it_sets_them(self):
        lines = s.source("cl_corners_model").splitlines()
        for name in ("CL_NEWCOMER_ATT", "CL_PRIOR_HOME"):
            at = next(i for i, line in enumerate(lines) if line.startswith(name))
            above = [line.lstrip("# ") for line in lines[max(0, at - 25):at] if line.startswith("#")]
            self.assertRegex(" ".join(above), UNRESOLVED, name)


class Options(unittest.TestCase):
    def test_the_csv_option_is_offered_for_the_scripts_that_have_it(self):
        having = {name for name in s.SCRIPTS if '"--export-csv"' in s.source(name)}
        self.assertEqual(having, {"pl_model", "liga_portugal_model"})
        without = [name + ".py" for name in s.SCRIPTS if name not in having]
        for path in DOCS:
            text = read(path)
            for line in re.findall(r"(?m)^.*python \S+\.py.*--export-csv.*$", text):
                self.assertFalse(any(name in line for name in without), f"{path}: {line}")
            for sentence in re.split(r"(?<=[.:;])\s+", " ".join(text.split())):
                if any(name in sentence for name in without) and re.search(r"--export-csv|CSV", sentence):
                    self.assertRegex(sentence, r"(?i)\b(?:no|not|none|neither|without|only|never)\b", path)
        for name in s.SCRIPTS:
            if name not in having:
                self.assertNotIn("_matches.csv", s.source(name), name)

    def test_the_documented_window_is_the_one_that_is_accepted(self):
        for path in DOCS:
            for days in re.findall(r"--days (\d+)", read(path)):
                for name in s.SCRIPTS:
                    self.assertEqual(s.load(name)._days(days), int(days), path)


if __name__ == "__main__":
    unittest.main()
