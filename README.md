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

## What is in the repo

### `regular_prediction_model.py`

The standard general model. Dixon-Coles goals model with a corners predictor on
top. Outputs 1X2, over/under 1.5, 2.5 and 3.5, both teams to score, the three
most likely scorelines, double chance, and corner markets. It is the only script that
can read real corner counts from a second API if you have a key for one. Set
the competition code in `main()`. Like the league scripts, it fits last season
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
Championship season), with time-decay and shrinkage. Measured priors cover new
sides: relegated and promoted clubs in the Championship, and CL newcomers from
outside the big five leagues. It has no half-time layer, and prints a small
correct score grid the league scripts do not.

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
In the league scripts it is measured on past sides promoted to that league, and
`cl_corners_model.py` has measured priors of its own.

Reliability improves once a season is under way and there is enough of a match
record to fit. Early-season predictions are weak, and matchday one is the worst
of the lot: it projects a May snapshot onto an August squad, across a summer of
transfers and managerial changes. Fitting last season alongside the current
one softens this, but promoted clubs stay shaky for longer, because their
rating leans on a prior until they have played enough games. The scripts label
those predictions rather than hiding them.

## Data limits

Worth being straight about what the data does and does not contain.

The free football-data.org tier gives scores and half-time scores, plus the
date and matchday. That is all. No shots, no possession, no cards, and no
per-player data. The rate limit is 10 requests a minute.

Corners are not in the free feed. Unless you have richer data, corner output is
a proxy worked out from goal ratings, on the reasoning that a side that
outscores its opponent usually wins more corners too. The scripts label this in
their output, and switch to real counts on their own if better data becomes
available. It is directionally useful and no more than that.

Player props are not supported and cannot be. There is no per-player data in
the feed, so any goalscorer or shots-on-target number would be invented.

The models cannot see injuries, suspensions, team news, line-ups, rotation,
weather, motivation or tactical changes. A side resting players before a cup
tie looks exactly like a side at full strength. Anything of that sort you have
to weigh yourself, on top of what the model gives you.

## Setup

You need Python 3.8 or newer. There is nothing to install: the scripts use only
the standard library, so there is no `requirements.txt`.

Get a free API key from
<https://www.football-data.org/client/register>, then copy the example
environment file and put your key in it:

```bash
cp .env.example .env
```

Open `.env` and set `FOOTBALL_DATA_KEY` to your key. The file is gitignored, so
it will not be committed. If you would rather not use a file, the scripts read
the same variable from the environment:

```bash
export FOOTBALL_DATA_KEY=your_key_here
```

There is one optional key, `APISPORTS_KEY`. Only `regular_prediction_model.py`
reads it, and only to pull real corner counts from API-Football. Leave it blank
and that script falls back to the corner proxy. The other three scripts ignore
it entirely.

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
the API. Add `--days 14` for a longer window, for example to reach the next
Champions League matchday over an international break. To predict specific
games instead, list them in `FIXTURES` near the top of the file (`CL_FIXTURES`
and `ELC_FIXTURES` in `cl_corners_model.py`).

Seasons are keyed by their starting year, so 2025 means the 2025-26 season.
The scripts work them out from today's date: from June, the next season counts
as current. In the league scripts `SEASON` is the last completed season, and
the current one (`SEASON + 1`) is fitted alongside it. Set `SEASON` to a year
to analyse an older season. `regular_prediction_model.py` assumes an
August-to-May season, so pin its `SEASON` for a calendar-year league. The
season is always passed to the API explicitly. Leaving it out asks for the
current season, which in August has no finished matches, and every team would
quietly be rated as average.

The free tier allows 10 requests a minute. `cl_corners_model.py` makes 9 or 10
a run and the others 3 or 4. If a script hits the limit, it waits for it to
reset and retries, so back-to-back runs are slower but complete.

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

## Disclaimer

Personal research and entertainment only. Nothing here is betting advice.
Betting carries risk and you can lose money. Past performance does not
guarantee future results.
