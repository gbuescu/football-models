# Setup

Run everything from the repository root. All four scripts sit in the root, so
there are no package paths to worry about.

## Before the first commit

Keep your key out of the repository. It belongs in `.env` or in an environment
variable, never written into a script.

This matters more than it might seem, because removing a key from a file does
not remove it from git history. If a key is ever committed, `git rm` will not
undo it: the history needs rewriting with something like `git filter-repo`, or
starting again from a fresh repo, and the key needs regenerating at
football-data.org either way. Easier to get it right first time.

Two checks worth running before you commit, both of which should come back
empty:

```bash
grep -rn "API_KEY *= *\"" *.py
```

```bash
git ls-files | grep -E "\.env$|\.csv$"
```

The first looks for a key written directly into a script. The second looks for
a `.env` file or a generated CSV export that has been staged by accident. If
either prints anything, stop and deal with it before going further.

## Requirements

Python 3.12 or newer, and nothing else. The scripts use only the standard
library, so there is no `requirements.txt` and no virtual environment needed
unless you want one.

The automatic checks use the oldest supported version and the newest:

| System | Python |
|---|---|
| Ubuntu 24.04 | 3.12 |
| Ubuntu 24.04 | 3.15 |
| Windows Server 2025 | 3.12 |
| Windows Server 2025 | 3.15 |

Python 3.13 and 3.14 should work too, but are not part of those checks. Older
versions are not supported.

## Getting a key

