# 🏠 mortflow

> **Disclosure:** This project was built for personal use with the assistance of AI tools (Claude / Notion AI). It has been reviewed, tested, and validated by the author, but it originates from an AI-assisted workflow. Use it as a starting point, not as financial or legal advice.

Daily ACT/365 cashflow engine for Irish residential mortgages. The project takes a property's bank transactions and modelling assumptions, produces auditable CSV + Excel outputs, and optionally builds Form 11 schedules. Portfolio and baseline tools sit on top so you can batch multiple properties or capture strict "contract only" benchmarks.

The code is decoupled from where its data and outputs live. Clone the repo anywhere, point it at your data, and run. A fresh clone runs on the bundled sample data with no configuration at all.

---

## ✨ Highlights

- **Daily engine** – realistic payment timing, date-based rate contracts, overpayments, and one-off lump sums are simulated from `inputs.yaml` + `actuals.csv`.
- **Multi-property toggles** – each property declares a *kind* (investment, primary residence, owned-outright) and mortgage / tax / valuation switch independently; an owned-outright property runs a no-mortgage valuation-only path.
- **Bank reconciliation** – running balance comparison, portal snapshots, and tolerances are tracked so the model stays aligned with the bank feed.
- **Tax reporting** – tenancy metadata and occupancy windows drive the Form 11 `TaxYear`, `TaxAudit`, and `TenancyLog` sheets when tax is enabled.
- **Valuation & LTV analytics** – valuation blocks and growth assumptions drive the monthly `property_value`, `ltv_model_eom` and `ltv_bank_eom` columns, and the portfolio rollup's `property_value`, `native_value` and `ltv`.
- **Portfolio + baseline tooling** – the portfolio runner auto-discovers every enabled property from `portfolio.yaml` (adding one is a config change, no code edit), produces a formatted summary workbook, and pre-computes "strict" contractual baselines for reconciliations.
- **Currency-aware rollup** – each property carries its own currency and `native_value`; the portfolio summary reports a per-currency total (`portfolio_totals_by_currency.csv` and a matching workbook sheet) and never sums a non-euro property into the euro aggregate.
- **Portable paths** – data and output locations are resolved from config (CLI flag, environment variable, `paths.local.yaml`, or the gitignored `data/` folder), and `python -m tools.setup_local` writes the local config for you, so the code and your private data can live in separate places on any machine.

---

## 📦 Repository layout

