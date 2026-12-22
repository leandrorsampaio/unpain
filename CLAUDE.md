# UnPAIN — agent guide

**Read [PROJECT.md](PROJECT.md) first** — it is the project entry point (users, goals,
domain decisions, current state, working agreements). This file covers the technical layer.

Household expense accountability for a two-person household (Germany, EUR/BRL/USD). Full design
in [PLAN.md](PLAN.md). Everything user-facing is in **English**.

## Architecture in one paragraph

`inbox/` files → `pipeline/ingest.py` (format detection via `pipeline/formats/*.json`, content-hash
dedupe, ECB FX conversion) → JSONL store in `data/<year>/transactions/` → `pipeline/transfers.py`
marks internal transfers (configured markers / conservative pair-match, each pair recording its
`transfer_partner` and awaiting confirmation in the review queue) → categorization is **derived on read**
in `pipeline/rules_engine.py`: decision (`data/<year>/decisions.json`) > merchant rule
(`rules/merchant-rules.json`) > needs_review. All math (`pipeline/settle.py`) recomputes from the
effective view; nothing derived is stored. UI: FastAPI (`app/server.py`) + vanilla JS
(`app/static/`), **Material Design 3**: vendored `@material/web` components + generated M3 tokens
(light+dark) — rebuild with `cd app/vendor-build && node scripts/build-theme.mjs` (seed color there).
Chart colors are CVD-validated per mode: light #005bc0/#e37400, dark #3987e5/#c98500 (`--chart-1/2`
in app.css). Fully offline: fonts/components vendored in `app/static/vendor/`.
**i18n**: natural-key translation via the global `T('English source', {vars})` (engine in
`app/static/i18n.js`; German map in `app/static/i18n/de.js`, which self-registers). English needs no
dictionary — a missing key falls back to the English source. UI language lives in `config.json`
(`"language"`, default `en`), is exposed by `/api/meta`, and is chosen in the Settings tab (mirrored to
`localStorage` for flash-free boot). Add a language = ship `i18n/<code>.js` + one line in `I18N.names` +
add the code to `SUPPORTED_LANGUAGES` in `server.py`. Static chrome (index.html) uses `data-i18n[-title|-label|-aria]`
attributes, retranslated by `translateChrome()`.
**Overview** (`pipeline/overview.py` → `/api/overview?scope=`) is the landing page (`state.tab`
defaults to `overview`; reachable from the home icon beside the year selector, not from the tab row,
because it is the one page the year selector does not apply to). It is `settle.year_summary` per year
added up — four figures, net worth over every month, income vs expenses by month, and where the money
goes (by main category, and by subcategory with the tail past the top 15 collapsed into one `Other`). Two windows meet on it and are not the same: the ledger starts at the first transaction, liquid
net worth at the first recorded balance, so each is labelled with its own span. Its charts are the
Dashboard's charts: `chartCard`, `moneyTiles`, `drawCategoryPie`, `drawIncomeExpenseLine` and
`netWorthCardHtml`/`fillNetWorthCard` are module-level in `app.js` and take their window as an
argument — a chart shown on both pages lives there or the two will drift apart.
**Settings** is a left-rail of sub-pages (`SETTINGS_AREAS`: Household · Accounts · Balances · Preferences ·
Accounting · Data · Security) rendered by `fillSettingsArea()`; state lives in `state.settingsArea`.
**Balances** (`pipeline/balances.py` → `/api/balances?year=`) is the year grid of recorded balances:
months down, accounts across, one cell per account-month holding either a **recorded** balance (an anchor
from a bank statement, carrying the reconciliation verdict of the span that ends at it) or a **derived**
one (what the ledger computes from the last recorded balance). The two must never blur — there is
deliberately no control that adopts a derived figure as recorded, because that would turn every cell green
while proving nothing. A cell owns a calendar month and shows an anchor dated inside it even when that
date is not the month end. The opening column is the previous December: a year opens where the last one
closed, one number, not two. Writing goes through the existing `/api/anchor` (`replace: true` to correct a
figure) and `/api/anchor-delete`, from a per-account-year dialog, because a statement covers one account
for one year. Accounts moved here from a
top-level tab; backup download + data health check moved here from the app bar (Data area). The config
knobs **autosave** — every field is debounced ~400ms into `commitSettingsSave()` (optimistic, latest-wins
via `state.settingsSaveSeq`, plain `fetch` so failures land in the `#save-status` flag instead of a dialog),
built from the `state.settingsCfg` source-of-truth. There is no Save button. Account row CRUD keeps its own
add/save/delete buttons.
**AI assistant** (guide: `docs/AI-ASSISTANT.md`): an AI app starts `unpain_mcp.py`, a separate process that
speaks MCP over stdio (`pipeline/mcp_server.py`, hand-written, both the 2026-07-28 stateless protocol and the
older `initialize` one) and offers the tools in `pipeline/assistant.py`. Access is `config.json` →
`assistant.access` (`off` default / `totals` / `full`), read on every call. Its only write is a file in
`suggestions/` (`pipeline/proposals.py`), one per suggestion, named by a hash of its content. A person answers
on the Review page (`/api/suggestion-approve|reject`), and approval runs the ordinary decision and rule
handlers. `pipeline/assistant_setup.py` writes the text people paste; the installed app ships the same server
as a second executable, `unpain-mcp`, that `launcher.main()` recognizes by its name.
**Desktop app** (`desktop/`): `launcher.py` is the installed app's entry point. It sets `FA_ROOT` (default
`~/UnPAIN`: home, not Documents, which iCloud/OneDrive may sync) and `UNPAIN_ALLOWED_HOSTS` **before**
importing `app.server`, runs uvicorn in a thread on a pre-bound `127.0.0.1` socket (8765..8784, then any),
and keeps the main thread for a small Tk window (Quit / Show data folder; strings in `STRINGS_DE`,
following `config.json` language). One launcher per data folder (`InstanceLock`, OS file lock in the temp
dir); a second launch opens the browser on the running one. `UNPAIN_ALLOWED_HOSTS` switches on the
`local_only` middleware in `server.py` (outermost: foreign `Host` → 403; `Sec-Fetch-Site: cross-site|same-site`
on `/api/` or `/receipts/` → 403 for every method, since `/api/backup` and the exports are GETs that write;
non-GET with a foreign `Origin` → 403);
unset (start.sh, tests) it does nothing. `build.py` runs PyInstaller (`unpain.spec`), then the built app's
`--self-test` (which also proves TLS roots: the frozen app sets `SSL_CERT_FILE` to the bundled `certifi`), then packages (dmg / Inno Setup `windows/unpain.iss` / deb + tar.gz). **Any new
non-Python file that code reads relative to its own location** (like `app/static`, `examples/`,
`pipeline/formats`, `scripts/*/extractor.json`) must be added to `datas` in `unpain.spec` and, ideally, to
the self-test. A missing data file builds fine and fails later, on a user's machine.
Installer **file names carry no version** (`UnPAIN-macos-arm64.dmg`, `UnPAIN-windows-x64-setup.exe`, …):
the website's Download section (`docs/index.html`) links to `releases/latest/download/<name>`, so renaming
one in `build.py` breaks a download button. Those links only resolve once a release is *published*.

