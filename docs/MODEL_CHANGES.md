# Model changes, October 2026

This file records what changed in the four scripts and why.

**About the evidence.** The figures here come from football-data.org results, fetched by the scripts
themselves. The home-advantage figures in section 1 are in-sample. The Champions League figures are
walk-forward: each week was predicted from earlier matches only, and versions were compared on paired
per-match log loss, where negative means better and *t* is the paired t-statistic. None of them shows
where the values of the Champions League newcomer prior come from (section 6).

The league changes were tested on third-party files. Permission to redistribute figures derived from
those files has not been established, so none are given here. The measured league priors can be
recalculated from openfootball data ([PARAMETER_PROVENANCE.md](PARAMETER_PROVENANCE.md)).

**Historical predictive performance does not establish a reliable betting edge. No market-edge claim is
made by this public validation.**

## Summary

| Change | Scripts | Evidence or reason |
|---|---|---|
| Home advantage applied once, not twice | all four | in-sample PL home goals 1.55 predicted vs 1.53 observed (was 1.86) |
| Zero-goal collapse fixed (pseudo-goal, shrinkage; floor in the CL script's corner fit only) | all four | the CL script crashed after matchday 1, now runs |
| CL/ELC fixture names resolved, with warnings | `cl_corners_model.py` | 3 of 8 CL names silently got neutral ratings |
| Last season plus the current one fitted | all four | CL 1X2 −0.044 (t −6.3); leagues: see section 4 |
| Fixtures fetched from the API | all four | n/a |
| Fading priors for new sides | `pl_model.py`, `liga_portugal_model.py`, `cl_corners_model.py` | league values measured and recalculable; origin of the CL values not verified, see section 6 |
| Longer CL history for returning clubs | `cl_corners_model.py` | partly validated, see section 7 |
| Club backtest against bookmaker odds | `club_backtest.py` | works on files you supply, see section 9 |
| Seasons from today's date, rate-limit retry | all four | see section 10 |
| Low-score correction fixed at 0 in the league fits | all four (not the CL fit) | removes a fitted parameter, see section 11 |
| 1X2 shrink toward 0.5 removed | `pl_model.py`, `liga_portugal_model.py`, `regular_prediction_model.py` | removes an arbitrary adjustment, see section 11 |
| Three likely scores printed instead of one | all four | see section 11 |

## 1. Home advantage applied once

All four scripts multiplied the league's home-goal average by a home-advantage constant (1.20 to
1.35). The home-goal average already contains home advantage, so it was counted twice. The scripts'
own in-sample fits on 2025-26 show the effect:

| | Home goals pred / obs | Home win pred / obs |
|---|---|---|
| Premier League, before | 1.86 / 1.53 | 48.4% / 42.6% |
| Premier League, after | 1.55 / 1.53 | 41.8% / 42.6% |
| Liga Portugal, before | 2.05 / 1.50 | 52.7% / 41.2% |
| Liga Portugal, after | 1.58 / 1.50 | 44.2% / 41.2% |

The fits now use `home_advantage=1.0`, and the decay-weighted home and away goal averages carry each
competition's measured split. The `HOME_ADV`, `CL_HOME_ADV` and `ELC_HOME_ADV` constants are gone.
The corner proxy keeps its own `HOME_CORNER_ADV`, applied once.

## 2. Zero-goal collapse

The rating update is `(goals / expected) ** lr`. For a side on 0 goals that is exactly 0, whatever
`lr` is. In `cl_corners_model.py`, five CL sides had not scored after matchday 1, so their attack
went to 0 and `log(0)` crashed the script.

Every ratio now adds one pseudo-goal at the expected rate, `(goals + 1) / (expected + 1)`, which is
negligible over a season and removes the collapse. As backstops, `cl_corners_model.py` also gets the
league scripts' sample-size shrinkage in both its goal and corner fits, and a 0.1 floor in the corner
fit only. The goal fit has no floor. The league scripts needed the same
pseudo-goal once they started fitting the current season (section 4), because promoted sides were
then exposed to the same problem.

## 3. Name resolution in `cl_corners_model.py`

Fixture names were matched exactly, so 'Bayern München', 'Barcelona' and 'Atletico Madrid' (the
API has 'Bayern', 'Barça' and 'Atleti') silently got neutral 1.0 ratings. Names are now matched
exactly, accent- and punctuation-insensitively, or via an `ALIASES` table. There is deliberately no
fuzzy guessing. An unmatched name prints a `[warn]` line instead of passing silently.

## 4. Last season plus the current one

**League scripts.** `pl_model.py` and `liga_portugal_model.py` used to fit the completed season
only, so in October they ignored everything played since August. Stage one still analyses the
completed season (`SEASON`, with the rebuilt-table sanity check). Stage two now fits that season
plus the current one (`CURRENT = SEASON + 1`), and the existing time-decay weights recent matches
most.