```text
mortflow/
├── data_sample/                # Anonymised sample data (committed — zero-config demo runs)
│   ├── portfolio.yaml          # Declares the sample properties to batch (kind + enable toggles)
│   ├── property_a/             # Sample investment property: mortgage + tax + valuation
│   │   ├── actuals.sample.csv
│   │   ├── inputs.sample.yaml
│   │   └── tenancy.sample.yaml # Anonymised tenancy schema example
│   ├── property_b/             # Sample residence (primary): mortgage on, tax off (disabled by default)
│   │   ├── actuals.sample.csv
│   │   └── inputs.sample.yaml
│   ├── property_c/             # Sample owned-outright property: valuation-only, no mortgage (disabled by default)
│   │   └── inputs.sample.yaml
│   └── lenders/                # Sample lender profile (committed, illustrative)
│       └── sample_lender.yaml
├── data/                       # Your real data (gitignored; the default data folder when it holds portfolio.yaml)
├── docs/                       # Technical docs (inputs.md, local_data.md, privacy.md, pipeline_runs.md, refactor_history.md and the model docs)
├── mortflow/                   # Unified CLI: python -m mortflow <command>
│   └── __main__.py             # setup | check | new-property | baseline | run | audit
├── src/
│   ├── engine/                 # Core daily ACT/365 engine package
│   │   ├── __init__.py         # Re-export facade: the public API (run_engine, loaders, dataclasses)
│   │   ├── __main__.py         # Module entry (python -m src.engine) -> cli.main()
│   │   ├── cli.py              # CLI: args, engine run, tax, writer calls; branches on property kind
│   │   ├── calendar_ie.py      # Irish business-day calendar + payment-date convention
│   │   ├── helpers.py          # Generic date + numeric helpers (incl. growth_to_decimal)
│   │   ├── kinds.py            # Property kind taxonomy (toggles, aliases, "no mortgage" test)
│   │   ├── models.py           # Input dataclasses (rate path, contracts, loan, inputs)
│   │   ├── schema.py           # YAML/CSV loaders + re-export facade for the input shapes
│   │   ├── resolvers.py        # Profile-derived overpayment-cap + breakage reference resolvers
│   │   ├── profile.py          # Effective-dated lender rulebook
│   │   ├── valuation.py        # Property value + LTV helpers
│   │   ├── valuation_only.py   # No-mortgage valuation-only path (value over time, no loan)
│   │   ├── months.py           # Rate lookup, modelling horizon, month scaffolding
│   │   ├── monthly.py          # Monthly schedule assembly + overpayment-cap flag policy
│   │   ├── reconcile.py        # Model-vs-bank reconcile + tolerance labels
│   │   ├── report.py           # Worksheet formatting + summary metrics + shared writer shapes
│   │   ├── summary.py          # Headline Summary figures derived from a finished run
│   │   ├── writer.py           # Per-property workbook + CSV writer (honours the output.* knobs)
│   │   └── simulate.py         # Daily simulation loop + run_engine orchestrator
│   ├── metrics.py              # Portfolio KPI helpers
│   ├── paths.py                # Data/output path resolver (config layer)
│   ├── runlog.py               # Run spine: run id, manifest, append-only run index
│   └── tax.py                  # Tenancy loader + Form 11 logic
├── tools/
│   ├── _resolve.py             # Tiny shim: prints the resolved data/out folder for the .bat files
│   ├── app.py                  # Local one-window app server (127.0.0.1 only, JSON endpoints)
│   ├── app_page.html           # The app's single self-contained page (inline CSS/JS)
│   ├── audit_public.py         # Public-repo privacy guard (tracked paths + identifiers)
│   ├── baseline.py             # Baseline builder (portfolio or single)
│   ├── bench_engine.py         # Dev-only timing probe for load + simulation
│   ├── doctor.py               # Preflight: checks a data folder's inputs and wiring
│   ├── new_property.py         # Scaffolds a property folder + portfolio entry from a template
│   ├── open_results.py         # Opens the latest start_here.html (or the out folder)
│   ├── pipeline.py             # Ordered pipeline (baseline then portfolio) + run record
│   ├── portfolio.py            # Portfolio runner + summary formatter
│   ├── rebaseline_golden.py    # Re-captures the locked golden fixtures (dry run by default)
│   ├── result_brief.py         # Plain-English recap of a finished run (CLI + run.bat)
│   ├── setup_local.py          # Writes paths.local.yaml to point at your own data
│   ├── summary_page.py         # Plain-English one-page HTML results summary
│   ├── verify_calendar.py      # Holiday cross-check against the holidays library (dev)
│   └── workbook.py             # Excel input workbook: template + compile to model files
├── templates/                  # Starter inputs / tenancy / actuals files for new-property
├── tests/                      # Pytest coverage for engine, tax, metrics, paths
├── paths.sample.yaml           # Tracked template: copy to paths.local.yaml
├── paths.local.yaml            # Your machine's data/out paths (gitignored)
├── bootstrap.bat               # Shared venv / Python check / pip bootstrap for the .bat scripts
├── requirements.txt            # Minimal runtime dependencies
├── run.bat                     # Windows: double-click to check + rebuild everything
├── run_sample.bat              # Windows helper: runs against data_sample/ (no setup needed)
└── README.md
```

The `data_sample/` folder lets a fresh clone run immediately. Your real, private data does not need to live in the repository.

Generated artefacts land in the configured output directory (the bundled default is `out/`, ignored by Git).

---

## 🗂️ Data & output locations

The engine and tools resolve their data and output folders from the first source that is set, highest priority first:

1. **CLI flag**: an explicit path passed on the command line (for example `--out`).
2. **Environment variable**: `MORTGAGE_DATA_DIR` / `MORTGAGE_OUT_DIR`.
3. **`paths.local.yaml`**: a gitignored file at the repo root, with `data_dir` and `out_dir` keys.
4. **Repo default**: `./data` when that gitignored folder holds a `portfolio.yaml`, otherwise the bundled `./data_sample`; outputs go to `./out`.

A configured data folder that does not exist is ignored, with a message on stderr, rather than used. A configured output folder is used even when it is missing: delete the output folder and the next run recreates it at the same place.

Because the defaults point at the bundled sample data, a fresh clone runs with zero configuration. To use your own data, pick one of the routes below. `docs/local_data.md` walks through the data folder layout and the privacy rules.

### What lands in the output folder

Every run keeps the output folder in one predictable shape (the default is `out/`):

