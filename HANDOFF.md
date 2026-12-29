# Maintenance notes

Notes for anyone picking the scripts up later, including me. Several decisions
in here look like bugs and are not. Read this before changing the modelling
code.

For what the repo is and how to run it, see `README.md` and `SETUP.md`.

## The scripts

Four scripts, all in the repository root, all standard library only, plus
`club_backtest.py`, which tests them against bookmaker odds in CSV files you
supply, and `tools/recalculate_priors.py`, which re-measures the promoted and
relegated priors. `docs/MODEL_CHANGES.md` records what changed in October 2026
and why. Read it before changing the modelling code.

`regular_prediction_model.py` is the standard model and the base the others are
refined from. It is not a legacy file. If a competition has no script of its
own, this is the one to point at it.

`pl_model.py` and `liga_portugal_model.py` are the two mature league scripts,
both run against live data. `cl_corners_model.py` is a simpler variant for
the Champions League and the Championship: simpler output and no half-time
layer, but since October 2026 the same multi-season, time-decayed fit as the
league scripts.

Do not merge these into one architecture without deciding to do so on purpose.
They have different priors, different fitting windows and different
modelling layers, and those differences are the point.

## Data constraints

Checked against football-data.org's own documentation and pricing rather than
assumed. These are the main source of confusion about why something does not
work.

The scripts are written for the free tier. Per finished match the models use the
full-time score, the half-time score, the date and the matchday.

They use no corners (unless pasted in), shots, possession, cards or player data. The
provider also documents match statistics, including corners, but this project has not
confirmed which plans return them, and the scripts are not known to read them (see
below).