## Commands

- **Where the data is**: this folder, unless `.data-folder` (gitignored) names another. The launchers read
  it; for anything run by hand, set it first: `export FA_ROOT="$(cat .data-folder)"`. If you do not, the
  commands below see an empty household. Do not export it for tests, which make their own sandbox.
- Run server: `.venv/bin/uvicorn app.server:app --port 8765`
- CLI: `.venv/bin/python -m pipeline.cli ingest|status|summary|settle|tax|fx-update`
- Read-only data audit: `.venv/bin/python -m pipeline.cli doctor [year]`
- Check an exported workbook against the store: `.venv/bin/python -m pipeline.cli export-verify <file>`
- Watch already-closed months: `.venv/bin/python -m pipeline.cli close-baseline [year]`
- Desktop app: `python desktop/build.py` (needs a Python with tkinter + `desktop/requirements-build.txt`;
  CI: `.github/workflows/desktop.yml`). Run the launcher from source: `python desktop/launcher.py`.
- Tests: `./run-tests.sh` (all) / `./run-tests.sh --fast` (skip browser smoke only).
  The repository pre-commit hook chooses the full suite for UI changes and fast otherwise.
  GitHub Actions CI enforces the complete test suite, including the `tests/test_oracle.py` math invariant checker over 5 years of synthetic fixture data, on all branches.

## Invariants — do not break

- LLMs never write to `data/` directly; LLM extraction goes through `inbox/` CSVs and the
  reconciliation gate (see `skills/extract-statement/`). **The gate is `pipeline/extraction.py`, not
  the producer's word for it**: `admit()` re-runs `opening + sum(rows) == closing` in integer cents
  over the file about to be imported, and holds the report to its own claims about that file. Every
  `scripts/*` PDF extractor passes through it; the skill's `*.extracted.csv` may only be ingested with
  its `*.extracted.report.json`. An extractor returning `status: "ok"` proves nothing on its own.