```text
out/
├── start_here.html          open this first: the plain-English summary page
├── README.txt               a short plain-text map of this folder
├── portfolio/               everything for the whole portfolio
│   ├── portfolio_summary.xlsx
│   ├── portfolio_baseline_kpis.xlsx
│   └── csv/                 portfolio_summary.csv, portfolio_totals_by_currency.csv
├── <property>/              one folder per property (for example property-a/)
│   ├── <property>_model.xlsx    the full model workbook (all schedules)
│   ├── csv/                     monthly schedule, bank check, daily events, tax by year/audit
│   └── baseline/                the frozen contract-only baseline
│       ├── baseline_kpis.xlsx
│       ├── baseline.effective.inputs.yaml
│       └── csv/                 baseline_monthly.csv, baseline_reconcile.csv, baseline_events_daily.csv
└── runs/                    one folder per run (history; safe to ignore)
```

The first pipeline run after upgrading also deletes the old flat copies (`out/portfolio_summary.xlsx`,
`out/csv/`, `out/<property>/baseline_kpis.xlsx` and the old baseline CSVs beside the model CSVs), so
the folder is left with one copy of each report. File names and numbers are unchanged.

### Option A: setup tool (recommended)

```powershell
python -m tools.setup_local --data "D:/path/to/mortgage_model/data" --out "D:/path/to/mortgage_model/out"
```

The tool checks the data folder holds a `portfolio.yaml`, creates the output folder, and writes the gitignored `paths.local.yaml`. Run it with no arguments to be asked for the two folders instead. `python -m tools.setup_local --check` shows what is configured now and where it came from; `python -m tools.setup_local --reset` removes the file and goes back to the bundled sample.

### Option B: drop the data into `data/`

Put your data folder at `data/` in the repo root. It is gitignored, and it becomes the default data folder as soon as it holds a `portfolio.yaml`, so no configuration is needed.

### Option C: environment variables or paths.local.yaml

Set two persistent user environment variables to your data and output folders, then open a new terminal so they take effect:

```powershell
setx MORTGAGE_DATA_DIR "D:\path\to\mortgage_model\data"
setx MORTGAGE_OUT_DIR  "D:\path\to\mortgage_model\out"
```

Or copy the tracked template (`cp paths.sample.yaml paths.local.yaml`) and edit the two keys:

```yaml
# paths.local.yaml
data_dir: "D:/path/to/mortgage_model/data"
out_dir:  "D:/path/to/mortgage_model/out"
```

Use forward slashes even on Windows to avoid backslash-escaping issues. Paths referenced inside the data tree resolve relative to their own folder, so the whole data tree can be moved as one unit.

### Recommended split: code vs data

Keep the cloned repository off any cloud-synced folder, and keep your private data and outputs somewhere separate and backed up:

```text
# Code: versioned, disposable, clone anywhere off cloud sync
C:\Code\mortflow

# Data + outputs: private, backed up (placeholder paths)
D:\path\to\mortgage_model\data
D:\path\to\mortgage_model\out
```

The repository never needs to hold your real data. The link between the two is config (`paths.local.yaml` or the environment variables).

---

## 🧺 What data you bring (and where it goes)

Every model input is **YAML or CSV** (Excel files are outputs only). Your own data lives in one folder outside the repo (or the git-ignored `data/`), laid out like `data_sample/`:

| You bring | File in your data folder | Needed for | Notes |
| --- | --- | --- | --- |
| The list of properties to run | `portfolio.yaml` | always | `name` + `inputs` path (+ `actuals` for a mortgage property) |
| Loan, rate contracts, valuation and settings per property | `<property>/inputs.yaml` | always | 12 facts for a mortgage property, 4 for an owned-outright one - the checklist is in `docs/inputs.md` |
| Bank transactions | `<property>/actuals.csv` | mortgage properties | export from online banking as CSV, reduced to columns `date,type,amount` (payments negative; optional `run_balance`) |
| Tenancy details | `<property>/tenancy.local.yaml` | tax on (let properties) | private, git-ignored |
| Lender rulebook | `lenders/<lender>.local.yaml` | optional | falls back to `sample_lender.yaml` |

Three ways to start:

1. **Excel workbook (easiest):** `python -m mortflow workbook template` writes `mortflow.xlsx` into your data folder. Type only in the yellow cells (dropdowns and hover notes guide you; the `Example` sheet shows a completed set of rows), then `python -m mortflow run`: it imports the workbook first and rewrites `portfolio.yaml` and the per-property files from it. The engine, the maths and the locked test numbers are unchanged.
2. **Copy the sample:** copy `data_sample/` to your own data folder and replace the values (drop the `.sample` suffix).
3. **Scaffold one property:** `python -m mortflow new-property --name "Flat 2" --kind investment` writes the starter files from `templates/` (placeholders marked `TODO`).

