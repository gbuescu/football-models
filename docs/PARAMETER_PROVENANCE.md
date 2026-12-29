# Where the promoted and relegated priors come from

The models give clubs that are new to a division a starting rating, or prior. This file records
where eight of those values come from, how to recalculate them, and what is not known about the data.
It also names [four Champions League values](#champions-league-values-of-unverified-origin) whose
origin has not been verified.

```bash
python tools/recalculate_priors.py
```

The script downloads 24 small text files, checks them, measures the values and prints them beside the
ones in the model scripts. It needs no API key, keeps nothing on disk and changes no file. The match
data is not included in this repository.

## Results

| New clubs | Clubs | Attack: measured | In use | Defence: measured | In use | Script |
|---|---|---|---|---|---|---|
| Promoted to the Premier League | 21 | 0.6943 | 0.69 | 1.2532 | 1.25 | `pl_model.py` |
| Promoted to Liga Portugal | 19 | 0.7819 | 0.78 | 1.0824 | 1.08 | `liga_portugal_model.py` |
| Relegated to the Championship | 21 | 1.1838 | 1.18 | 0.7872 | 0.79 | `cl_corners_model.py` |
| Promoted to the Championship | 21 | 0.8836 | 0.88 | 1.1035 | 1.10 | `cl_corners_model.py` |

Attack above 1 means the club scores more than average. Defence above 1 means it concedes more.

## Method

1. A club is new if it plays in the division this season and did not last season. In the
   Championship, a new club that was in the Premier League last season counts as relegated. Any other
   counts as promoted.
2. For each new club, over the whole season: goals scored per game divided by the division's average
   goals per team per game gives the attack rate. Goals conceded per game divided by the same average
   gives the defence rate.
3. The prior is the geometric mean of those rates over all new clubs of that kind, rounded to two
   decimals.

The sample is every new club in the seven seasons 2019-20 to 2025-26. The 2018-19 season only shows
who was already in each division. A club that goes up, down and up again counts each time.

Championship play-off matches are left out, because they are not part of the league season: 25 matches
in the files for 2021-22 to 2025-26. One Championship match in 2018-19, Bolton Wanderers v Brentford,
is marked as awarded in the source and is included with its recorded score. The script stops if any
line, round, score, fixture or club does not fit, so nothing else is dropped.

## Source

[openfootball](https://github.com/openfootball), at these exact commits:

| Repository | Commit | Files, for each season 2018-19 to 2025-26 |
|---|---|---|
| [openfootball/england](https://github.com/openfootball/england) | `cfb3b0c1c229263591b0cf8d6f95b5d8657d0c8d` | `<season>/1-premierleague.txt`, `<season>/2-championship.txt` |
| [openfootball/europe](https://github.com/openfootball/europe) | `ad0889ecbffdeee33bb2681cb9c7c4e72f1b76ab` | `portugal/<season>_pt1.txt` |

That is 9,904 league matches. `tools/recalculate_priors.py` lists the SHA-256 checksum of each file and
refuses any other version.

**Licence:** both repositories carry the CC0 1.0 Universal text in `LICENSE.md`, and both READMEs
dedicate the data to the public domain.

**What that does not settle:** openfootball's CC0 declaration covers the rights its contributors hold.
It does not independently establish where every underlying record came from, or the rights status of
each one. The files do not name the source of individual results.

## The standard model's newcomer prior

`NEWCOMER_ATT` and `NEWCOMER_DEF` in `regular_prediction_model.py` are 0.73 and 1.16. The geometric
mean of the two rounded promoted priors gives those values:

- attack: √(0.69 × 0.78) = 0.7336, rounded to 0.73
- defence: √(1.25 × 1.08) = 1.1619, rounded to 1.16

This is an adopted convention that makes the values reproducible. It is not a proven reconstruction of
how they were first chosen, which was not recorded.

## Limits

- **Small samples.** Each value rests on about 20 clubs, and clubs vary a lot. The second decimal is
  not precise.
- **A prior, not a forecast.** The values describe an average past newcomer, not a particular club.
- **Whole seasons.** They average over a full first season, while the models use them mostly in its
  first weeks.
- **Not recalculated:** the four Champions League values below, and `PRIOR_GAMES` = 5, whose exact
  value is a choice rather than a measurement.

## Champions League values of unverified origin

Four values in `cl_corners_model.py` are unresolved legacy values that were already in the public script:

| Values | In use | Used for |
|---|---|---|
| `CL_NEWCOMER_ATT`, `CL_NEWCOMER_DEF` | 0.63, 1.24 | Attack and defence prior of a Champions League newcomer from outside the big five leagues |
| `CL_PRIOR_HOME`, `CL_PRIOR_AWAY` | 1.90, 1.44 | Average home and away goals, only when there are fewer than 10 Champions League matches to fit |

Their origin is unresolved: it has not been independently verified. That they are in the script says
nothing about where they come from. `tools/recalculate_priors.py` does not cover them.