- **An assistant suggests; a person decides.** No tool in `pipeline/assistant.py` may write anywhere but
  `suggestions/`, nothing computes from that folder, and every result leaves through `scrub()`. A suggestion
  is a strip on an ordinary Review group: its rows are `proposals.effect()`, computed from the ledger, never the
  assistant's words, and their `seen` marks go back with the click, so an answer is about what was shown. The
  person may change every field first: only the differences are sent (`edits`), and `proposals.edited()` checks them
  with the code that checked the suggestion. Each merchant is answered alone (`proposals.part`); the rest goes on
  waiting. What somebody booked since the suggestion was made (`before`) is no longer part of it. A new tool declares its access
  level in `TOOLS`: anything that names a merchant or a transaction is `full`.
- What a decision or a rule may contain is defined once, in `pipeline/choices.py`, for the endpoints and for
  suggestions.
- Money comparisons use `util.cents()`, never float equality. German CSVs use comma decimals.
  **`pipeline/money.py` is the only place a number becomes an amount** — `util.cents()` delegates to
  it. Money is integer cents while it is being calculated; floats exist at two boundaries only
  (reading a bank file, writing an API response). Never sum floats and round afterwards. Ratios,
  percentages and FX rates are not money and stay exact. The rounding policy is banker's (half to
  even), named and versioned in that module: changing it moves historical figures and is a migration
  with a before/after report, not a refactor.
  **Settlement is integer cents end to end** and splits by largest remainder (`settle.allocate_cents`):
  rounding each person's share on its own creates and destroys cents, so `sum(paid)`,
  `sum(fair_share)` and `sum(balances)` are asserted against the shared total before returning. A
  ratio is a fraction in `[0, 1]` — a negative salary total produces no ratio at all, only the
  reference ratio and a `ratio_problem` the Settlement page shows.
- A parsed amount that is not finite, and a date outside `util.MIN_YEAR..MAX_YEAR`, refuse the whole
  file. A dated row whose amount cell is written but unreadable refuses it too — skipping it left a
  statement that still looked complete. An *empty* amount cell is an informational row and is skipped.
- Mutating requests are serialized by one middleware (`serialize_writes`); reads stay parallel.
  Almost every endpoint is read-modify-write over a whole document, so two tabs would otherwise
  discard each other's work. `write_json` publishes through a unique temp file + fsync + replace, and
  refuses NaN/Infinity.
- Any icon a person can write (category, partner, shared, app bar) is a Material Symbol name,
  validated by `util.ICON_NAME` on the way in and `safeIcon()` on the way out. Category *names* are
  free text and must be `esc()`-d at every HTML sink — `catName()` deliberately returns them raw
  because chart labels are drawn to a canvas. `tests/test_escaping_ui.js` guards both.
- Transaction ids are content hashes + occurrence suffix; re-ingesting a file must be a no-op.
- `sharing: out-of-scope` and `kind: internal-transfer` are invisible to ALL math.
- Detected transfers are never silently final. Each pair stores `transfer_partner`, appears in the
  review queue via `/api/transfers` until a human confirms or rejects it, and both legs move together
  (`/api/transfer-confirm`). A mark whose partner is released is an orphan: `transfers.mark_internal`
  drops it and `doctor` reports `orphan-transfer-mark`. A verdict that changes no total is allowed in a
  closed month (confirming what is already excluded); one that puts money back is not.
- **A transfer pass judges only pairs it can see whole.** `mark_internal(year)` rewrites `year` ± 1 and
  reads ± 2 (`far`), because a row in an edge year may be paired one year further out.
- **Showing a rate and storing one are different questions.** Imports use `fx.rate_details` and fail
  without the right rate; `fx.display_rate` may fall back to the newest cached one, flagged `stale`,
  and nothing it returns may be written to `data/`.
- Sums made in the browser go through `countedTotals()` / `countedLines()` in `app.js`, the page-side
  twin of `settle.entries()`. A parent's `amount_eur` is not what a split contributes.
- Any check on what the totals contain must read the **effective** view, not `decisions.json` — a
  merchant rule sets category and sharing too, and a decisions-only check is blind to it.
- Settlement ratio: only subcategories with `ratio_income: true` (currently salary), owner
  `couple` counts half to each. Monthly = estimate; annual = binding.
- Closed months (`data/<year>/months.json`) reject decisions (HTTP 409). That lock covers
  decisions and nothing else — a merchant rule, transfer detection and a re-ingest all rewrite a
  closed month freely, and a ratio override moves settlement without touching a transaction at all
  (that endpoint now respects the lock). So closing records the month's totals, **the settlement it
  produces, and a digest of every effective money line** (`pipeline/closings.py` →
  `data/<year>/closings.json`); closing a whole year also records the binding annual settlement under
  `annual`. Totals alone are not enough — sharing, payer, income owner and ratio all move who owes
  whom while income/expenses/count sit still. `doctor` reports `closed-month-drift` when any of it
  moves, `closed-month-stale-baseline` for snapshots predating the settlement fields.
  It reports rather than prevents: a change to a closed month is often a correction, and refusing
  those would preserve a known error. Reopening drops the baseline; `cli close-baseline` adopts
  current figures for months closed before this existed. Nothing ever *computes* from a snapshot.
  A snapshot that predates a field carries `digest_version`; a version mismatch means **reduced
  cover to upgrade, never drift** — widening the digest must not accuse every watched period at
  once. What such a snapshot *does* hold is still compared, so partial cover beats none.
  Drift is surfaced where a person looks: `/api/summary` carries it, the dashboard marks the tab
  red instead of locked and explains what moved, and `/api/closing-accept` adopts the new figures
  without reopening. Detecting drift and never mentioning it is most of the way to not detecting it.