Then run `python -m mortflow check` - it lists anything missing, still marked `TODO`, unknown or retired - before `python -m mortflow run`. Full reference: `docs/inputs.md`.

---

## 🚀 Getting started

```bash
git clone https://github.com/v0ltage112/mortflow.git
cd mortflow
python -m venv .venv

# macOS / Linux
source .venv/bin/activate

# Windows PowerShell
.\.venv\Scripts\Activate.ps1

pip install -r requirements.txt
```

On Windows, clone to a folder that is not inside a cloud-synced directory (for example `C:\Code\mortflow`) so Git never fights the sync client.

Straight after cloning, run `run_sample.bat` (Windows) to execute a full run against the bundled sample data with no further setup. To use your own data instead, run `python -m tools.setup_local` once, or drop your data into the gitignored `data/` folder (see Data & output locations above and `docs/local_data.md`).

`run.bat` is the one-click path on Windows for real-data runs. Double-clicking it checks your files, rebuilds the baselines and every enabled property from your latest data through `tools.pipeline`, prints a one-line recap per property (what is still owed, the monthly payment, the as-of date) and opens the summary page (`out/start_here.html`); it always ends with "Press any key to close this window", so the window never disappears on you. It reads the configured data and output folders, so it writes wherever `MORTGAGE_DATA_DIR` / `MORTGAGE_OUT_DIR` (or `paths.local.yaml`) point. When nothing is configured it stops with a message rather than quietly running the bundled sample data. One step at a time: `run.bat check`, `run.bat open`, `run.bat setup`, `run.bat app`; `run.bat menu` shows the numbered menu (1 Check, 2 Update everything, 3 Open the last summary, 4 Set up my data folder, 5 Open the one-window app, 6 Exit).

### One command: `python -m mortflow`

All the tools are also reachable through one entry point, run from the repo root:

```bash
python -m mortflow setup --data "D:/path/to/data" --out "D:/path/to/out"
python -m mortflow check                  # what is missing or ignored in the inputs
python -m mortflow new-property --name "Flat 2" --kind investment
python -m mortflow workbook template     # create the Excel input workbook (mortflow.xlsx)
python -m mortflow baseline --strict-baseline
python -m mortflow run                    # baseline + portfolio + run record
python -m mortflow open                   # open out/start_here.html (plain-English summary)
python -m mortflow app                    # one-window app in your browser (local only)
python -m mortflow audit                  # public-repo privacy check
```

`python -m mortflow --help` lists the commands; add `--help` after a command for its options. Every command defaults its data and output folders from the configured locations, so `--portfolio` and `--out` are optional. The underlying `python -m tools.<name>` commands keep working unchanged.

### One window: `python -m mortflow app`

For a non-technical user this is the whole product in one window. It starts a tiny
web server on this PC only (`127.0.0.1`, never the network), opens an app window
(Edge, Chrome or Opera in chromeless `--app` mode when installed, otherwise your
usual browser), and walks through six steps:

| Step | What it does | How it helps |
| --- | --- | --- |
| 1 Folders | Shows the data and output folders and where each was set; Copy path, Open folder; "Change folders" saves new ones (same check as `setup_local`) | No config files to edit |
| 2 Workbook | Create `mortflow.xlsx` from the template (asks before replacing) and open it in Excel | One Excel file is the only input |
| 3 Check | Runs the doctor and lists per property: ok / warnings / needs fixing | Fix typos before waiting for a run |
| 4 Run | Starts the pipeline in the background; a stage trail ticks off Read the workbook -> Build baselines -> Run your properties -> Write the summary page as the real log lines arrive, with elapsed time, Stop run, and a collapsible log | Live feedback; scripted progress is never invented |
| 5 Results | Shows `out/start_here.html` inside the window; empty state before the first run | No files to hunt for |
| 6 Files | Lists every generated workbook and CSV by property (`Model workbook (all schedules)`, `Monthly schedule (CSV)`, `Tax by year (CSV)`, ...) with Open (in Excel), Copy path and Show in folder | Schedules ready to paste and review |

The status pill answers one question at a time: Ready, Workbook changed (the
workbook is newer than the last run), No workbook yet, Needs setup, or Sample
data. The Run button in the header is the single primary action on screen.

