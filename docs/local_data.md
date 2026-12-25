# Using your own data

mortflow ships with a small anonymised sample in `data_sample/` so a fresh
clone runs with no setup. This page is how to point it at your own data while
keeping that data off GitHub.

## What a data folder looks like

Your data is a folder with this shape (any name, any drive):

```text
my-mortgage-data/                # the "data folder"
├── portfolio.yaml               # lists the properties to run
├── lenders/
│   └── boi.local.yaml           # your real lender rules (private name)
├── property_a/
│   ├── inputs.yaml              # loan, contracts, valuation, tax settings
│   ├── actuals.csv              # bank statement export
│   └── tenancy.local.yaml       # optional, for the Form 11 schedules
└── property_b/
    ├── inputs.yaml
    └── actuals.csv
```

- `portfolio.yaml` is the entry point: one entry per property with `name`,
  `property_kind`, `inputs`, `actuals` (omit it for an owned-outright
  property), `enabled` and `tax_enabled`.
- `data_sample/portfolio.yaml` and the `*.sample.yaml` / `*.sample.csv` files
  beside it are a working example of every file.
- The lender profile lives in a `lenders` folder beside the property folders.
  See `docs/lender_profile.md` for its contents, and
  `docs/contract_data_model.md` for the property settings.
- Names ending in `.local.yaml` are git-ignored. Use them for anything real:
  `lenders/boi.local.yaml`, `tenancy.local.yaml`.

## Three ways to tell mortflow where it is

Pick one. Highest priority first:

1. **Setup tool (recommended).** Writes the git-ignored `paths.local.yaml`:

       python -m tools.setup_local --data "D:/path/to/my-mortgage-data" --out "D:/path/to/my-output"
       python -m tools.setup_local          # asks for the two folders instead

   Check the wiring at any time:

       python -m tools.setup_local --check

   Undo it (back to the bundled sample) with:

       python -m tools.setup_local --reset

2. **Drop the data inside the repo.** Put your data folder at `data/` in the
   repo root. That folder is git-ignored and becomes the default data folder as
   soon as it holds a `portfolio.yaml`, so no configuration is needed at all.
   Outputs go to the git-ignored `out/` folder.

3. **Environment variables.** `MORTGAGE_DATA_DIR` and `MORTGAGE_OUT_DIR` override
   `paths.local.yaml`:

       setx MORTGAGE_DATA_DIR "D:\path\to\my-mortgage-data"
       setx MORTGAGE_OUT_DIR  "D:\path\to\my-output"

The resolver's order is: command-line flag, then environment variable, then
`paths.local.yaml`, then the repo default (`data/` when it holds a
`portfolio.yaml`, otherwise `data_sample`). A configured data folder that does
not exist is ignored, with a message on stderr, rather than used — that keeps a
stale setting from blocking a good one and from redirecting a run in silence.
A configured output folder is different: it is used even when missing, so
deleting the output folder is safe (the next run recreates it at the same path).

## Running

On Windows, double-clicking `run.bat` checks your files, rebuilds the baselines
and then the portfolio from the configured data, prints a one-line recap per
property, opens the summary page and waits for a key press. It stops with a
message instead of quietly running the bundled sample when nothing is
configured. `run.bat menu` shows the old numbered menu, `run.bat
check|open|setup|app` run one step, and `run_sample.bat` runs the bundled
sample data.

Or run the steps yourself:

    python -m tools.baseline --portfolio "<data>/portfolio.yaml" --out "<out>"
    python -m tools.portfolio --portfolio "<data>/portfolio.yaml" --out "<out>"
    python -m src.engine --inputs "<data>/property_a/inputs.yaml" --actuals "<data>/property_a/actuals.csv" --out "<out>/property_a"

Add `--strict-baseline` to the baseline command for the contract-only
reference with overpayments and lump sums stripped.

## What the output folder looks like

```text
<out>/
├── start_here.html          open this first: the plain-English summary
├── README.txt               a short map of the folder
├── portfolio/               portfolio totals and the portfolio baseline (+ csv/)
├── property_a/              one folder per property
│   ├── property_a_model.xlsx    the full model workbook (all schedules)
│   ├── csv/                     the same schedules as CSV files
│   └── baseline/                the frozen contract-only baseline (+ csv/)
└── runs/                    one folder per run (history; safe to ignore)
```

`python -m mortflow app` shows the same files with Open and Copy path buttons,
and the next pipeline run removes the old flat copies (top-level
`portfolio_summary.xlsx`, `csv/`, and baseline files beside the model CSVs).

## Keeping it private

- `data/`, `out/`, `paths.local.yaml`, every `*.local.yaml` and `_private/` are
  git-ignored. Your real amounts, dates and tenancy details never belong in a
  tracked file.
- `git status` should stay clean after a run. If a real file ever appears
  there, move it under `data/` or rename it to `*.local.yaml` instead of
  committing it.
- Values in `data_sample/` are invented placeholders. The anonymisation rules
  are in `docs/contract_data_model.md`, section C.