- **Evidence is never an input.** `pipeline/fx_audit.py` (how a foreign amount became its euro
  amount), `pipeline/anomalies.py` (review suggestions) and `pipeline/audit.py` (checkpoints for
  "What changed?") all describe the ledger and are never read to compute a total, a settlement, a tax
  figure or a net-worth point. None of them writes to `data/` except `anomaly-dismissals.json` and
  `audit-checkpoints.json`, which are metadata about suggestions and comparisons — never about money.
  The FX audit never downloads (`fx.rate_details(..., allow_download=False)`); a heuristic never
  edits a transaction; a checkpoint that disagrees with a fresh recomputation loses.
- There is **one** definition of a watched money line: `audit.semantic_lines()`. `closings` hashes it
  for drift detection and `audit.compare()` diffs it for the explanation, so the alarm and the
  account of the alarm cannot disagree. Changing it means bumping `closings.DIGEST_VERSION` — old
  snapshots then report *reduced coverage*, never drift.
- There is **one** merchant normalization, `recurring.merchant_key()`, shared with anomaly detection.
  It strips digits so a merchant groups across time, which is right for cadence and spikes and wrong
  for "is this the same charge twice" — duplicate detection compares the raw counterparty text
  instead, or instalments of one purchase read as duplicates of each other.
- **Restore validates a complete candidate tree before touching live data** (`pipeline/restore.py`).
  Nothing live is deleted or overwritten until `schemas.validate_graph()` has passed over the whole
  staged candidate; "replace" is expressed as what the candidate *contains*, never as deleting the
  live area first. An uploaded archive is untrusted input: traversal, absolute paths, symlinks,
  case-collisions, CRC failures and decompression bombs are all refused before extraction.
- **A POST handler must never take `mutation_lock()`.** `serialize_writes` already holds it for every
  non-GET request, and flock is per open file description — a second acquisition in the same process
  blocks against itself forever, with no error and no traceback, just a request that never returns.
  This has bitten three times (`ingest.run`, `/api/restore`); `tests/test_restore_safety.py` now fails
  the build on it. `/api/backup` is a GET that writes, so it *does* lock itself.
- Exports carry a `Metadata` sheet (`pipeline/export_meta.py`) declaring sources, FX evidence,
  review state, a digest of the enumerated canonical **inputs** and a digest of the workbook's own
  **cells**. It describes a snapshot and is **never read back to compute one**. Both endpoints take
  `as_of` so a workbook can be rebuilt byte-for-byte — which also needs `finalize()`, because
  openpyxl re-stamps `dcterms:modified` during `save()` and zip members carry their own clock.
  `cli export-verify` reports INTACT (the cells match the file's own digest) and CURRENT (the store
  still agrees) **separately**: checking only the second let an edited spreadsheet pass.
- **A sequence of atomic writes is not atomic.** Every document publishes via temp+fsync+rename,
  but an operation spanning several files (close a month, close a year, import) uses
  `pipeline/bundle.py`: name the paths, and the body either lands whole or every path goes back.
  Its journal outlives the process; `recover()` runs at startup for it and for restore. Both only
  ever roll *back*, never forward — guessing which half-written state to adopt is the risk that
  made the full mutation framework not worth building.
- Categories: never delete, set `archived: true`. Slugs are stable ids.
- Rule scope: `family` (default) applies everywhere; `<person>` scope applies only to that
  person's accounts and beats family rules. Couple-owned accounts match family rules only.
- Every user-facing string goes through `T(...)`; every `T()` key must exist in `i18n/de.js`
  (`tests/test_i18n.js` fails the build otherwise). Machine values stay English: URLs, category/account
  slugs, `person1`/`person2`, sharing/kind enums. Interpolated user text must still be `esc()`-d.

## Domain decisions (agreed with the users, don't re-litigate)

- Split is income-proportional, computed yearly from salary only — never stored per transaction.
- `year_cost: true` = excluded from monthly picture, included annually (e.g. an e-bike).
- Reimbursements are booked to the expense category they offset (signed sums handle it).
- Amazon/PayPal always go to the review queue (multi-purpose), splittable in the UI.