Tech stack: Python's standard library `http.server` (no new dependencies), one
self-contained HTML page (`tools/app_page.html`, inline CSS/JS, no frameworks,
no external requests), small JSON endpoints for the actions above, and
`openpyxl` (already installed) for the workbook. Closing the window or pressing
Ctrl+C stops it. Flags: `--browser` opens a normal tab, `--no-browser` opens no
window, `--port 8123` pins the port; `MORTGAGE_APP_BROWSER` overrides the browser
executable for app-window mode. `run.bat app` opens the app straight from a
double-click. Design decisions and sources are in
`docs/APP_DESIGN_NOTES.md`.

---

## 🏃 Running the engine

### Single property

```bash
python -m src.engine \
  --inputs data/property_a/inputs.yaml \
  --actuals data/property_a/actuals.csv \
  --out out/property_a
```

The command writes `<slug>_model.xlsx` (for example `property-a_model.xlsx`) at the output root and the CSV exports under a `csv/` sub-folder:

| File | Contents |
| --- | --- |
| `schedule_monthly.csv` | Modelled monthly schedule with payments, extras, lumps, and balances |
| `reconcile.csv` | Bank vs model comparison with tolerance metrics |
| `events_daily.csv` | Daily event log including accrual and postings |
| `tax_year.csv` | Calendar-year Form 11 summary when tax is enabled |
| `tax_audit.csv` | Month-level deductible audit trail |

The Excel workbook mirrors those tables and, when tax is on, also includes `TenancyLog` and `TaxAudit` sheets with light formatting for review.

### Portfolio batch

Run every enabled property declared in the configured `portfolio.yaml` and build a portfolio summary workbook + CSV listing KPIs such as payoff date, next payment details, and LTV as-of values:

```bash
python -m tools.portfolio --portfolio data/portfolio.yaml --out out/portfolio
```

Use `--only "Property Name"` to run a single entry from the portfolio file.

The runner also writes `out/start_here.html`: one plain-English page with a card per property (what you still owe, what it is worth, loan compared to value, monthly payment, payoff date, the bank check and the overpayment-limit check), per-currency totals, and links to the workbook and CSVs. It works offline in any browser, light or dark. Open it with `python -m mortflow open` (`run.bat open` opens it; double-clicking `run.bat` updates everything and opens it).

The runner discovers properties from `portfolio.yaml` alone, so enabling, disabling, or adding a property is a config-only change with no code edit. Each property keeps its own currency: the rollup writes `portfolio_totals_by_currency.csv` (and a matching workbook sheet) that totals value per currency and never sums a non-euro property, such as a PKR-denominated one, into the euro aggregate. Portfolio-wide files land under `out/portfolio/` (workbook at its root, CSVs in `portfolio/csv/`), and the runner also rewrites `out/README.txt`, a plain map of the output folder.

### Baseline builder

Baselines strip user overlays (recurring overpays, lump sums, merge-extra behaviour) so you can reconcile pure contractual schedules with bank data. A baseline uses the same lender profile as a normal run (the overpayment-cap allowance and the projected payment-date convention):

```bash
python -m tools.baseline --portfolio data/portfolio.yaml --out out/baseline --strict-baseline
```

For ad-hoc runs you can also call `tools.baseline` with `--inputs`/`--actuals`. Each property's frozen baseline lands in its own `baseline/` folder beside the model outputs: `out/<property>/baseline/` holds `baseline_kpis.xlsx`, the effective-inputs YAML and `csv/baseline_monthly.csv`, `baseline_reconcile.csv`, `baseline_events_daily.csv`. Running in batch mode also writes the portfolio KPI workbook to `out/portfolio/portfolio_baseline_kpis.xlsx`.

### Whole pipeline (baseline + portfolio + run record)

`tools.pipeline` runs the two stages in their fixed order (baselines first, then the portfolio batch) and records the run: an id, the ordered stages, the inputs and outputs with a fingerprint each, timing, the code version and whether it succeeded. The record lands in `out/runs/<run_id>/manifest.json`, with one line per finished run in `out/runs/index.jsonl`; `docs/pipeline_runs.md` documents the schema.

```bash
python -m tools.pipeline --portfolio data/portfolio.yaml --out out
python -m tools.pipeline --portfolio data/portfolio.yaml --dry-run   # print the ordered plan only
```

Portfolio entries run in `portfolio.yaml` file order by default; an optional `sequence:` integer on an entry sets an explicit order (lower runs first). `run.bat` and `run_sample.bat` call this tool, so an interactive run leaves the same record. The run record sits beside the existing outputs and never changes them.