**Championship.** It is now fitted the same way, on `ELC_SEASON - 1` plus `ELC_SEASON`, with
time-decay and shrinkage. A fit on the current season alone has very little to go on in August and
September.

**Champions League.** After one matchday a current-season-only fit knows almost nothing (it had
Viking ahead of Bayern). The CL is now fitted on previous seasons plus the current one (see section 7
for the window). Walk-forward over 2024-25 and 2025-26, 378 matches, against the old current-season
fit:

| | First 4 weeks (72) | Weeks 5+ (306) | All (378) |
|---|---|---|---|
| Exact-score log-likelihood | −0.039 (t −1.5) | −0.061 (t −4.2) | −0.057 (t −4.5) |
| 1X2 log loss | −0.033 (t −2.4) | −0.046 (t −5.8) | −0.044 (t −6.3) |

## 5. Fixtures from the API

All four scripts now predict every `SCHEDULED`/`TIMED` match from today through `DAYS_AHEAD` (7)
days. Use `--days N` to change the window, for example `--days 14` to reach the next CL matchday
over an international break. Team names come from the API, so they resolve exactly. Listing games in
`FIXTURES` (`CL_FIXTURES` / `ELC_FIXTURES` in `cl_corners_model.py`) predicts those instead.

## 6. Fading priors for new sides

The old promoted-side prior (0.80 attack / 1.20 defence) was a judgment call. It also applied only
before a side's first match, after which the fit shrank the side toward league average like
everyone else, so promoted sides were treated as average from game two.

The new league values are first-season goals scored and conceded per game relative to the league
average (defence above 1 means it concedes more). They cover 2019-20 to 2025-26 and can be
recalculated from openfootball results with `tools/recalculate_priors.py`
([PARAMETER_PROVENANCE.md](PARAMETER_PROVENANCE.md)):

| New side | Sides | Attack | Defence |
|---|---|---|---|
| Promoted to the Premier League | 21 | 0.69 | 1.25 |
| Promoted to Liga Portugal | 19 | 0.78 | 1.08 |
| Relegated to the Championship | 21 | 1.18 | 0.79 |
| Promoted to the Championship | 21 | 0.88 | 1.10 |

The Champions League prior, for newcomers from outside the big five leagues, is not in this table. The
origin of its values has not been independently verified, and no test result is given for them here
([PARAMETER_PROVENANCE.md](PARAMETER_PROVENANCE.md)).

A new side starts at its prior and is shrunk toward a target that fades from the prior to 1.0 as it
plays, worth `PRIOR_GAMES` = 5 games of its own results. The exact number is a choice, not a
measurement. Promoted sides are teams in this season's data but not last season's, which needs no
extra API call. Relegated Championship sides are those in last season's Premier League
(one API call). For the CL, each club's country comes from the API's CL team list. Newcomers from
England, Spain, Germany, Italy or France stay average, because a prior for them was not reliably
better. That says nothing about the values used for the other newcomers. AS Monaco counts as France.

Ratings stay normalised to a geometric mean of 1. Rescaling to the priors' mean was tried and
dropped: these priors aren't reciprocal, and it shifted every match's goal level by about 1%.

The half-time fits use the same priors. That part has not been tested separately.

## 7. CL history window

A CL newcomer is a side with no CL match in the previous seasons that are fitted. With one previous
season, clubs that qualify most years but missed a season, such as Porto, Feyenoord and Shakhtar, got
the weak newcomer prior. Real Betis v Porto was 80/13/7.

`CL_HISTORY = 3` previous seasons are now fitted (2023-24 to 2025-26 for 2026-27), with time-decay,
so those clubs are rated from their own CL results. Betis v Porto is now 61/18/21.

This window is only partly validated, and the test below is of the window, not of the newcomer
prior's values. Two previous seasons against one, walk-forward on 2025-26 (189
matches), gave 1X2 −0.012 (t −1.2) overall and −0.054 (t −2.0) in the first four weeks: consistent,
but not significant overall. The third season can't be tested, because the free tier serves the CL
only from 2023-24, so no test season has three seasons of history before it. In practice it only
reaches clubs that have been out for two seasons, and those matches carry about 0.2 weight each after
decay.

There is a side effect. A side whose only CL data is old is held near average rather than near the
newcomer prior. Slovan Bratislava lost all eight of their 2024-25 games, but Bratislava v Stuttgart
comes out at 40/20/40, which is probably too kind to Bratislava.

## 8. API usage

The free tier allows 10 requests a minute. `cl_corners_model.py` makes 9 a run, or 10 to 12 with
`--days 10` or more: four CL seasons, the CL team list, two Championship seasons, last season's
Premier League, and fixtures. Corners reuse the match lists already fetched. Fixtures for both
competitions come from one cross-competition request per 10 days, because that endpoint rejects
longer ranges. Its `dateTo` is exclusive.

If the limit is hit, the script normally waits for the counter to reset and retries once. `SETUP.md`
gives the exact rule. Before, the script reported the error and went on without that data. The other
scripts make 3 or 4 requests a run and retry the same way (section 10).