Everyone who runs the scripts needs their own football-data.org key. No key
comes with the project, and you should not use someone else's. Register at
<https://www.football-data.org/client/register>. Each key applies to a single
application: see [Third-party APIs](#third-party-apis).

The scripts are written for the free tier, so Football Models does not need a
paid plan. When last checked, in December 2026, that tier gave scores and
half-time scores and allowed 10 requests a minute. What it covers is up to the
provider and can change. Check its current
[coverage](https://www.football-data.org/coverage) and
[plans](https://www.football-data.org/pricing) before relying on a particular
competition, season or feature.

You do not need any paid statistics add-on either. The scripts are not known to work
with one: see [Corner data](#corner-data).

## Configuring the key

Keep the key in a file called `.env` in the project root, next to the scripts.
If you already have a `.env`, skip the copy step, because copying would replace
it.

**Windows (PowerShell):**

```powershell
Copy-Item .env.example .env
```

```powershell
notepad .env
```

**macOS or Linux:**

```bash
cp .env.example .env
```

Then open `.env` in any text editor.

Replace the placeholder after `FOOTBALL_DATA_KEY=` with your key and save. Put
nothing else on that line: no spaces before the `=`, no `export`, and no comment
after the key. Keep the file as UTF-8 text.

In Notepad use Save, not Save As, which can add `.txt` to the name. To check the
name on Windows:

```powershell
Get-ChildItem -Force -Name .env*
```

You should see `.env` and `.env.example`. If you see `.env.txt` instead of
`.env`, rename it:

```powershell
Rename-Item .env.txt .env
```

In a Git clone, check that Git ignores the file. This should print `.env`:

```bash
git check-ignore .env
```

### Where the scripts look

They use the first real value they find. A blank value or the placeholder counts
as not set.

1. The `FOOTBALL_DATA_KEY` environment variable.
2. `.env` in the same folder as the script.
3. `.env` in the folder above that one.

If you use the environment variable, set it through your system's settings or a
secret store. Typing the key into a command can leave it in your shell's
history.

The scripts send the key to football-data.org in the `X-Auth-Token` header. It is
never part of the web address, and they do not follow redirects, so it goes to no
other site.

### If something is wrong with the key

| What you see | What it means |
|---|---|
| `FOOTBALL_DATA_KEY is not set` | No key was found, or only the placeholder. The script stops. |
| `FOOTBALL_DATA_KEY is set, but it is not a valid key` | There is a space, line break, stray quote or comment in it. The script stops, even if another place has a good key. |
| `.env could not be read` | The file is not UTF-8. Save it again as UTF-8. The script stops. |
| `API error: HTTP Error 4xx` | The key has the right form, but the provider refused the request. The key may be wrong, or your plan may not cover that competition or season. HTTP 429 is the [rate limit](#if-a-request-fails-or-an-answer-is-unusable) instead. |

Spaces around the key and matching quotes are removed for you. The messages never
show the key itself.

### API-Football is not needed

`FOOTBALL_DATA_KEY` is the only setting you need, and the only one in `.env.example`.
You do not need an API-Football account or key.

`regular_prediction_model.py` contains code for API-Football (api-sports.io), a
separate provider with its own account and [terms](#third-party-apis), but that code is
not connected to a normal run. `main()` calls `fetch_corner_matches()` without a league
or season, so it returns nothing and sends no request to API-Football. Setting
`APISPORTS_KEY` would not change the predictions.

Only if that function were called with both would the script look for `APISPORTS_KEY`,
in the same places and order as the main key. If you have set one, you can remove it.
The other three scripts ignore it.

### Keeping keys private

- Keep `.env` on your own computer, and keep it listed in `.gitignore`.
- Never commit a key, or write one into a script, example file or document.
  `.env.example` holds placeholders only.
- Do not treat a private repository as a safe place for keys. Private or public is a
  choice about who can see the code. A key committed to either is in its history, and
  in every copy of it.
- Never put a key in a command, a screenshot, an issue or a support ticket.
- football-data.org's terms say keys must be kept confidential and may not be stored
  in the code repositories of open source projects.
- If a key gets out, stop using it and ask the provider to replace it.

## Data attribution

**Football data provided by the Football-Data.org API**

football-data.org's [terms](https://www.football-data.org/about) ask for this line
in a visible place in an app or website that uses its data. Each prediction script
prints it once when it starts. The line goes to standard error, so it appears in
the terminal but not in a file made with `>`. If you share or publish output, or
build on these scripts, add the line yourself and check the terms for what you may
publish.

The provider's wording refers to an app or website. It has not confirmed that a line
in a command-line program is enough, so do not treat this as proof of compliance.

## Third-party APIs

This is a summary, not legal advice. Read each provider's current terms before you
rely on it. The MIT licence covers this project's own code, not the data from either
API, and the project gives you no right to redistribute that data.

### football-data.org

Needed by all four scripts. Its [terms](https://www.football-data.org/about) include:

- **One application per key.** Each key applies to a single application, and you agree
  not to use it for another. The four scripts here can each be run on their own. The
  provider has not said whether a local command-line project like this is one
  application or several, so this project cannot tell you that one key covers all
  four. If it matters for your use, ask the provider.
- **Confidential keys.** See [Keeping keys private](#keeping-keys-private).
- **Attribution.** See [Data attribution](#data-attribution).
- **After cancelling.** Once a subscription is cancelled, you are not permitted to
  reference data from the API on your own site or service. Cancelling also
  automatically deletes your account with the provider and the data stored and indexed
  with it. The terms do not say what happens to copies saved on your own computer, so
  ask the provider if you are unsure.

### API-Football

Optional, separate from football-data.org and not used in a normal run. Its
[terms](https://www.api-football.com/terms) include:

- **Individual accounts.** API-Football accounts are individual and must not be shared
  with other developers. Creating multiple accounts to increase the free-plan request
  limit is also prohibited. These are API-Football's account rules, separate from
  football-data.org's rule above that each key applies to a single application.
- **No direct resale.** Selling the API's data directly is prohibited without
  permission.
- **Publication.** Access to the API is not a licence to publish its data. You need
  the appropriate permission from the relevant rights holders.
- **Rights in particular competitions.** Leagues, federations or event organisers may
  have rights of their own, so check for each competition you use.
- **Uses that may need extra licences.** Betting platforms, television broadcasting,
  fantasy sports and mass-media distribution may need additional licences from rights
  holders. This does not automatically mean that someone using the API privately for
  their own betting needs one. If you are unsure, ask the provider.

## Smoke test

First check the scripts compile:

```bash
python -m py_compile pl_model.py liga_portugal_model.py cl_corners_model.py regular_prediction_model.py club_backtest.py tools/recalculate_priors.py
```

Silence means they compiled. Then run the Premier League script, which
exercises the most machinery. It predicts every Premier League match scheduled
in the next 7 days (add `--days 14` if that window falls in an international
break):

```bash
python pl_model.py
```

## What a good run looks like

The script fetches the season, then prints a summary of it, then the fitted
ratings, then the predictions. Working through it in order:

It should report 380 finished matches fetched for a completed Premier League
season. It writes no file. If you want the match record as a CSV for your own use,
add `--export-csv NAME_matches.csv` with a name of your choice. Every row names the
source, and an existing file is never replaced. Naming the source is not permission
to share the data. `liga_portugal_model.py` has the same option.
`regular_prediction_model.py` and `cl_corners_model.py` have no CSV export and write
no file.

It then prints the final table, rebuilt from the matches it just fetched. For
2025-26 that means Arsenal top on 85 points, with West Ham, Burnley and Wolves
in the bottom three. **This is the real test.** If the champions or the
relegated clubs are wrong, the data pull is broken, most likely because
`SEASON` is pointing at the wrong year. Everything after this point will still
compute and print, and will be worthless. Fix the fetch before reading on.

The Liga Portugal script is the same idea: 306 matches, and Porto top on 88
points.

After the table it fetches the current season's finished matches and lists
the promoted clubs it found (teams in this season's data but not last
season's). Then come the fitted attack and defence ratings per club, fitted on
both seasons, then the predictions themselves. A few things in that output are
expected rather than faults:

Promoted clubs are rated from their current-season matches, starting from a
measured weak-side prior that fades as they play. Before a promoted club's
first top-flight match, its predictions are marked `PRIOR-BASED`: the model is
using the prior alone. Treat them as assumption rather than measurement.

Corner output is marked as a goal-rating proxy unless you have pasted in real
counts: see [Corner data](#corner-data). That label is accurate and should stay.

The name resolution section lists any fixture spelling that had to be mapped to
a different spelling in the API data. Promoted clubs will show as having no
data for the previous season, which is expected. Anything else showing as not
found is a spelling problem in the fixture list, and worth fixing, because that
club will silently fall back to the promoted-side prior.

### If a request fails or an answer is unusable

**A request fails.** There is no connection, it times out, or the API answers with an
error or with something that is not JSON. The script says so, in most cases with the
words `API error`, and does not crash. What follows depends on the script:

- `pl_model.py` and `liga_portugal_model.py` stop if they cannot fetch last season.
  Without the current season they go on with last season alone.
- `regular_prediction_model.py` goes on with the season it has, or with neutral ratings
  if it has fewer than 10 matches.
- `cl_corners_model.py` goes on with the seasons it has, or with neutral ratings for a
  competition with fewer than 10 matches. Without the list of Champions League teams it
  rates all Champions League newcomers as average.
- Without the upcoming fixtures there is nothing to predict, unless you listed games
  yourself.

Output after a failed request is not meaningful, so do not read predictions from a run
that reported an API error.

**The rate limit is reached (HTTP 429).** The script waits for the number of seconds
that the API names, plus one, and tries once more. If the API names no reset time, it
waits 61 seconds. If the second try fails, that is a failed request like any other. If
the reset time is not a whole number from 0 to 9,999, the script does not wait or try
again, and reports an API error at once.

**An answer arrives but cannot be right.** The run stops with a Python error that says
`unusable answer from the API`. It names the request and the field, and never shows the
value. All four scripts do this on purpose, because a wrong value could otherwise end up
in the predictions. In the matches and fields that a script uses, these stop it:

- malformed data, such as a date that cannot be read;
- a score sent as text, such as `"2"`;
- a finished match without a valid full-time score;
- in the season results, a match status that is missing or that the provider does not
  document;
- in `cl_corners_model.py`, a malformed list of Champions League teams, for example with a
  club that has no name. A club without a country does not stop the run: the script prints
  a warning, and rates the club as average if it is a newcomer.

Unfinished matches in the season results are left out. The provider lists the status
`AWARDED` without describing it: such a match counts if it has a full score, is left out
if it has none, and stops the run if it has half of one.

The upcoming fixtures are handled separately. Only matches marked `SCHEDULED` or `TIMED`
are used. Any other match is left out, even if its status is unknown, and so is one whose
teams are not known yet.

## Corner data

There are four possible sources, and only the first two work today.

- **Goal-rating proxy (the default).** football-data.org's free tier gives scores, not
  corners. The scripts estimate corners from their goal ratings and label the result.
- **Your own counts in `CORNER_DATA`.** All four scripts support this. Paste at least
  10 matches into `CORNER_DATA` near the corner settings in the script, and they
  replace the proxy. With fewer than 10 the proxy is used. Spell team names as
  football-data.org does, and follow the example in the script: a list of matches with
  dates, or in `cl_corners_model.py` a list without dates for each competition code.
- **Match statistics from football-data.org.** Not supported at present, so do not pay
  for statistics to use with these scripts. `pl_model.py`, `liga_portugal_model.py` and
  `cl_corners_model.py` look for `statistics.homeTeam.corners`. The provider's
  [documentation](https://docs.football-data.org/general/v4/match.html) shows
  `homeTeam.statistics.corner_kicks` and `awayTeam.statistics.corner_kicks` instead, so
  expect the proxy on any plan. The code was never tested on a real answer that
  contains statistics, and this project has not confirmed which plans return them.
  `regular_prediction_model.py` does not look for them.
- **API-Football.** Only `regular_prediction_model.py` has code for it, and that code is
  not connected to a normal run: see
  [API-Football is not needed](#api-football-is-not-needed).

## Tests and secret scan

Run both from the main folder. Neither needs a key or contacts an API, and the tests
use made-up keys and answers. GitHub Actions is set up to run them on every push and
pull request to `main` (`.github/workflows/ci.yml`).

### The tests

```bash
python -B -m tests
```

This runs every test file and ends with `ALL TESTS PASSED, none skipped`, or with a
list of problems. A skipped test, or a test file that could not be loaded, counts as a
problem. It can take a couple of minutes on Windows. The tests include the secret scan,
so they need Git and a full clone too.

### The secret scan

```bash
python -B tools/scan_secrets.py
```

| Result | Exit code | Meaning |
|---|---|---|
| `FULL PASS` | 0 | Every required check finished, and nothing was found |
| `FAIL` | 1 | A credential or a prohibited file was found |
| `INCOMPLETE` | 2 | Something could not be inspected, so this is not a pass |

It looks at:

- the files Git tracks or would add, and what is staged;
- everything reachable from the checked-out commit: commit messages, file contents and
  file names, and the messages of tags on those commits.

**`INCOMPLETE` is not a pass.** A key removed from the files can still be in an older
commit, so a scan that could not read the whole history proves nothing about it. The
usual causes are a ZIP download, a shallow or partial clone, and Git not being
installed. For a shallow clone, run `git fetch --unshallow` and scan again. The scan
never downloads missing history itself.

The history it scans is the one behind the checked-out commit, not every branch or tag
in the repository. To scan another branch, check it out and run the scan again.

A finding gives the place and the kind of problem. It never shows the value, and it
does not show the name of a private file. For a current file, the place is the file name
and line number. For the history it is an ID, and what that ID stands for depends on the
finding:

| The finding says | The ID is | To look it up |
|---|---|---|
| `history: commit <id>` | A commit, with the problem in its message | `git show --no-patch <id>` |
| `history: <file>, in commit <id>` | A commit that contains a private file, normally the one that added it | `git show --stat <id>` |
| `history: blob <object-id>` | One saved version of a file, **not a commit** | `git log --find-object=<object-id>` |
| `history: tag <id>` | A tag, with the problem in its message | `git cat-file tag <id>` |

For a blob, `git log --find-object=<object-id>` lists the commits that introduced or
removed that version of the file. Add `--stat` to see the file name, and `-m` if a merge
may have added it. The shortened ID from the finding is enough. The commands for a commit
message or a tag show the whole message, including the secret, so do not share their
output.

If a real key is found, replace it at the provider first. Removing it from the files is
not enough.

What it cannot do:

- It knows common key formats, and values given to names such as `key` or `password`.
  It can miss others, so even a `FULL PASS` is not proof that there is no secret.
- It does not look at branches or tags outside the checked-out commit's history, at files
  Git ignores (such as your own `.env`), or inside archives and other compressed files.
- It reads UTF-8, UTF-16 and UTF-32 text. It does not decode anything else, such as
  Base64.
- On GitHub it runs after a push, when a key in a public repository is already exposed.
  Run it on your own computer before you push.

## Backtest (optional)

`club_backtest.py` replays 2019-20 to 2025-26 against Pinnacle's odds. It works
only on CSV files that you supply. No match or odds data comes with this repo,
and the script downloads nothing. The prediction scripts do not need any of
this, so skip it if you have no such files.

Put your files in `data/clubs/`, which is gitignored:

- **Names:** `<season>_<league>.csv`, for example `2526_E0.csv` for the 2025-26
  Premier League. You need seasons `1819` to `2526` for `E0` (Premier League),
  `E1` (Championship) and `P1` (Primeira Liga), 24 files in all.
- **Match columns:** `Date` (day/month/year), `HomeTeam`, `AwayTeam`, `FTHG` and
  `FTAG` (full-time home and away goals).
- **Odds columns, decimal:** Pinnacle's early prices `PSH`, `PSD`, `PSA`,
  `P>2.5`, `P<2.5` and closing prices `PSCH`, `PSCD`, `PSCA`, `PC>2.5`,
  `PC<2.5`. A match with missing odds is left out of the market comparison.

Check your data provider's terms, both for using the files and for sharing
anything calculated from them. Then run:

```bash
python club_backtest.py
```

It makes no API calls and needs no API key. It takes a few minutes and writes
its report to `outputs/club_backtest_results.md`, which is also gitignored. If
files are missing it lists them. If a file differs from the copy the script was
developed on, it prints a warning and carries on.

## Recalculating the priors (optional)

The starting ratings for promoted and relegated clubs can be recalculated from
openfootball's public-domain results:

```bash
python tools/recalculate_priors.py
```

It needs an internet connection but no API key, and it changes no file.
`docs/PARAMETER_PROVENANCE.md` explains the method and its limits.

## First commit

Once the two checks under [Before the first commit](#before-the-first-commit) come
back empty:

```bash
git init
```

```bash
git add .
```

```bash
git status
```

Read that status output properly and confirm `.env` and any generated CSV files
are not staged. Then commit:

```bash
git commit -m "Football prediction models"
```

Before you push, run the [secret scan](#the-secret-scan). It should say `FULL PASS`.

## Creating the remote

A repository can be private or public. That decides who can see the code. It does not
make the repository a safe place for keys, so the rules under
[Keeping keys private](#keeping-keys-private) apply either way. For a private one:

```bash
gh repo create football-models --private --source=. --push
```

For a public one, use `--public` instead of `--private`.

Or set the remote by hand:

```bash
git remote add origin git@github.com:<user>/football-models.git
```

```bash
git branch -M main
```

```bash
git push -u origin main
```

## After pushing

Confirm nothing unwanted made it in:

```bash
git ls-files
```

Read the list. It should be the four scripts, `club_backtest.py`, `tools/`,
`tests/`, `.github/`, the markdown files (including `docs/`), `LICENSE`,
`.env.example` and `.gitignore`. If a `.env` is in there, treat the key as exposed, even in a private
repository: ask the provider to replace it, then remove the file from the history. A
CSV export does not hold your key, but it is fetched match data, so remove it from the
history too.