---

## 🛠️ Configuration & data

- **`inputs.yaml`** – drawdown details, the date-based `contracts` (rate agreements), bank settings, valuation assumptions, and modelling windows; the `meta:` block carries the property kind and module toggles. Tax settings live under the `tax:` block.
- **`actuals.csv`** – chronological bank transactions: drawdown, scheduled repayments, extras, and posted interest.
- **`tenancy.local.yaml`** – private tenancy metadata (rent, occupancy, RTB registration). Keep the file beside each property; it is gitignored and never committed.
- **`lenders/sample_lender.yaml`** (sample) / **`lenders/<lender>.local.yaml`** (private) – the per-lender rulebook: overpayment-cap rule, breakage formula reference, payment-date convention and day-count. See `docs/lender_profile.md`.
- **`portfolio.yaml`** – list of properties with pointers to inputs and actuals. Toggle `enabled: true/false` to control portfolio inclusion, or add metadata (e.g. `property_kind`, `tax_enabled`) for reporting.
- **`paths.local.yaml`** – gitignored per-machine data and output locations (`data_dir`, `out_dir`). Write it with `python -m tools.setup_local`, or copy `paths.sample.yaml` and edit it.

**`docs/inputs.md`** is the single reference for every input: what goes in each file, the required facts per property kind, the full key table, and the typical error messages. Check a data folder against it before a run with:

```bash
python -m tools.doctor
```

`doctor` prints the resolved data/out folders, every enabled property's effective settings, and any missing files, unknown keys, retired keys or inert keys. It writes nothing and exits non-zero when something must be fixed. The same check is available as `python -m mortflow check`. Add a property with `python -m mortflow new-property --name "Flat 2" --kind investment`; it writes the starter files from `templates/` and appends the `portfolio.yaml` entry. See `data_sample/` for a working example of each file type.

---

## 📊 Tests

The pytest suite covers reconciliation tolerances, interest accrual, valuation blocks, tax schedules, KPI calculations, path resolution, portfolio manifest discovery, the currency-aware rollup, and regression guards around merge-extra behaviour.

```bash
python -m pytest
```
Expected: **356 passed, 0 skipped, 0 failed**.

The parametrised behaviour tests always run against the bundled `data_sample/` folder, whatever a local `paths.local.yaml` points to; set `MORTGAGE_TEST_DATA_DIR` to run them against another data folder on purpose. The golden master (`tests/fixtures/golden/`) and the characterisation tests stay pinned to the sample either way. After an intentional change that moves locked outputs, re-capture the fixtures with `python -m tools.rebaseline_golden` (dry run) and `--apply`.

Coverage is optional and needs the dev dependency `coverage`. The suite runs the real CLIs as child processes, so the tiny hook in `tests/coverage/` goes on `PYTHONPATH` to start coverage in every child interpreter as well; `coverage combine` merges the per-process files and `coverage report -m` prints the result (settings live under `[tool.coverage.*]` in `pyproject.toml`):

```bash
PYTHONPATH=tests/coverage COVERAGE_PROCESS_START=pyproject.toml python -m pytest
python -m coverage combine
python -m coverage report -m
```

Lint with the dev dependency `ruff`: `ruff check .`. The GitHub Actions workflow (`.github/workflows/tests.yml`) runs the public-repo privacy audit (`python -m tools.audit_public`), the lint and the suite on every push to `main` and on pull requests, and prints the coverage report (informational; no threshold gate). The audit fails the build if a private path (`data/`, `out/`, `_private/`, `*.local.yaml`) or an identifier-shaped value (a retired property codename, an Eircode, an IBAN) is tracked; see `docs/privacy.md`.

Run the tests after dependency updates or when you change the engine/tax logic to ensure both the financial maths and tax outputs stay within contract tolerances.

---

## ❓ FAQ

**Where does the engine read data and write outputs?**
From the first configured source: a CLI flag, then `MORTGAGE_DATA_DIR` / `MORTGAGE_OUT_DIR`, then `paths.local.yaml`, then the repo default (the gitignored `./data` folder when it holds a `portfolio.yaml`, otherwise the bundled `./data_sample`; outputs go to `./out`). See Data & output locations.

**Can I skip the tax outputs?**
Set `tax.enabled: false` in `inputs.yaml`. The engine will still generate the mortgage schedules while omitting tax sheets.

**Where does the occupancy ratio come from?**
Occupancy is derived from `tenancy.local.yaml` (days let vs available) and is combined with the tax configuration to compute deductible percentages.