Player props are not modelled. The provider's
[match documentation](https://docs.football-data.org/general/v4/match.html) shows
line-ups, benches, goal scorers, assists and bookings with the players named, where
the competition and the account's access allow. No script reads any of it, so any
goalscorer or shots-on-target number from them would be fabricated.

Rate limit is 10 requests a minute on the free tier. Competition codes in use:
`PL`, `ELC`, `PD`, `BL1`, `SA`, `FL1`, `CL`, `EL` (often 403 on free), `EC`,
`PPL`, `WC`.

The consequence is that the corner models normally run on a goal-rating proxy, with
corner form derived from fitted goal ratings via `attack ** 0.6`. Every script labels
this in its output. Do not widen that claim or remove the label.

**Real corner counts only come from `CORNER_DATA` today.** All four scripts use counts
pasted in there, given at least 10 matches (per competition in `cl_corners_model.py`).
Do not claim any automatic corner feed:

- `pl_model.py`, `liga_portugal_model.py` and `cl_corners_model.py` each have a
  `fetch_corner_matches()` that runs when `CORNER_DATA` is empty and looks for corners
  in football-data.org's match data. It reads `statistics.homeTeam.corners`, but the
  provider's [documentation](https://docs.football-data.org/general/v4/match.html) shows
  `homeTeam.statistics.corner_kicks` and `awayTeam.statistics.corner_kicks`. As written
  it should find nothing on any plan. It was never tested on a real answer that contains
  statistics. Do not call this supported until it has been. To fix it, start from a real
  answer from `api_get(f"/matches/{id}")` on an account that returns them.
- `regular_prediction_model.py` never looks for corners in football-data.org's data.
  Its `fetch_corner_matches()` is for API-Football and is not connected to a normal
  run (see the next section).

## Keys, attribution and licence

**Everyone brings their own key.** Each person who runs or maintains this
registers for their own football-data.org key and sets it as `FOOTBALL_DATA_KEY`.
Never pass a key on with the project. `SETUP.md` has the instructions. The key loading and request code
(`_clean_key`, `_load_api_key`, `_open`, `api_get`) is repeated in all four
scripts on purpose, because each one stands alone, and the tests fail if the
copies differ. Each script reads its key at the first request, so importing one needs
no key. The loader checks the environment, then `.env` next to the script,
then `.env` one folder up. `.env` stays on the local machine and is gitignored, and
`.env.example` holds placeholders only. No key belongs in source code or in a
repository, private or public: a private repository is a choice about who sees the
code, not a place to keep credentials.

**One key, one application.** football-data.org's terms apply each key to a single
application. The four scripts run independently, and the provider has not said
whether this local project is one application or several. Do not claim that one key
covers all four. Anyone for whom it matters should ask the provider.

**`APISPORTS_KEY` has no effect on a normal run yet.** It is optional and belongs to
API-Football, a separate provider. Only `regular_prediction_model.py` reads it. Its
`main()` calls `fetch_corner_matches()` without a league or season, so that function
returns nothing and the corner proxy is used. Before connecting it, read
[API-Football's terms](https://www.api-football.com/terms). API-Football accounts are
individual and must not be shared with other developers. Creating multiple accounts to
increase the free-plan request limit is also prohibited. These account rules are
API-Football's own, separate from football-data.org's one application per key. Direct
resale of the data is prohibited without permission, and publishing it needs permission
from the relevant rights holders, which can differ by competition. Uses such as betting
platforms, television broadcasting, fantasy sports and mass-media distribution may need
additional licences from rights holders. That does not automatically mean that someone
using the API privately for their own betting needs one.

**The attribution line has to stay.** football-data.org's terms ask for this
wording in a visible place:
"Football data provided by the Football-Data.org API".
Each script prints it once, as the first thing `main()` does. It goes to standard
error so that standard output stays as it was. `club_backtest.py` and
`tools/recalculate_priors.py` do not print it, because they do not use that API.
The terms speak of an app or website, not of command-line tools. The provider has not
confirmed this placement, so do not describe it as proven compliance.

**Cancelling a football-data.org subscription.** The
[terms](https://www.football-data.org/about) say that afterwards the customer may not
reference data from the API on their own site or service. They also say that the
customer's account is deleted, with the data the provider stored and indexed for it.
They do not mention copies saved on a user's own computer.

**MIT covers this project's own code only.** It does not cover API content or
anyone else's data. Do not commit fetched matches, and check the source's terms
before publishing figures calculated from its data.

## Tests, secret scan and CI

The scripts support Python 3.12 or newer. `.github/workflows/ci.yml` runs four
combinations: Python 3.12 and 3.15, each on Ubuntu 24.04 and Windows Server 2025. Do
not describe 3.13 or 3.14 as tested because of it. When the minimum changes, update the
workflow, `README.md`, `SETUP.md` and this file together; a test compares them.

Before every push, run both of these from the main folder:

- `python -B -m tests` runs every test. It fails on a skipped test and on a test file
  that was not loaded, which `python -m unittest` does not.
- `python -B tools/scan_secrets.py` ends with `FULL PASS` (exit code 0), `FAIL` (1) or
  `INCOMPLETE` (2). It starts as `INCOMPLETE`, and passes only when every check has
  finished and every object behind the checked-out commit was read and matches its id.
  Never turn `INCOMPLETE` into a pass or a skipped test: that was the fault in the
  scanner it replaced. `SETUP.md` lists what it covers and what it cannot see.

The workflow is read-only and holds no key. Keep it that way: `pull_request` and never
`pull_request_target`, `contents: read`, no secrets, actions pinned to full commit ids,
and `fetch-depth: 0`, because the scan needs the whole history. A pull request can
change the scanner, the tests and the workflow themselves, so read those changes by
hand: a green result does not vouch for them.

The tests block connections to other computers from inside Python only. Nothing blocks
them at the level of the operating system, and Git is not covered.

## Decisions that are deliberate

**The season is always explicit.** football-data.org keys a season by its
starting year, so `2025` is the 2025-26 season. Requesting without the
parameter returns the current season, which in August has zero finished
matches and silently produces neutral 1.0 ratings for everyone. This is the
easiest way to get confident-looking rubbish out of these scripts, so every
request passes a season. The seasons come from today's date via
`current_season()`: from June, the next season counts as current. In the
league scripts `SEASON` is the last completed season and
`CURRENT = SEASON + 1` is fitted alongside it. In `cl_corners_model.py`,
`ELC_SEASON` and `CL_SEASON` are the seasons in progress. Pin any of them to a
year to override.

**Promoted-side priors.** Newly promoted clubs appear nowhere in last season's
top-flight data. Rating them a neutral 1.0 would put them mid-table, so they
start from `PROMOTED_ATT` / `PROMOTED_DEF`, measured on past promoted sides
(Premier League 0.69 / 1.25, Liga Portugal 0.78 / 1.08). As they play, the
target they are shrunk toward fades from the prior to league average, worth
`PRIOR_GAMES` = 5 games. Before a promoted club's first match its predictions
print `PRIOR-BASED`, and the model is echoing the assumption back. The
Championship has its own relegated and promoted priors. All of these league
priors are measured, not judgment calls, and can be recalculated from
openfootball results with `tools/recalculate_priors.py`. The Champions League
has a prior for newcomers from outside the big five leagues. The origin of its
values has not been independently verified, so do not call them measured
(`docs/PARAMETER_PROVENANCE.md`).

**Name resolution is defensive on purpose.** Naive token matching silently
mapped Coventry City and Hull City to Man City, on the shared token "city",
neither club being in last season's data. That would have rated a promoted side
as Manchester City while printing `RELIABLE`. Three guards, all load-bearing:
promoted clubs (the `PROMOTED` names) resolve by alias or exact name only and
never reach token matching, an explicit `ALIASES` table does the real work, and
a match on a weak token alone ("city", "united", "town", "albion") is rejected
rather than guessed. Fixtures fetched from the API use the data's own names, so
they skip token matching altogether. A name with no exact match there is a side
with no match yet and gets the promoted prior. The `PROMOTED` lists therefore
only matter for hand-typed fixtures. Keep all three.
Removing any one brings back silent, confident-looking errors.

**Negative binomial for corner totals.** Corner counts are over-dispersed and
plain Poisson runs its tails too tight. `nb_pmf(k, mu, phi)` uses
`phi = variance/mean`, defaulting to 1.25 and re-estimated from data when real
corners exist. Measured effect at mu=10.2: Over 7.5 moved from 79.7% to 76.7%,
Over 13.5 from 15.1% to 17.4%. Goals stay Poisson with the Dixon-Coles
correction.

**`rho` is fixed at 0 in the league fits.** Zero means no low-score correction.
It used to be refitted on every run by a log-likelihood grid, so a value fitted
to one sample moved every draw price. The fitted value is still printed for
information. The Champions League fit keeps its fitted `rho`, which does beat
zero there. Do not go back to refitting in the leagues without testing it out of
sample.

**No 1X2 shrink.** The league scripts and the standard model used to pull each
1X2 probability 8% toward 0.5, which makes every favourite's price less
confident. `ONE_X_TWO_SHRINK` is 0 now, which means no adjustment. The mechanism
is still there, so leave it off unless an out-of-sample test says otherwise.

**Home advantage is applied once.** It comes from each competition's own
decay-weighted home and away goal averages. The scripts used to multiply a
per-league constant on top (1.20 to 1.35) as well, which counted it twice:
Premier League home goals came out at 1.86 against 1.53 observed. Don't add a
multiplier back.

## Validation state

Both league scripts have been run against live data and the output sanity
checks out. Premier League: 380 matches fetched, rebuilt table gives Arsenal
champions on 85 points with West Ham, Burnley and Wolves relegated. Liga
Portugal: 306 matches, Porto champions on 88 points, Tondela and AVS down.

The rebuilt final table is the built-in fetch sanity check. If the champions
are wrong, the pull is broken. Stop and fix that before reading any prediction.

`club_backtest.py` can replay 2019-20 to 2025-26 for the Premier League,
Championship and Liga Portugal against bookmaker odds, using CSV files you
supply. No results from it are published here, because permission to
redistribute figures derived from third-party data has not been established.
The Champions League can't be tested this way, because there are no free CL
odds.

Historical predictive performance does not establish a reliable betting edge.
No market-edge claim is made by this public validation.

Also tested in a sandbox without network access: name resolution against
realistic API spellings, promoted-prior fallthrough, negative binomial against
Poisson tails, full-season analysis on synthetic 306 and 380 match seasons, and
graceful degradation when the API is unreachable.

## Known limitations, kept in the README on purpose

Matchday one predictions project a May snapshot onto an August squad, across a
summer of transfers and managerial changes. It is the least reliable week of
the season and no amount of arithmetic fixes that.

Small samples still overfit. In the league scripts `confidence_flag` fires
`OVERFITTED`, `EXTREME RATIO` or `HIGH-VARIANCE` accordingly; trust goals
markets over result markets when it does. In the Champions League the weak
spot is early in the league phase. Clubs back after a long absence are held
near average, and strong newcomers from outside the big five are rated like
minnows until they have played (`docs/MODEL_CHANGES.md`, section 7).

The model cannot see injuries, rotation, motivation or team news.

All probabilities are estimates. Accumulators and bet builders are structurally
negative expected value once the bookmaker's margin and the correlation between
legs are priced in.

## If you are extending this

Test any modelling change out of sample, before and after. If you have your own
data files, `club_backtest.py` does this walk-forward. A change worth keeping
improves log loss, and anything meant for betting would have to show positive
closing-line value there first. Keep reports made from third-party data out of
the repository unless their terms allow sharing.

Worth doing, in rough order of value:

A shared `common.py` for the Poisson and Dixon-Coles core, which is currently
copy-pasted across all four scripts. It touches every file, so do it as its own
commit, and keep the per-league constants separate where they are.

A `--season` and `--competition` command line interface via `argparse`, instead
of editing module constants by hand.

Do not commit `.env`, generated CSV exports or output folders. `.gitignore`
covers all three.
