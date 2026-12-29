"""Predictions from made-up matches must equal the saved ones in fixtures/expected_predictions.json.

If a model is changed on purpose, check the differences, then save the new numbers with
    python -m tests.test_models --update"""
import inspect
import json
import os
import sys
import unittest

from tests import _support as s

EXPECTED = os.path.join(s.ROOT, "tests", "fixtures", "expected_predictions.json")
TOWNS = ("Aldmere Brackwell Corvane Dunholt Eastrey Farnwick Galdon Harwell Ivelston Jarrowby Kestrel Lynmoor Marden "
         "Norwold Oakhurst Penrose Quarley Ravensby Selwick Thornby Ulverton Varley Westmarch Yarrow").split()
GOALS = (0, 1, 2, 1, 0, 3, 1, 2, 0, 1, 4, 2, 1)
START = {"PL": 0, "PPL": 1, "CL": 2, "ELC": 4}         # so each competition has its own sides
FIXTURE_DAY = "2026-12-30T12:00:00Z"


def side(name):
    return {"name": name + " FC", "shortName": name, "area": {"name": ("England", "Norway", "Spain")[len(name) % 3]}}


def teams(competition, season):
    """18 of the 24 towns. Two change every season, so there are promoted and relegated sides."""
    first = START[competition] + 2 * (season % 7)
    return [TOWNS[(first + i) % len(TOWNS)] for i in range(18)]