**How are RPZ limits handled?**
Include an `rpz:` block per tenancy with historical rent and HICP data. The module stores the details today and will feed future rent projections.

**What about owner-occupied periods?**
The occupancy ratio comes from the tenancy dates (days let, plus gaps between tenancies when `policy.gaps_count_as_available` is true), so an owner-occupied period is simply a period no tenancy covers. `tax.deductible_percentage_by_year` then scales the deductible share for a year (see `src/tax.py` and the `tax:` block of `data_sample/property_a/inputs.sample.yaml`).

---

 ## 🪜 Version history

| Version | Date | Highlights |
| --- | --- | --- |
| v1.4.0 | 2026-06-15 | Initial public release. Daily ACT/365 engine, anonymised sample data, PolyForm Noncommercial licence. |
| v1.5.0 | 2026-06-16 | Verification & behaviour lock: golden-master snapshot test, pinned dependencies. |
| v1.6.0 | 2026-06-17 | engine.py refactored into a src/engine/ package behind a re-export facade; run_engine decomposed into simulate / monthly / reconcile / valuation; helper dedupe and dead-import cleanup. No behaviour change. |
| v1.7.0 | 2026-06-19 | Multi-property scaffolding & toggles: a property kind drives independent mortgage / tax / valuation modules, including a no-mortgage valuation-only path; ignored YAML knobs (output.*) now honoured and payment_holidays parse-and-defer; three-property sample data (Property A investment, Property B primary, Property C owned-outright) with portfolio enable / kind toggles. Property A golden master unchanged. |
| v1.8.0 | 2026-06-29 | Overpayment attribution. Each monthly payment now splits into contractual, overpayment, lump, and an explicit Difference residual, driven by agreed terms rather than the merge flag. Conserved quantities (total paid, interest, principal, balance, payoff) byte-identical to v1.7.0; only the attribution columns are new, renamed, or reordered. Legacy payment_amount and extra_amount columns retired; portfolio KPIs report total_contractual / total_overpayment / total_difference and the next-payment figure reports the contractual instalment. Golden master re-baselined to the new column set. |
| v1.9.0 | 2026-06-30 | Output deliverables. Each property now gets its own `<slug>_model.xlsx` workbook (Summary sheet first, plus a Valuation sheet and the Phase 7 attribution-split totals), every CSV is demoted into a `csv/` subfolder behind an `output.csv_subdir` knob, and the top-level `portfolio_summary.xlsx` rollup is rebuilt to surface the attribution columns, the Section 97 tax-deductible interest, and an explicit `as_of_date` snapshot date. Engine maths byte-identical to v1.8.0: only the output file shape moved, no figure changed. Golden master re-baselined to the new file set and paths. |
| v2.0.0 | 2026-07-06 | Contract schema redesign + Inputs formalisation. The month-number rate model (rate_blocks, contractual_ladder, overpay_rules, the scalar overpayment_cap_pct, strategy_at_refix, and bank.payment_holidays) is replaced by a date-based contracts array that separates loan-level facts (one drawdown of new money) from contract-level facts (a sequence of rate agreements), resolved against an effective-dated per-lender profile (committed data/lenders/sample_lender.yaml, git-ignored boi.local.yaml) for the overpayment cap, the breakage reference, the day-count, and the payment-date convention. Inputs becomes a frozen dataclass with .copy() / .clone() for safe scenario cloning. The projected payment-date convention moves from a day-of-month clamp to Modified Following on an Irish business-day calendar, the one deliberate behaviour change, so projected future payment dates shift and the golden master was re-baselined; every conserved quantity through the refactor stayed byte-identical. Overpayment cap is max(10% of the monthly instalment, EUR 65 floor). Tests: 127 passed, 2 skipped. Rollback v1.9.0. |
| v2.1.0 | 2026-07-16 | Activation of all three properties + portfolio manifest refactor. Property B (primary residence: mortgage on, tax off) and Property C (owned-outright: valuation-only, PKR) join Property A (investment), all on the date-based contract schema from v2.0.0. tools/portfolio.py becomes a thin orchestrator that auto-discovers enabled properties from portfolio.yaml, so adding or toggling a property is a config-only change with no code edit. The rollup is now currency-aware: every property carries a currency and native_value, a new portfolio_totals_by_currency.csv plus a matching workbook sheet report value per currency, and a non-euro property is never summed into the euro aggregate (Property C shows on its own PKR row). Valuation-only inputs settle on canonical base_value + base_date (value / start kept as aliases) with an optional reference-only cost_basis_value / cost_basis_note. Engine maths byte-identical to v2.0.0: only data activation, the runner, and the rollup columns changed; golden masters re-baselined across A, B, and C in one consistent pass. Tests: 168 passed, 4 skipped. Rollback v2.0.0. |
| v2.2.0 | 2026-07-17 | Overpayment cap (compute and flag). The BOI voluntary-overpayment allowance is now computed in real euros per property (max(10% of the monthly instalment, EUR 65 floor), resolved from the effective-dated lender profile) and emitted as the additive `overpayment_cap_allowance_eur` monthly column. Three further additive columns report the per-payment headroom, an ok / approaching / breached flag (amber trip point at 90% of the allowance, a single named constant), and a context-only lifetime cumulative. The allowance, headroom, and flag are surfaced on the per-property Summary sheet and the portfolio rollup. Engine maths byte-identical to v2.1.0: only additive columns and presentation rows changed; golden masters re-baselined once for the new column set. Tests: 171 passed, 4 skipped. Rollback v2.1.0. |