## 9. Club backtest

`club_backtest.py` replays 2019-20 to 2025-26 for the Premier League, Championship and Liga Portugal
against Pinnacle's early and closing prices. Each week is predicted from earlier matches only, using
each script's own fitting and scoring code.

It works only on CSV files you supply (`SETUP.md` lists them), and it downloads nothing. Its report goes
to `outputs/`, which Git ignores. No results are published here, for the reason given at the top. There
are no free CL odds, so the CL fit can't be tested this way.

Any future change meant for betting should show positive closing-line value across leagues before anyone
stakes money on it.

## 10. Seasons, rate limits and the standard model

The season constants used to need bumping every August, and forgetting gave no error. Each script
now has `current_season()`, which returns the starting year of the season in progress, or of the
next one from June. The league scripts' `SEASON` is the last completed season, and
`cl_corners_model.py`'s `ELC_SEASON` and `CL_SEASON` are the current one. Every API request still
passes the season explicitly. Pin any of them to a year to override.

Fixtures fetched from the API carry the data's own team names, so the league scripts now match them
exactly and never by shared words. A name with no data is a side with no match yet, and it gets the
promoted prior. The hand-kept `PROMOTED` lists now only matter for hand-typed fixtures.
`liga_portugal_model.py`'s word matcher had no promoted guard at all, so this closes a real gap
there.

The league scripts and the standard model used to treat the rate limit like any other API error, and
did not try again. All four now normally wait for the reset and retry once (section 8). `SETUP.md`
says what each script does after other API errors.

`regular_prediction_model.py` fetched matches with no season parameter, so it fitted the current
season only, had no prior for new sides, and needed hand-typed fixture names to match exactly. It
now fits last season plus the current one, time-decayed. A side with no match last season starts
from a fading prior, `NEWCOMER_ATT/DEF` = 0.73/1.16. That equals the geometric mean of the rounded
Premier League and Liga Portugal priors, which is adopted here as a reproducible convention. It is not
a proven account of how the values were first chosen. Hand-typed names resolve exactly, accent-insensitively or via `ALIASES`, with a
warning if they don't.

## 11. Low-score correction, 1X2 shrink and likely scores

When no low-score correction is applied, 1-1 is the modal scoreline whenever both expected-goal rates
are between 1 and 2. The next-most-likely scoreline is at least 70% as probable under the independent
Poisson distributions. The scripts now print the three most likely scores instead of one.

The Dixon-Coles correction (`rho`) moves probability between low scores. A negative `rho` takes it from
1-0 and 0-1 and gives it to 0-0 and 1-1. It was refitted on every run, so a value fitted to one sample
of matches moved every draw price.

`rho` is now fixed at 0, meaning no correction, in `pl_model.py`, `liga_portugal_model.py`,
`regular_prediction_model.py` and the Championship half of `cl_corners_model.py`. This removes a fitted
parameter. The scripts still compute the fitted value and print it for information. The Champions League
fit keeps its fitted `rho`: it always lands on +0.05 and beats zero on 1X2 there (−0.0025, t −2.4, 378
matches). Over/under prices do not depend on `rho`, since the correction only moves probability between
scores with fewer than three goals.

The league scripts and the standard model also pulled each 1X2 probability 8% toward 0.5, for full-time
and half-time prices. That makes every favourite less confident than the ratings imply. The shrink is
now off (`ONE_X_TWO_SHRINK = 0.0`), so the printed probabilities are the model's own.
`cl_corners_model.py` never had a shrink.

## Known limitations

No betting edge is claimed. See the note at the top.

CL returners and strong newcomers are rated crudely. Weak returners like Slovan Bratislava come out
too generous, and strong clubs from strong non-big-five leagues that are new to the window, such as
Fenerbahçe, are rated like minnows until they have played a few games. A proper fix needs outside
data such as UEFA coefficients. Treat early league-phase CL prices on those sides with caution.

`regular_prediction_model.py` uses a generic newcomer prior. It isn't measured for your league, and
in a second division it underrates relegated clubs.

Corners are a goal-rating proxy unless you paste at least 10 matches of real counts into
`CORNER_DATA`. No automatic corner feed is known to work: three scripts look for corners in
football-data.org's match data, but not where the provider documents them
(`homeTeam.statistics.corner_kicks` and `awayTeam.statistics.corner_kicks`), and
`regular_prediction_model.py` doesn't look there at all.

Hand-typed fixtures still rely on the `PROMOTED` name lists in the league scripts. Update them each
summer if you type fixtures in rather than fetching them.

The Champions League fit over-predicts draws. Over 378 walk-forward matches it priced 20.0% draws
against 15.6% observed, and 1-1 at 8.6% against 5.3%, about two standard errors each. Actual goal
difference runs at 1.26 times the predicted one (standard error 0.14), which suggests the CL ratings
are too compressed. A stretch factor chosen on one season hurt the other, so nothing has been
changed.