def season_matches(competition, season):
    out, names = [], teams(competition, season)
    for i, home in enumerate(names):
        for j, away in enumerate(names):
            if i == j:
                continue
            week = (i * 5 + j * 11) % 38
            day = s.FixedDate(season, 8, 15) + s.datetime.timedelta(days=7 * week)
            if day >= s.FixedDate(*s.TODAY):
                continue
            hg = GOALS[(i * 3 + j * 7 + season) % 13] + (j > i + 9)
            ag = GOALS[(i * 5 + j * 2 + season * 3 + START[competition]) % 13] * (i % 4 != 0)
            out.append({"homeTeam": side(home), "awayTeam": side(away), "utcDate": f"{day}T15:00:00Z", "matchday": week + 1,
                        "status": "FINISHED", "score": {"fullTime": {"home": hg, "away": ag}, "halfTime": {"home": hg // 2, "away": ag // 2}}})
    return out


def fake_api(endpoint, params=None):
    params = params or {}
    if endpoint.endswith("/teams"):
        return {"teams": [side(t) for t in teams("CL", params["season"])]}
    if "dateFrom" in params:
        if not params["dateFrom"] <= FIXTURE_DAY[:10] <= params["dateTo"]:
            return {"matches": []}
        codes = params["competitions"].split(",") if "competitions" in params else [endpoint.split("/")[2]]
        return {"matches": [{"homeTeam": side(t[k]), "awayTeam": side(t[k + 9]), "utcDate": FIXTURE_DAY, "status": "TIMED",
                             "stage": "REGULAR_SEASON", "matchday": 20, "competition": {"code": c}}
                            for c in codes for t in [teams(c, 2026)] for k in range(9)]}
    return {"matches": season_matches(endpoint.split("/")[2], params["season"])}


def with_matches_to_leave_out(endpoint, params=None):
    """The same answers with other matches among them, which have no result yet or are no fixture."""
    answer = fake_api(endpoint, params)
    if "matches" not in answer:
        return answer
    if "dateFrom" in (params or {}):
        others = [{**m, "status": status} for m, status in zip(answer["matches"], ("POSTPONED", "IN_PLAY", "FINISHED", "a new one") * 9)]
        others += [{**m, **{side: {"id": None, "name": None, "shortName": None}}} for m in answer["matches"][:2] for side in ("homeTeam", "awayTeam")]
    else:
        others = [{**m, "status": status, "score": {"fullTime": {"home": 9, "away": 0}, "halfTime": {"home": 9, "away": None}}} for m, status in
                  zip(answer["matches"], ("SCHEDULED", "TIMED", "IN_PLAY", "PAUSED", "EXTRA_TIME", "PENALTY_SHOOTOUT", "SUSPENDED", "POSTPONED", "CANCELLED"))]
        others += [{**m, "status": "AWARDED", "score": {"fullTime": {"home": None, "away": None}}} for m in answer["matches"][-2:]]
    mixed = list(answer["matches"])
    for i, other in enumerate(others):
        mixed.insert(5 * i, other)
    return {"matches": mixed}


def numbers(value):
    """Every number in a result, in a fixed order."""
    if isinstance(value, dict):
        return [x for k in sorted(value, key=str) for x in numbers(value[k])]
    if isinstance(value, (list, tuple)):
        return [x for v in value for x in numbers(v)]
    return [round(float(value), 10)] if isinstance(value, (int, float)) else []


def predict(name, api=fake_api):
    """-> (one row per printed prediction, printed text)."""
    mod, rows = s.load(name), []
    mod.api_get, mod.time = api, type("Clock", (), {"sleep": staticmethod(lambda seconds: None)})

    def record(kind):
        show = getattr(mod, kind)

        def wrapper(*args, **kwargs):
            call = inspect.signature(show).bind(*args, **kwargs)
            call.apply_defaults()
            a = call.arguments
            row = {"kind": kind, "home": a["home"], "away": a["away"],
                   "inputs": numbers([a[k] for k in ("lh", "la", "ht", "rho", "phi") if a.get(k) is not None])}
            if kind == "print_prediction":
                row["markets"] = numbers(mod.summarize_matrix(mod.build_score_matrix(a["lh"], a["la"], a["rho"])))
            rows.append(row)
            return show(*args, **kwargs)
        return wrapper

    for kind in ("print_prediction", "print_corner_prediction"):
        setattr(mod, kind, record(kind))
    with s.empty_folder(), s.arguments(name + ".py"), s.captured() as out:
        mod.main()
    return rows, out.getvalue()


class Predictions(unittest.TestCase):
    def test_same_as_saved(self):
        self.compare(fake_api)

    def test_same_as_saved_with_unfinished_matches_among_the_answers(self):
        self.compare(with_matches_to_leave_out)

    def compare(self, api):
        with open(EXPECTED, encoding="utf-8") as f:
            expected = json.load(f)
        self.assertEqual(set(expected), set(s.SCRIPTS))
        for name in s.SCRIPTS:
            with self.subTest(script=name):
                rows, _ = predict(name, api)
                strip = lambda rs: [(r["kind"], r["home"], r["away"], len(r["inputs"]), len(r.get("markets", []))) for r in rs]
                self.assertEqual(strip(rows), strip(expected[name]))
                self.assertGreaterEqual(len(rows), 18)
                for got, want in zip(rows, expected[name]):
                    for part in ("inputs", "markets"):
                        for a, b in zip(got.get(part, []), want.get(part, [])):
                            self.assertAlmostEqual(a, b, places=7, msg=f"{got['kind']} {got['home']} v {got['away']}")

    def test_score_grid_is_a_probability_distribution(self):
        for name in s.SCRIPTS:
            mod = s.load(name)
            for lh, la in ((0.4, 2.6), (1.5, 1.2), (3.2, 0.5)):
                grid = mod.build_score_matrix(lh, la, 0.0)
                self.assertAlmostEqual(sum(map(sum, grid)), 1.0, places=9)
                self.assertGreaterEqual(min(map(min, grid)), 0.0)


if __name__ == "__main__":
    if "--update" in sys.argv:
        with open(EXPECTED, "w", encoding="utf-8", newline="\n") as f:
            json.dump({n: predict(n)[0] for n in s.SCRIPTS}, f, separators=(",", ":"))
            f.write("\n")
    else:
        unittest.main()