**Since v2.2.0 (on `main`, unreleased):** `python -m tools.setup_local` plus `docs/local_data.md` and the gitignored `data/` default; baseline runs now apply the lender profile (five baseline fixtures re-baselined, `tools/rebaseline_golden.py` added); test discovery pinned to `data_sample/`; ruff config and a GitHub Actions workflow; refreshed stale doc status; engine modules reorganised (schema, monthly assembly and CLI split behind unchanged import paths, phase history moved to `docs/refactor_history.md`) with no change to any figure, column, file name or fixture and `run_engine` roughly nine times faster on the sample, plus a dev-only timing probe `tools/bench_engine.py`; the public-repo privacy scrub and audit (`docs/privacy.md`, `python -m tools.audit_public`); and the inputs reference plus preflight checker (`docs/inputs.md`, `python -m tools.doctor`); and the unified `python -m mortflow` command with `new-property` scaffolding + `templates/`, config-driven defaults for every tool, and a shared `bootstrap.bat`; and the Phase 3 schema hardening: one shared key registry (`src/engine/schema_keys.py`) used by both the loader and doctor, fail-fast unknown keys, deprecation warnings on retired legacy keys, and the bundled samples/templates scrubbed of inert and retired keys (the 2 `baseline.effective.inputs.yaml` fixtures re-baselined, no numeric output changed); plus a README "what data you bring" table and `doctor` warnings for unfilled TODO placeholders; the UX and speed pass: one-page plain-English results summary `out/start_here.html` (offline, light/dark, `docs/HTML_DESIGN_CONTRACT.md`), `mortflow open`, a numbered `run.bat` menu, plain-English error stops, the yellow-cell Excel input workbook (`mortflow workbook template|import`, auto-imported by `run`), lazy engine imports (`check` 1.8s -> 0.3s), an in-process portfolio runner, a cached pip install in `bootstrap.bat`, and the local one-window app (`python -m mortflow app`: stdlib server on 127.0.0.1 plus one self-contained page with folder setup, workbook helper, check, run and embedded results; `run.bat app`); and the appification pass: app-window launch (Edge/Chrome/Opera `--app`, fallback to the default browser), background run job with a live stage trail, elapsed time and Stop run, `Files and schedules` list per property with Open / Copy path / Show in folder, a `Workbook changed` status, and the paper-and-ink app shell (`docs/APP_DESIGN_NOTES.md`); and the output-folder pass: portfolio-wide reports grouped under `out/portfolio/`, each property's frozen baseline moved to `out/<property>/baseline/`, a plain-English `out/README.txt` folder map, and automatic removal of the old flat copies on the next run (no number, file name or column changed); and a fix so a deleted output folder is recreated at its configured path instead of silently falling back to the repo `out/`, plus clearer `run.bat` prompts and progress lines; and the `run.bat` pass: double-clicking it now checks the files, rebuilds everything from your latest data, prints a per-property recap (`tools/result_brief.py`), opens the summary page and always ends with a pause; `run.bat check|open|setup|app|menu` cover the old options; `bootstrap.bat` sets the venv PATH directly (no `activate.bat` or `fc`, which could swallow keys typed ahead) and checks requirements with Python. Rollback reference remains `v2.2.0`.

---

## 📄 Licence

PolyForm Noncommercial License 1.0.0. Free for personal and non-commercial use.
Commercial use requires a separate written agreement with the author.
See `LICENSE` for full terms or contact: a.a.madras@gmail.com
