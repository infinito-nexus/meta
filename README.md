# 🎲 Meta.Infinito.Nexus
[![GitHub Sponsors](https://img.shields.io/badge/Sponsor-GitHub%20Sponsors-blue?logo=github)](https://github.com/sponsors/kevinveenbirkenbach) [![Patreon](https://img.shields.io/badge/Support-Patreon-orange?logo=patreon)](https://www.patreon.com/c/kevinveenbirkenbach) [![Buy Me a Coffee](https://img.shields.io/badge/Buy%20me%20a%20Coffee-Funding-yellow?logo=buymeacoffee)](https://buymeacoffee.com/kevinveenbirkenbach) [![PayPal](https://img.shields.io/badge/Donate-PayPal-blue?logo=paypal)](https://s.veen.world/paypaldonate)

An interactive visualization of the [Infinito.Nexus](https://infinito.nexus) role universe, as a 3D graph and as three tables. The app scans the mounted `roles/` tree of the infinito repository directly: nginx serves the tree with a JSON autoindex, the browser parses every role's `meta/*.yml` and derives both the 3D graph and the 2D tables live. There is no generation step and no helper files.

## 🚀 Features

### 3D graph

- **3D force-directed graph** powered by [3d-force-graph](https://github.com/vasturiano/3d-force-graph)
- **Direct meta scan**: role list from the `/roles/` autoindex, all data from parsed `meta/main.yml` / `meta/services.yml`
- **Edge kinds**: dependencies, dependents, `run_after` ordering flow, Ansible role dependencies (`meta/main.yml`)
- **Global run-after flow** view showing how services execute after one another
- **Attribute filters**: author, lifecycle, deploy mode; details panel with every scanned attribute
- **Optional edges** (group-membership gated consumption) are shown in their own color with a `0..1` label

### Both modes

- **Six views** in the top bar: Cosmos, Bond, Ressources, Complexity, Timeline, Tests. Switching
  never hides the previous one; the active view lies over the idle one and only
  the front one takes the pointer.
- **Filter** (🔍) and **Design** (🎨) open the two side panels. The filter panel
  holds the data switches and the author, lifecycle and deploy-mode facets,
  which narrow the tables and the graph alike, plus the graph's own controls
  when the graph is up. The design panel sets the theme, the font size and
  family, whether role names read as text or as icons, and how far the idle
  view shows through the active one. The graph stands still behind a table
  until that is raised above its default, so the table gets the browser's time.
- **A bottom navigator** carries the loading status and the project credits.
  At its left edge a circle turns while the tab on screen waits for its data.
  On the **Actions** tab a filling slice shows how long until the runs of every
  ticked repository are asked for again, every 60 seconds by default and while
  the tab is visible. `?refresh=<seconds>` changes the interval and
  `?refresh=0` turns it off. A refresh that would leave 10 or fewer GitHub
  requests for the hour is skipped.

  A refresh asks each repository only for what changed: the runs created since
  the oldest run that was still going at the last answer, or since the newest
  run when none was. One request per repository still, but a far smaller
  answer, and it is kept out of the browser cache.

  Hovering the circle, or giving it focus, lists what the page loads: the
  start, every tab drawn, each GitHub request, each artifact download and the
  run's artifacts as a whole with how many are in. Each line says whether it
  is still going, done or failed, how long it took, and why it failed. A load
  that failed carries a button that runs it again, and the fresh attempt lands
  at the top. The history holds the last 400 loads, newest first, twenty to a
  page with **Newer** and **Older** below them; the page follows along while it
  is open. Requests and downloads are listed without turning the circle, which
  turns for the tab on screen only.

  Every popup on the page - this overview, a role or test card, an artifact
  viewer, a matrix panel - lingers half a second after the pointer leaves and
  then fades over another half, and carries the same minimize, maximize and
  close controls in its top right corner. A popup held open by one of those
  controls never fades.

  Right-clicking the circle, or Enter while it has focus, opens the reloads of
  the tab on screen. The **Actions** tab offers what changed or every run right
  now and the refresh interval; the other GitHub and mirror tabs offer to draw
  themselves again. Every tab can forget the cached GitHub answers or reload
  the page.
- **Every switch is in the URL.** View, start role, facets, edge kinds, the
  variant and symbol switches, theme, font size, font family, the
  transparency, and the branches and repositories ticked in the sources menu
  with the time window (`?refs=`, `?from=`, `?until=`) all round-trip through
  the query string, so a reload or a shared
  link reproduces the page exactly. Values left at their default are left out,
  so the plain URL stays clean.
- **Day/night** on Bootstrap 5.3's native `data-bs-theme`, set in the design
  panel. The system preference decides on first visit; an explicit choice is
  stored and wins until it is set back to "follow the system".
- **Variant awareness** (🧬) reads every role's `meta/variants.yml`. The tables
  gain one row per variant, and the 3D graph keeps only the dependencies a
  variant still enables. `bond` itself is constant across variants; what a
  variant changes is which bonds it deploys.
- **Symbols instead of names** (🔤 / 🔡) swaps every role name for its mark:
  the Simple Icons brand where the entity name matches one (81 of 266 roles),
  otherwise the Font Awesome class from `meta/info.yml`, otherwise a neutral
  circle.
- **Role cards** with description, weight, lifecycle, provides, modes,
  services, tags, author, license, homepage and the video playing inline where
  the URL names a single video or a playlist (37 of 62 do; a channel or a
  vendor's video index keeps the link). They replace the sidebar's old details
  panel.

  Hovering a role opens one, in the tables and on a graph node alike. Cards
  are independent: opening a second one never closes the first, each opens
  where its role is and stacks over whatever is already there, and each
  carries its own close button. A card fades in over 0.1s, lingers half a
  second after the pointer leaves and fades out over another half. Clicking a
  graph node pins its card to the node and it follows it until it is closed.

### Tests

One row per role, variant and test. The **Tests** menu holds the two suites a
role can ship, **Playwright** and **CLI**, the way **Roles** holds its views;
`?view=playwright` and `?view=cli` open them, and an older `?view=tests` link
opens Playwright. Below them the menu holds the repository's
[own suites](#the-repositorys-own-suites), which are files rather than roles.

**Playwright** answers which of a role's tests actually runs in which
`meta/variants.yml` variant, and which service flag decides it.

The chain the parser follows is the one the deploy follows:

- `templates/playwright.env.j2` declares `<NAME>_SERVICE_ENABLED`, mostly as
  `lookup('config', application_id, 'services.<key>.enabled')`
- `tests/e2e/playwright/**/*.spec.js` are the entry points, those in folders
  such as `addons/` included, because the deploy copies the whole directory
  into `tests/` and the config collects `**/*.@(spec|test).js`. Each entry
  pulls in its `require("./test-…")` siblings and what it requires from the
  folder above, which is where most roles keep their scenarios. A commit from
  before core moved its tests, or a fork that has not followed yet, still
  keeps them under `files/playwright/`, which is read when a role has nothing
  at the new place
- a test is gated by `skipUnlessServiceEnabled`, `safeSkipUnlessEnabled` or
  `requireService`, directly, through a function its suite declares or through a
  shared persona flow. The service name becomes an env key the same way
  `service-gating.js` derives it
- a test of an addon is gated by `skipUnlessAddonEnabled`, whose flags
  `lookup('addon_env_flags', application_id)` writes from `meta/addons/*.yml`.
  An `enabled` that looks up the config of its own role is followed to the value
  there. An addon that is on and names `bridges` also needs one of those
  partners in the deploy, so its tests read ❓
- `meta/variants.yml` pins either flag per variant

`isServiceEnabled`, `safeIsEnabled` and `isServiceDisabledReason` are listed
separately as branch gates: they change what a test does without skipping it.

A cell is one of three states, never two. `meta/services.yml` may leave a flag
as `{{ 'web-app-x' in group_names }}`, which only the deployed closure settles,
so those rows read ❓ rather than guessing. ⛔ is reserved for a flag a variant
pins off.

**CLI** is the other suite: at most one `tests/e2e/cli/test.sh` per role,
`files/test/test.sh` before the move. It has no counterpart to the service
gates, so a row is a whole run rather than a case and no service switches one
off. The columns show what a role does declare instead: the `cli.timeout` from
`meta/tests.yml`, the `*_ENABLED` keys of `templates/test.env.j2` and of the
shared templates it pulls in with `lookup('template', …)`, and the shared
harnesses under `roles/test-e2e-cli/files/shared` the script sources.

#### Actions run

The **Actions run** menu above the Playwright table lists the recent runs of
the root repository that deploy (📤 Push, 🔀 Pull Request, 🕹️ Manual). Clicking
a run in the **Actions** tab opens the Playwright table held against that run,
a fork's run included. The URL carries it as `?run=<id>`, or
`?run=<owner/name>@<id>` for a fork. The table then marks each line whose role
and variant uploaded a `playwright-<mode>-<role>-<variant>-…` artifact in that
run with ▶ and dims the rest.

Once a run is picked, the page fetches its artifacts through the server, three
at a time. Each cell of a line turns while that line's artifact is on its way,
then shows how the test did in the run: ✓ passed, ✗ failed, – skipped, · not in
the report, ! the artifact could not be read. Hovering a test shows, per deploy
mode and phase, the result, the failure message, and links to the video and
the HTML report. Both open in a popup on the page, the report in a sandboxed
frame; Escape or a click beside it closes it, and a click with a modifier key
opens a new tab instead.

An artifact never changes once uploaded, so the server keeps every one it
unpacked until 8 GiB are used and then drops the ones read longest ago. A
second look, a reload or another visitor costs no second download.
`MIG_ARTIFACT_BUDGET` moves that ceiling, `MIG_ARTIFACT_LIMIT` the 2 GiB a
single artifact may weigh; both count bytes. The room a download and its files
need is reserved in the same 8 GiB before they are written: older artifacts
leave for it, and what does not fit beside other downloads gets a 503. The
artifact fetched last stays, however large it is, until another one is fetched.

- The download needs `MIG_GITHUB_TOKEN`: GitHub hands an artifact only to a
  token, even for a public repository. Without one the card says so.
- `GET /git/artifact?id=&repo=` fetches the zip, unpacks it under
  `/artifacts/<id>/` and answers with the JUnit results of every report inside.
  It only takes `playwright-` artifacts up to `MIG_ARTIFACT_LIMIT`, of the root
  repository or a fork the mirror carries. A run that records video ships
  hundreds of megabytes, so the ceiling is a runaway guard, not a size policy;
  a download that hits it says so and offers to try again. The result files of
  one artifact may weigh 4 MiB, and it may hold 20,000 reports, videos, tests
  and attachments.
- Everything under `/artifacts/` is served with `Content-Security-Policy:
  sandbox allow-scripts`, so a report's script runs apart from the page and
  cannot read the token a visitor stored in the browser. A sandboxed page may
  not touch `localStorage`, which the Playwright report reads at start, so the
  server puts an in-memory stand-in at the top of each report's `index.html`
  when it unpacks it, or when it reads an artifact cached before.
- CI records videos only for failed tests, so a passing test shows none.
- A line is marked by its artifact's name. When one deploy tests several roles,
  the others' reports sit in that artifact too, but their lines stay unmarked.

#### CI coverage

The **CI snapshot** field above the Playwright table answers whether every
Playwright test still runs in CI, and **compared with** answers what a change
to the matrix costs. Both take a snapshot core writes; take one per checkout
with the same seed, for example the base branch and the pull request:

```bash
python -m cli.meta.ci.variant_split snapshot --seed 44360158737 --out base.json
```

The page cannot plan the sweep itself (see [Sort order](#sort-order)), so it
reads what the snapshot recorded: per sweep the head the runner budget
deploys, and per row its round, the roles it brings up and at which variant.
A row runs the specs of every role its round deploys, not only its own app,
because `test-e2e-playwright` tests `lookup('deployment').running`. A row
counts only when every sweep's head carries it, since one run plays one sweep.

With a snapshot loaded the table turns to one line per variant, and a **CI**
column counts the rows that deploy the role at that variant; hovering it, or a
test, names them with their modes. Each test gets one verdict across its
variants, because a spec run under another variant can skip a test:

- **runs in a CI row**: some CI variant runs it with every skip gate on
- **only behind a gate the deployed closure settles**: no CI variant settles
  it either way
- **no CI row runs it**, red: the role is planned, but no head row deploys
  it in a variant that runs the test
- **CI discovery leaves the role out**: no row at all, by lifecycle or mode,
  the same split `cli.meta.ci.playwright_coverage` makes
- **ran in the compared snapshot, runs less here**, red and framed: the note
  names every such test with its spec file

Cells of a variant no CI row deploys are dimmed. The gates come from the
served tree, so serve the snapshot's own checkout; the note names every role
whose variant count differs from a loaded snapshot's, where the numbers may not
line up.

#### The repository's own suites

Below Playwright and CLI the **Tests** menu holds the suites `make test` fans
out over, one view each: **Unit**, **Integration**, **External**, **Lint**,
**Performance** and **Regression**. They are read from the repository's
`tests/` tree, which the container mounts at `/infinito_tests/`
(`INFINITO_TESTS_DIR`); with the time window in the past it is that tree as the
chosen commit holds it, like the roles. Without the mount the view says so rather
than showing an empty table.

Each row is one test file: its folder, its name, its language and how many
cases it declares. The count is what the runner discovers, so `def test_…`
for Python, `test(…)`/`it(…)` for JavaScript, `function test…` for PHPUnit and
`def test_…` for Ruby. The files are read a few at a time after the table is
already on screen, so each count turns until its file is in. Clicking a row
lists the case names.

With an [Actions run](#actions-run) picked, a **run** column marks every file
that run reported on, worst level first, and the hover text carries the
messages. The marks are the same annotations the [Warnings](#warnings) view
gathers, so picking a run once serves both.

#### Gate filter

Also under **Order** in the filter panel, `?gate=` in the URL. It narrows the
table to one of the four marks:

- ✅ **runs**, every skip gate is on
- ⛔ **never, in no variant**: the gate is off in *every* variant of the role, so
  the test cannot run at all
- ➖ **not in this variant**: off here, but the same test runs in another variant
- ❓ **always maybe, never certain**: no variant settles the gate, so nothing in
  the repository can say whether the test runs
- ❔ **maybe in this variant**: open here, settled in another variant

Both pairs split the same way, and both splits are worth having. A test skipped
in one variant is the design working, that is what a variant is for; a test
skipped in every variant is a test nothing ever proves. Likewise a gate left open
in one variant is normal, while one no variant ever closes means the matrix can
never tell you whether that test ran.

The two splits fall out very differently. Skips are almost all local, 127 rows
against 2 — the two being `web-app-joomla`'s LDAP scenario, whose
`meta/services.yml` pins `ldap.enabled: false` and whose variants never override
it. Uncertainty is the other way round, 106 rows always open against 10 local
ones, because those gates read role variables such as `CHECKMK_SSO_ENABLED` or
the `mcp.enabled` topic, none of which live in a variant.

Whether a test can run at all, or can ever be known to run, is a property of the
whole role, so the view decides it only after every variant's rows exist; the
parser itself answers per variant and stays unaware of both distinctions.

The note keeps counting all rows and adds how many the filter left, so the totals
stay comparable across settings. CLI rows are all ✅, so the other three empty
that table, which is the honest answer rather than a bug.

#### Sort order

The selector sits in the filter panel under **Order**. Two orders, and `?sort=`
carries the choice:

- **role name ▲**, the default
- **CI chunk order**, the order a sweep deploys the rows in, with the chunk each
  one lands in

The CI order is read from `meta/ci-order.json`, which the core checkout writes
with `make ci-order`. It is not recomputed here, because it cannot be: the last
key of `INFINITO_DISCOVERY_SORT` is drawn per invocation unless
`INFINITO_DISCOVERY_SEED` is set, `covered_by` comes out of a greedy set-cover
pass that runs after the sort, and the candidate list is filtered on columns
(`test_compose` and its siblings) that live outside `meta/`. `cli/meta/ci/query.py`
says as much: every human-facing view of that list goes through the CLI rather
than re-deriving the sort, or it shows an order no run will ever take.

The note under the table carries the snapshot's timestamp and commit, so a stale
artefact is visible rather than silently wrong. Without the file the view still
works and the CI option says what to run. Rows the sweep does not plan keep name
order behind the planned ones; they still have tests.

### Items

The **Items** menu holds what is open rather than what ran: **PR**, **Todos**
and **Updates**. `?view=pulls`, `?view=todos` and `?view=updates` open them.

#### Todos

Every `TODO`, `FIXME`, `XXX` and `HACK` the code carries, plus every line of
every `TODO.md`, in one table. The browser cannot walk a repository file by
file, so the mirror answers `GET /git/todos?ref=`, which is one `git grep` over
the ref and one over its note files, once a single fetch has brought the files
the mirror still lacks; a line that both name is listed once. Like
`GET /git/checkout`, it reads the branches and tags of the root only, never a
fork's files. Each row links to that line of the file on GitHub, and the marker
menu and the search narrow them.

#### Updates

Every image the roles pin in `meta/services.yml`, against the newest tag its
registry lists. The browser may not ask a registry directly, so the mirror
answers `GET /git/updates?fresh=`: it reads the pins of the root's `HEAD`, asks
Docker Hub or ghcr, and keeps the answer for six hours; the reload menu asks
again once it is ten minutes old. Whoever asks while another visitor's check
runs gets the kept answer with `running` set, and the page asks every five
seconds until the new one is there. Each row names the role, the service, the
image, the pinned tag and the newest one, and links to the open pull request
whose title names that image.

A tag counts as newer only when it has the pin's own shape: the same optional
`v`, the same number of components, the same suffix. `34-fpm-alpine` is
measured against `35-fpm-alpine`, never against `36-fpm` or `35-apache`, and
`17-3.5` never against `18-3.6`, so the table proposes no jump across flavours
and a bump between them stays a human decision. Four states follow from that:

- **behind**: the registry lists a newer tag of that shape.
- **current**: it does not.
- **unpinned**: the pin is `latest` or another word, so nothing can be
  compared.
- **unknown**: the image sits on a registry this does not read, such as a
  private one, or the call failed; the row keeps the reason.

Only the newest hundred tags of a repository are read, so a line that has not
been published in a while can stay on **current** although a newer tag of its
shape exists further back.

### Timeline

The only view that leaves the mounted `roles/` tree: it reads the GitHub API
directly from the browser and draws the repository and its forks as lines on
one time axis. Clicking a repository's name opens its branches as rows directly
beneath it, each carrying the commits its trunk lacks; a fork that is forked
again brings its own forks along. The design panel switches the commit lanes,
on by default, and the version tags.

Versions come from `/tags`, not `/releases`. `infinito-nexus/core` carries 68
tags and zero releases, and `/releases/latest` answers 404 there, so a releases
call per repository would spend quota on an empty list.

The rate limit shapes the whole design. Unauthenticated GitHub allows **60
requests per hour per IP**, so:

- opening the view costs 2 requests, the repository and its fork list
- the commit lanes cost 1 request per repository, walked one at a time and
  stopped at the first refusal
- opening a repository costs 1 request for its branch list and 1 per branch
  besides the default one, plus 1 for its fork list when it is forked again; a
  repository served by the git mirror costs nothing for its branches
- answers are cached in the browser for an hour, and a reload spends nothing.
  A conditional `If-None-Match` request would not help: it answers 304 and
  still costs one unauthenticated unit, so the cache skips the request instead
  of revalidating it
- the panel shows how much quota is left, read from the response headers
  GitHub exposes to scripts
- a personal token, read-only and public scope, raises the limit to 5000 per
  hour

The root is `infinito-nexus/core` and `?repo=owner/name` points the view at
another network.

#### The token

Two ways in, and the deployment decides which one the visitor gets.

**The server holds it.** Put it in `.env`:

```
MIG_GITHUB_TOKEN=github_pat_...
```

The container writes an nginx snippet at start that adds the `Authorization`
header to a `/gh/` proxy, and serves `/gh-config.json` saying the proxy is
live. The browser then talks to `/gh/` instead of `api.github.com` and never
sees the token. The token field disappears from the filter panel, replaced by
a note that the server supplies one, and a token a visitor had stored is
dropped. Every visitor shares the one 5000 per hour budget.

The proxy only forwards what the page actually calls: `/repos/owner/name` and
its `/forks`, `/branches`, `/tags`, `/commits`, `/pulls`, `/actions/runs`,
`/actions/runs/<id>/artifacts`, `/actions/runs/<id>/jobs`,
`/check-runs/<id>/annotations` and `/security-advisories`, plus the alert paths
of the [Alerts](#alerts) view
when `MIG_GITHUB_ALERTS=true`. Anything else answers 404, so the token cannot
be borrowed for the rest of the API. Only the page itself may read the answers:
the proxy drops GitHub's permission for other origins.

**The visitor holds it.** With `MIG_GITHUB_TOKEN` empty the browser calls
`api.github.com` directly and the filter panel offers a token field. That token
stays in the visitor's browser and never travels in the URL, so a shared link
carries the view but not the credential.

Direct calls need `https://api.github.com` in the `connect-src` of the
deployment's content security policy; without it the browser blocks every call
and only this view goes dark. A server token removes that requirement, because
then every call is same origin.

### Actions

The **Actions** tab lists the workflow runs of every repository ticked in the
sources menu, newest first, up to 100 per repository. Each row gives the start
and end in the viewer's time zone, or `running`, and how long the run took as
`h:mm:ss`, so far for one still going; the note names the longest run shown.
The time window's left
handle narrows them; its right handle at the far right means up to now, since
the git mirror behind the window is fetched at start and lags behind GitHub.

The filter bar above the table narrows the rows without asking GitHub again:
a search over the run's title, workflow, branch, event and number, and one menu
each for result, event, workflow, branch and repository, filled with the
values the window holds and how often each occurs. Every filter is in the URL
as `?search=`, `?result=`, `?event=`, `?workflow=`, `?branch=` and
`?repository=`.

A list the browser cache answers is shown at once and then caught up with what
changed since. Clicking a run opens its [Actions run](#actions-run) in the
Playwright table, and the **open** column of each row jumps into the views that
draw a run: 🎭 the Playwright table, 🧪 the repository's
[own suites](#the-repositorys-own-suites) and ⚠️ the [Warnings](#warnings) of
that run. Whichever is opened, the run is picked first, so the others hold it
too.

### Security

The **Security** menu holds three views of what the repositories owe their own
policy, each named after what it reads: **GitHub Alerts**, **CI Warnings** and
**CSP**. `?view=security`, `?view=warnings` and `?view=csp` open them. The first
two are one word apart in English and the same word in half the languages the
app speaks, so each carries its source.

#### Warnings

The **Warnings** view gathers what every job of a run reported with
`::error::`, `::warning::` and `::notice::`, across all of its jobs, worst
first. It reads the newest run of every ticked branch on its own, and the
picked run (`?run=`) beside them; one line per run says how many of its jobs
are in.

GitHub keeps these annotations on the check run behind each job, one request
per job, and a deploy run has over a hundred jobs. So the jobs that are not
green are asked for first and the green ones follow on their own, three at a
time, while the table fills. Once 20 requests are left in the hour the rest
stay unread, so the other views keep a budget; the run's line then says how
few of its jobs are in. Each row names the level, the repository, the run,
the job, the file and line, the title and the message; the job links to its log
and the file to that line of the run's own commit on GitHub.

The filter bar narrows by level, job and repository, plus a search over title,
message, file and job. Its keys carry a `warn` prefix in the URL (`?warn=`,
`?warnlevel=`, `?warnjob=`, `?warnrepo=`), so they never collide with the
[Actions](#actions) filters.

#### Alerts

The **Alerts** view lists the findings of every repository ticked in the
sources menu in one table, worst first. Above it one row per repository counts
the findings per source and links to that source's page on GitHub.

| Source | Asked for | Who can read it |
|---|---|---|
| Advisories | `/security-advisories?state=published` | anyone, no token needed |
| Dependabot | `/dependabot/alerts?state=open` | a token with read permission for Dependabot alerts |
| Code scanning | `/code-scanning/alerts?state=open` | a token with read permission for code scanning alerts |
| Secret scanning | `/secret-scanning/alerts?state=open&hide_secret=true` | a token with read permission for secret scanning alerts |

A cell reads `no access` when there is no token, the token lacks that
permission, or the feature is off for the repository. Secret scanning always
sends `hide_secret=true`, so a secret's value never reaches the page. The
findings are the current state, so the time window does not narrow them; each
source lists its first 100.

Behind a server token the proxy forwards only the advisories, and the alert
cells read `withheld`. To forward the alerts as well, set in `.env`:

```
MIG_GITHUB_ALERTS=true
```

Only the exact value `true` turns it on. Every visitor of the instance then
sees the alerts the server token can read, so set it only on an instance no one
else reaches. The proxy sends each of these paths with the query shown above
and drops the visitor's own.

#### CSP

The **CSP** view answers what the repositories allow themselves, read from
`roles/<role>/meta/csp.yml` rather than from a running deployment, so it needs
no token and no request. One row per exception, worst first: a flag the file
turns on (`unsafe-eval` before `unsafe-inline`, and any other token a role
writes after them), then the whitelisted sources by how far they open the
policy - a wildcard, then a scheme like `data:` or `blob:`, then a named host.

Each row names the role, the directive the exception belongs to and, for a
flag, the reason its `# nocheck:` marker states, which the YAML parser drops
and the view reads from the file as written. The search and the kind menu
narrow the table.

### 2D tables

The tables the infinito `meta` CLI prints, recomputed in the browser from the
same scanned metadata. Read only: writing a bond back into a role stays with
the `bond` CLI, which ships its own editable server.

- **Bond matrix** (`cli.meta.roles.applications.bond`): one cell per role pair,
  row to column above column to row. A bond of `0` is the page, `1` its
  opposite, so the ink follows the theme. Hovering crosses the pair in yellow,
  a click locks the cross in violet until the next click on it
- **Ressources** (`cli.meta.roles.applications.ressources`): the compose
  footprint per role with its shared dependencies resolved recursively
- **Complexity** (`cli.meta.roles.applications.complexity`): the embedded and
  consuming closures per role and their weight

Two columns of the CLI output are not reachable from a browser and are left
out: `ressources` reads the heaviest `meta/variants.yml` variant where the 2D
mode reads the base config, and `complexity` drops the CI columns (`compose`,
`swarm`, `host`, `stack`, `test_*`, `variants`, `in_main`), which need the git
history, `default.env` and each role's `templates/` directory.

## 🌐 Languages

The interface speaks all 184 ISO 639-1 languages. It picks the first language
the browser prefers that has a catalogue and falls back to English; the
**Language** menu in the design panel overrides that and remembers the choice
in this browser. Right-to-left languages turn the page and load Bootstrap's RTL
stylesheet.

Meta uses the translation stack of
[Infinito.Nexus core](https://github.com/infinito-nexus/core) as the gettext
domain `meta`:

- `locale/meta.yml` is the English source, one key per text. A message that
  depends on a count has one key per CLDR plural category, `name#zero` to
  `name#other`.
- `locale/<code>/LC_MESSAGES/meta.po` holds each language's translations.
  Core's tools write these files; Avestan (`ae`), which core does not list,
  keeps its own catalog that they leave alone.
- `src/locales/<code>.json` is what the browser loads, built from the two by
  `make catalogs`; an entry a catalog lacks falls back to English.
  `src/locales/index.json` lists every language with its own name and, for
  right-to-left scripts, `"dir": "rtl"`.
- In code a text is `t('key', { placeholder })` from `src/i18n.js`; in
  `index.html` it is a `data-i18n`, `data-i18n-title` or `data-i18n-placeholder`
  attribute.

To add or change a text, edit `locale/meta.yml`, then merge it into every
catalog and rebuild the JSON with a core checkout:

```bash
make i18n-extract CORE=../infinito-nexus-core
```

Core's `make i18n-translate root=<this checkout> domain=meta` fills the new
entries through the shared translation gateway.

`make lint` fails on a key the code asks for that `en.json` lacks, on one
nothing uses, and on JSON that differs from what `make catalogs` builds;
`tests/playwright/i18n.spec.js` fails on a catalogue missing a key, a
placeholder or a plural form, and renders the page in every language.

## ⚙️ Run

The compose stack mounts the infinito repository's `roles/` and `meta/`
directories read-only. With `infinito-nexus-core` checked out next to this
repository:

```bash
make up          # http://127.0.0.1:8000
```

The libraries the page loads are pinned in `package.json`. `make up` and the
test targets first run `make vendor`, which installs them and copies the files
the page needs into `src/vendor/` (gitignored), so the host needs Node.js and
npm. The image build does the same in its own Node stage. To move a library to
a new version, change its pin in `package.json` and run `make vendor`.

The first run copies `default.env` to `.env` (gitignored). Change the port
or the checkout there:

```bash
# .env
MIG_PORT=8207
INFINITO_ROLES_DIR=/path/to/infinito-nexus-core/roles
INFINITO_META_DIR=/path/to/infinito-nexus-core/meta
INFINITO_TESTS_DIR=/path/to/infinito-nexus-core/tests
MIG_GITHUB_TOKEN=
MIG_GITHUB_ALERTS=false
MIG_GIT_ROOT=infinito-nexus/core
MIG_GIT_FORKS=auto
MIG_GIT_HOME=/var/lib/mig
MIG_MTU=1500
```

The container listens on port 80 over IPv4, and over IPv6 where its kernel
offers it.

`INFINITO_META_DIR` points at the repository-root `meta/` holding
`categories.yml`. The 2D tables resolve a service key to its providing role
through the category prefixes in that file, so an `.env` predating the 2D mode
has to gain the line before `make up` starts.

`INFINITO_TESTS_DIR` points at the repository-root `tests/`, which the
[suite views](#the-repositorys-own-suites) read. It is defaulted rather than
required, so an `.env` predating it still starts; those views then say the
tree is not served.

`MIG_GIT_ROOT` is the repository the local mirror clones, `MIG_GIT_FORKS` is
`auto`, `off` or a space separated `owner/name` list, and `MIG_GIT_HOME` is
where the mirror lives inside the container. Each start drops the forks the
setting no longer names, for `auto` once GitHub has listed them; when it lists
none, the known ones stay. An `.env` without these three lines stops `make up`;
copy them from `default.env`. The mirror fetches the root, then forks for
`MIG_GIT_REFRESH` seconds, 900 unless the container sets it, and pauses for as
long again. Each round starts with the fork that waited longest, so a
long-running container keeps following all of them.

The mirror, the checkouts and the artifacts are written by the user `mig`, never
by root; a volume of an older version is handed over to it at the start.
`MIG_ARTIFACT_GROUP` names the group that may read the unpacked artifacts. The
users `mig` and `nginx` both have to be in it, and in this image they share the
group `nginx` alone, which is the default: with any other one the start stops
and names the user that is missing.

Forks and visitors share one server, so the mirror keeps limits. A fork gets
two minutes per fetch and lists its 500 newest refs. One that added more than
1 GiB since the container started is not fetched again, and no fork is while the
mirror holds more than 8 GiB; a branch counts 4 KiB, and so does each folder its
name needs. Each `/git/` route works for four visitors at a time, `/log` for two
and `/updates` for one. Up to 20 requests per route are inside at once, the
waiting ones included; the next one gets a 503 right away, whoever finds no free
place within two minutes gets one too, and who has left waits no longer. `/log`
answers with up to 8 MiB of commits and refuses a longer list. An artifact or a
list of updates that already lies on the disk is given at once. `/checkout`
needs one place to find the commit and, only when its files are not on the disk
yet, one of four others to write them, with up to two minutes of waiting for
each. Of a revision only `roles/`, `meta/` and `tests/` are written. One
somebody asked for within the last half hour stays on disk, up to twenty times
`MIG_GIT_KEEP` of them; past that the one written longest ago leaves for a new
one. The newest one of the root's default branch and those written within the
last minute never do; while there are only such, a new one gets a 503.

`MIG_MTU` is the link MTU of the compose network. A compose network takes
1500 whatever the host runs at, so on a host behind a tunnel or a VPN the
handshake to GitHub succeeds and the first full-size packet of the mirror
clone is dropped: the clone stalls at a few kilobytes and every `/git/` route
answers 502. Creating `.env` probes the value, and `make mtu` writes it again
after the link changes:

```bash
make mtu         # mig: compose network MTU 1400, from automtu
make rebuild     # the network is created with the new MTU
```

The probe asks [automtu](https://pypi.org/project/automtu/), which
`requirements.txt` pins and `make install-python` installs; it is reached as a
command or as `python3 -m automtu`, so a virtualenv holding the package works
without it being on `PATH`. Without the package the probe falls back to the
host's own docker bridge and then to 1500. Changing the value needs `make
rebuild`, not `make up`: docker fixes a network's MTU when it creates it.

Every reload reflects the current on-disk state of the roles tree.

## 📦 Image

[docker-publish.yml](.github/workflows/docker-publish.yml) publishes the
image to `ghcr.io/<owner>/<repository>` for amd64 and arm64. One build carries
every tag below, all on one digest:

```text
ghcr.io/<owner>/<repository>:latest                       # always the newest build
ghcr.io/<owner>/<repository>:<major>                      # moves with every build of the major
ghcr.io/<owner>/<repository>:<major>.<minor>[.<patch>]    # same, one level narrower
ghcr.io/<owner>/<repository>:<release>.<unix-ts>          # one build, never moves
```

`<release>` is the newest `vX.Y.Z` tag reachable from the built commit,
without the `v`; `<unix-ts>` is the build time, so `2.0.4.1767225600` is a
full version an updater can order and pin. A tag push publishes its release.
The weekly run, Sunday 03:17 UTC, rebuilds the newest release on `main`
against the current `nginx:alpine`, so a security update reaches whoever
pinned the major, the minor, the release or follows `latest`.

A rebuild whose runtime image equals the published `latest`, with its release
tag already out, pushes nothing: a new timestamp tag would make every pin bump
for no change. Equal means the same installed apk packages and the same
checksum for every file the image serves or configures nginx with; a manifest
digest changes on every rebuild and cannot tell. After a push,
[publish.sh](scripts/publish.sh) checks that `latest` and every release prefix
point at the same image.

## 🧪 Tests

Every suite below, in one target, which is what CI runs:

```bash
make test
```

Playwright drives the real app headless (boot, heaviest-role start, graph
render, facet population, auto-iteration):

```bash
make test-browser
```

The folder layout, the types of `src/` and the page's own invariants are
checked without a browser:

```bash
make lint
```

The server code under `mig/` has unit tests of its own, the artifact download
included, with GitHub replaced by fakes:

```bash
make test-server
```

HTTP smoke against the container image:

```bash
make e2e
```

The GitHub proxy the server token builds is checked against the built image,
with a token and without one, and its routes are probed:

```bash
make nginx-verify
make nginx-probe
```

`make help` lists the rest.

## 📜 License

This repository is split-licensed:

- **The code of this repository** (the graph, `mig/`, `scripts/`, `tests/`) is
  licensed under the [MIT License](LICENSE).
- **Infinito.Nexus itself** is not covered by that grant. The roles, metadata,
  tests and other content of [infinito-nexus/core](https://github.com/infinito-nexus/core)
  that this application reads and displays remain under the
  [Infinito.Nexus Community License (Non-Commercial)](https://github.com/infinito-nexus/core/blob/main/LICENSE.md).
  Using this graph does not grant any right to use Infinito.Nexus beyond that license.

See the footer links in the app for author and project references.
