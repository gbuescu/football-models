# Football prediction models

## Overview

A set of Python scripts that price football matches from historical results.
They pull finished matches from the [football-data.org](https://www.football-data.org)
v4 API, work out how strong each team has been in attack and defence, and turn
that into probabilities for the usual betting markets.

`regular_prediction_model.py` is the standard model. It is the base version,
and the one to start with for any competition that does not have a script of
its own. The other three scripts take the same core approach and refine it for
a particular league, competition or market. They are not interchangeable: they
use different constants, different priors, and in places different modelling
layers, because the competitions behave differently.

These are useful for research and as a fair-price sanity check. They are not
guarantees, and they are not a betting system. Treat the output as an estimate.

> Historical predictive performance does not establish a reliable betting edge. No market-edge claim is made by this public validation.

`docs/MODEL_CHANGES.md` describes the October 2026 changes and the reasons for
them. `docs/PARAMETER_PROVENANCE.md` shows where the priors for promoted and
relegated clubs come from and how to recalculate them.

The project is free and open source under the [MIT License](LICENSE). You bring
your own free API key, and no paid data feed is needed.

## Data attribution

**Football data provided by the Football-Data.org API**

The four prediction scripts get their results and fixtures from
[football-data.org](https://www.football-data.org), and each prints this line
when it runs. The provider's wording refers to an app or website, and it has not
confirmed that a line in a command-line program is enough. See
[Third-party data](#third-party-data) for the other terms.

## What is in the repo

### `regular_prediction_model.py`

The standard general model. Dixon-Coles goals model with a corners predictor on
top. Outputs 1X2, over/under 1.5, 2.5 and 3.5, both teams to score, the three
most likely scorelines, double chance, and corner markets. It also contains code for
reading real corner counts from a second API, but a normal run does not use that
code yet. Set the competition code in `main()`. Like the league scripts, it fits last season
plus the current one so far, and gives sides new this season a fading
weak-side prior. That prior is generic rather than measured for your league,
and it suits a top division: in a second division the new sides include
relegated clubs, which it underrates.

### `pl_model.py`

A refined Premier League version. Adds a full analysis of a completed season,
then fits that season plus the current one so far, with time-decay weighting so
recent form counts for more. Also sample-size shrinkage, a half-time model, a
negative binomial on corner totals, measured priors for promoted clubs, and
careful handling of club names. Home advantage comes from the league's own home
and away scoring.

### `liga_portugal_model.py`

A refined Liga Portugal version, built on the same two-stage shape as the
Premier League script. Tuned separately: home advantage is measured from the
league's own home and away scoring, the promoted-club prior is its own, and name
matching has to cope with accented spellings rather than clubs sharing common
words.

### `cl_corners_model.py`

A variant for the Champions League and the Championship, aimed at goals and
corners in a simpler output format. Both competitions are fitted on previous
seasons plus the current one (three previous CL seasons, one previous
Championship season), with time-decay and shrinkage. Priors cover new sides:
measured ones for relegated and promoted clubs in the Championship, and one of
unverified origin for CL newcomers from outside the big five leagues. It has no
half-time layer, and prints a small correct score grid the league scripts do not.

### `club_backtest.py`

A walk-forward backtest against bookmaker odds, for the Premier League,
Championship and Liga Portugal. It uses each script's own fitting code, so it
tests what the scripts actually do. It works only on CSV files you supply: no
match or odds data comes with this repo, and the script downloads nothing.
`SETUP.md` lists the files and columns it expects. The prediction scripts do
not need it.

### `tools/recalculate_priors.py`

Recalculates the starting ratings for promoted and relegated clubs from
openfootball's public-domain results, and compares them with the values in the
scripts. It needs no API key and changes nothing.

### `tools/scan_secrets.py`

Looks for keys, tokens and private files in the repository and its history. See
[Tests and secret scan](#tests-and-secret-scan).

## How the models work

Each script looks at what teams have actually done: how much they scored, how
much they conceded, home and away. From that it estimates an attacking rating
and a defensive rating for every side, relative to the league average, plus a
home advantage figure for the competition. Put two teams together and those
ratings give an expected goals figure for each, which turns into a probability
for every plausible scoreline, and from there into prices for the markets.

Corners behave differently from goals, being more spread out, so the league
scripts widen the range on corner totals instead of treating them like goals.

The scripts also carry the Dixon-Coles low-score correction, which moves
probability between 0-0, 1-0, 0-1 and 1-1. In the league fits it is fixed at
zero, which means no correction. The Champions League fit still estimates it.
`docs/MODEL_CHANGES.md`, section 11, explains why.

All four scripts weight recent matches more heavily than older ones, and limit
how far a team's rating can drift when it has played few matches. The two league
scripts add layers the standard model does not have: a full analysis of last
season, a separate model fitted on half-time scores for half-time markets, and
the wider range on corner totals.

Clubs new this season start from a prior that fades as they build up their own
record. In the standard model it is one generic weak-side rating for any league.
In the league scripts it is measured on past sides promoted to that league.
`cl_corners_model.py` has priors of its own: the Championship ones are measured,
and the origin of the Champions League one has not been independently verified
(`docs/PARAMETER_PROVENANCE.md`).

Reliability improves once a season is under way and there is enough of a match
record to fit. Early-season predictions are weak, and matchday one is the worst
of the lot: it projects a May snapshot onto an August squad, across a summer of
transfers and managerial changes. Fitting last season alongside the current
one softens this, but promoted clubs stay shaky for longer, because their
rating leans on a prior until they have played enough games. The scripts label
those predictions rather than hiding them.

## Data limits

Worth being straight about what the data does and does not contain.

The scripts are written for the free football-data.org tier. The models use its
scores and half-time scores, plus the date and matchday, and nothing about shots,
possession, cards or individual players. The rate limit is 10 requests a minute.

Corners are not in the free feed, so corner output is normally a proxy worked out
from goal ratings, on the reasoning that a side that outscores its opponent usually
wins more corners too. The scripts label this in their output. It is directionally
useful and no more than that.

To use real corner counts, paste at least 10 matches into `CORNER_DATA` in the script
you run. That is the only way that works at present. No script is known to fetch real
corner counts by itself, whatever football-data.org plan you have. `SETUP.md` explains
why under "Corner data".

Player props are not supported. The scripts do not read any player-level data, so any
goalscorer or shots-on-target number from them would be invented. The provider's
[match documentation](https://docs.football-data.org/general/v4/match.html) does show
line-ups, benches, goal scorers, assists and bookings with the players named. Whether
you receive them depends on the competition and on what your account can access.

The models cannot see injuries, suspensions, team news, line-ups, rotation,
weather, motivation or tactical changes. A side resting players before a cup
tie looks exactly like a side at full strength. Anything of that sort you have
to weigh yourself, on top of what the model gives you.

## Setup

You need Python 3.12 or newer. There is nothing to install: the scripts use only
the standard library, so there is no `requirements.txt`.

Everyone uses their own API key. No key comes with the project. Register for
one at <https://www.football-data.org/client/register>, then copy the example
settings file. In Windows PowerShell:

```powershell
Copy-Item .env.example .env
```

On macOS or Linux:

```bash
cp .env.example .env
```

Open `.env` in a text editor, replace the placeholder after `FOOTBALL_DATA_KEY=`
with your key, and save. Keep that file on your own computer: it is gitignored,
and a key should never be committed, shared, shown in a screenshot or typed into
a command. Making a repository private does not make it a safe place for a key. A
`FOOTBALL_DATA_KEY` environment variable also works, and is used before the file.

That is the only key you need. `regular_prediction_model.py` also contains code for
API-Football, a separate provider, but that code is not connected to a normal run. You
do not need an API-Football account or key, and setting `APISPORTS_KEY` would not
change the predictions.

What a free account covers is up to the provider and can change. Check its
current [coverage](https://www.football-data.org/coverage) and
[plans](https://www.football-data.org/pricing) before relying on a particular
competition or season. `SETUP.md` has the full instructions, including what each
key error means.

Then run whichever script you want:

```bash
python regular_prediction_model.py
```

```bash
python pl_model.py
```

```bash
python liga_portugal_model.py
```

```bash
python cl_corners_model.py
```

Each script predicts every scheduled match in the next 7 days, fetched from
the API. Add `--days 14` for a longer window (30 days at most), for example to
reach the next Champions League matchday over an international break. To predict
specific games instead, list them in `FIXTURES` near the top of the file
(`CL_FIXTURES` and `ELC_FIXTURES` in `cl_corners_model.py`).

Seasons are keyed by their starting year, so 2025 means the 2025-26 season.
The scripts work them out from today's date: from June, the next season counts
as current. In the league scripts `SEASON` is the last completed season, and
the current one (`SEASON + 1`) is fitted alongside it. Set `SEASON` to a year
to analyse an older season. `regular_prediction_model.py` assumes an
August-to-May season, so pin its `SEASON` for a calendar-year league. The
season is always passed to the API explicitly. Leaving it out asks for the
current season, which in August has no finished matches, and every team would
quietly be rated as average.

The free tier allows 10 requests a minute. `cl_corners_model.py` makes 9 a run,
or 10 to 12 with `--days 10` or more, and the others 3 or 4. If a script hits the
limit, it normally waits for the reset and retries once, so back-to-back runs are
slower. `SETUP.md` says what happens if that fails.

`SETUP.md` covers the same ground with a smoke test, and is the one to follow
on a fresh clone.

## Sanity checks

The two league scripts rebuild the final league table from the match record
they fetched, and print it before anything else. That is not decoration, it is
the check that the data pull worked.

Look at it every time. If the champions are wrong, or the relegated clubs are
wrong, then the fetch is broken, most likely because the season parameter is
pointing somewhere unintended. The ratings will still compute and the
predictions will still print, and they will all be worthless. Fix the pull
before reading anything below the table.

For the 2025-26 season, the Premier League script should show Arsenal top on 85
points with West Ham, Burnley and Wolves relegated, and the Liga Portugal
script should show Porto top on 88 points.

The standard model and the Champions League script do not do a full season
analysis, so they do not print a table. Check the fetched match count looks
sensible instead.

## Tests and secret scan

Neither needs an API key, and neither contacts an API. From the main folder:

```bash
python -B -m tests
```

```bash
python -B tools/scan_secrets.py
```

The first runs every test, and fails if any is skipped. The second ends with one of
three results: `FULL PASS`, `FAIL` (it found something) or `INCOMPLETE` (something
could not be inspected, which is not a pass). It needs a full Git clone. In a ZIP
download or a shallow clone it reports `INCOMPLETE`, and so do the tests.

GitHub Actions is set up to run both on every push and pull request to `main`, with
Python 3.12 and 3.15 on Ubuntu 24.04 and Windows Server 2025. The versions in between
are not tested there. `SETUP.md` explains what the scan covers and what it cannot see.

## Third-party data

- **openfootball:** the priors for promoted and relegated clubs can be
  recalculated from match data that openfootball publishes under CC0 1.0. That
  does not settle where every record first came from.
  `docs/PARAMETER_PROVENANCE.md` explains this.
- **Football-Data.co.uk**, a different provider with a similar name: none of its
  files, and no results of the withdrawn league backtest, are in the current version.

No match data comes with this repository, and a normal run saves none. Only
`pl_model.py` and `liga_portugal_model.py` can save the completed season's matches,
as a CSV file on your computer, if you ask for it with `--export-csv`.

### Third-party APIs

This is a summary, not legal advice. Each provider's current terms are what count.
This project gives you no right to redistribute what either API returns, and its MIT
licence does not cover that data.

**football-data.org** ([terms](https://www.football-data.org/about)), needed by all
four scripts:

- Keep your key confidential. The terms do not allow keys to be stored in the code
  repositories of open source projects.
- Each key applies to a single application. The four scripts here run independently,
  and the provider has not said whether this local project counts as one application
  or several. Ask the provider if that matters for your use.
- The terms ask for the attribution shown under
  [Data attribution](#data-attribution) in your app or website.
- After you cancel a subscription, the terms do not permit you to reference data from
  the API on your own site or service. Cancelling also deletes your account with the
  provider and the data stored with it.

**API-Football** ([terms](https://www.api-football.com/terms)), optional, separate from
football-data.org and not used in a normal run:

- API-Football accounts are individual and must not be shared with other developers.
  Creating multiple accounts to increase the free-plan request limit is also
  prohibited. These are API-Football's account rules, separate from football-data.org's
  rule above that each key applies to a single application.
- Selling the API's data directly is prohibited without permission.
- Access to the API is not a licence to publish its data. Publishing needs permission
  from the relevant rights holders, and leagues, federations or event organisers may
  have rights of their own.
- Uses such as betting platforms, television broadcasting, fantasy sports and
  mass-media distribution may need additional licences from rights holders. This does
  not automatically mean that someone using the API privately for their own betting
  needs one.

## Licence

The project's original code is released under the [MIT License](LICENSE),
Copyright (c) 2026 gbuescu.

That licence covers this project's own work. It gives no rights over third-party
datasets, API content, trademarks, logos or anything else licensed separately,
and the project claims no ownership of them. Their own terms apply.

## Disclaimer

Personal research and entertainment only. Nothing here is betting advice.
Betting carries risk and you can lose money. Past performance does not
guarantee future results.
