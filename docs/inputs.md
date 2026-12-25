# Inputs: what mortflow needs and where it lives

This is the one reference for every input mortflow reads. If you forget what
goes where, read this page (or run `python -m tools.doctor`, which checks the
same things against your actual data folder).

**Short version:** every model input is **YAML or CSV**. There are no Excel
inputs - workbooks are outputs only. One YAML file lists the properties
(`portfolio.yaml`), each property has one `inputs.yaml` and (for a mortgage) one
`actuals.csv`, and the lender rules live in `lenders/`. The tenancy file is
optional and only used when tax is enabled.

## 1. The data folder at a glance

```text
my-data/                          # the "data folder" (any name, any drive)
├── portfolio.yaml                # the roster: which properties to run
├── lenders/
│   ├── <lender>.local.yaml       # your lender's rules (recommended; private)
│   └── sample_lender.yaml        # fallback when <lender>.yaml is absent
├── <property folder>/            # one folder per property, any name
│   ├── inputs.yaml               # loan, contracts, valuation, settings
│   ├── actuals.csv               # bank feed (mortgage properties only)
│   └── tenancy.local.yaml        # optional; required when tax is on
└── out/                          # outputs (configured separately)
```

`data_sample/` in this repository is a working example of every file. In your
own data folder drop the `.sample` suffix (`inputs.yaml`, `actuals.csv`).

## 2. Telling mortflow where the data is

Pick one, highest priority first (see `docs/local_data.md` for detail):

1. `python -m tools.setup_local --data <dir> --out <dir>` (writes the
   git-ignored `paths.local.yaml`; recommended).
2. Put your data at `data/` in the repo root (git-ignored; picked up
   automatically when it holds a `portfolio.yaml`).
3. Environment variables `MORTGAGE_DATA_DIR` and `MORTGAGE_OUT_DIR`.
4. Command-line `--out` / `--portfolio` flags (highest priority when given).

Check the wiring at any time with `python -m tools.setup_local --check`, then
check the inputs themselves with `python -m tools.doctor`.

## 3. Minimum you need: checklists

### 3.1 `portfolio.yaml` (the roster)

| Key | Required | Notes |
| --- | --- | --- |
| `portfolio_name` | no | Free text label |
| `properties` | yes | List of property entries (below) |
| `output.csv_subdir` | no | Sub-folder for the rollup CSVs (default `csv`) |

Each entry in `properties`:

| Key | Required | Notes |
| --- | --- | --- |
| `name` | yes | Display name and output slug (`Property A` -> `property-a`) |
| `inputs` | yes | Path to the property's `inputs.yaml`, relative to `portfolio.yaml` |
| `actuals` | mortgage only | Path to `actuals.csv`. **Omit for an owned-outright property** |
| `property_kind` | no | `investment`, `primary`, `owned_outright`. Optional: when omitted it is taken from the `inputs.yaml` `meta.kind` |
| `enabled` | no | `true` to include in a run (default `false`) |
| `out_dir` | no | Output sub-folder name (default: the slug of `name`) |
| `tax_enabled` | no | Optional: when omitted it is taken from `inputs.yaml` `meta.tax` / `tax.enabled` |
| `sequence` | no | Whole number; lower runs first (default: file order) |

Minimal example:

```yaml
portfolio_name: My Portfolio
properties:
  - name: Property A
    property_kind: investment
    inputs: property_a/inputs.yaml
    actuals: property_a/actuals.csv
    enabled: true
    tax_enabled: true
  - name: Property B
    property_kind: primary
    inputs: property_b/inputs.yaml
    actuals: property_b/actuals.csv
    enabled: true
    tax_enabled: false
  - name: Property C
    property_kind: owned_outright
    inputs: property_c/inputs.yaml
    enabled: true
    tax_enabled: false
```

> Kind and tax may be declared in **both** `portfolio.yaml` and `inputs.yaml`.
> `inputs.yaml` is the source of truth: when the portfolio entry leaves
> `property_kind` or `tax_enabled` out, the tools take them from the inputs
> `meta` block. If both are given and disagree, `tools.doctor` warns.

### 3.1a Adding a property (one command)

```bash
python -m mortflow new-property --name "Flat 2" --kind investment
```

This creates `<data folder>/flat-2/` from the matching template in `templates/`
(an `inputs.yaml` with TODO placeholders, an empty `actuals.csv`, and a private
`tenancy.local.yaml` for a let), seeds `lenders/sample_lender.yaml` when no
lender profile exists yet, and appends the entry to `portfolio.yaml`. It refuses
to write into the bundled `data_sample/` folder; pass `--data <dir>` to target a
folder without changing your saved configuration, or `--force` to overwrite.

### 3.1b The Excel workbook (easiest route)

```bash
python -m mortflow workbook template     # writes mortflow.xlsx in the data folder
# fill in the yellow cells in Excel, then:
python -m mortflow run                    # imports the workbook first, then runs
```

The workbook has these sheets (only yellow cells are for typing; hover a header
for a one-line explanation):

| Sheet | What goes there |
| --- | --- |
| Start here | Plain instructions (not read) |
| Properties | One row per property: name, kind, enabled, tax, currency, loan facts, rate and instalment, model end date, reconciliation tolerance |
| Contracts | Optional: one row per rate period when a property refixes. If a property has rows here they replace the single Rate on Properties |
| Valuation | Owned-outright properties only: base date, base value, growth %, as-of date, cost basis |
| Actuals | Bank rows: Property, Date, Type (Payment / Interest / Drawdown), Amount (payments negative), optional Run balance |
| Tenancy | Rented (tax on) properties: dates, rent, due day, deposit, RTB details |
| Lender | Optional: lender rulebook rows. Leave empty to reuse `sample_lender.yaml` |
| Example | A filled-in reference set of rows (not read) |

Rates and growth are typed as percentages (`3.65` means 3.65%). Dates accept
`2026-03-31`, `31/03/2026` or real Excel dates. Importing the workbook rewrites
`portfolio.yaml`, `<property>/inputs.yaml`, `actuals.csv`, `tenancy.local.yaml`
and (when the Lender sheet has rows) `lenders/<key>.local.yaml`; edit the
workbook rather than those generated files. Any error names the sheet row and
property, for example `Properties row 2 (Test Flat): 'Drawdown date' is a
required date`. `python -m mortflow workbook import` does the compile step on
its own.

### 3.2 Mortgage property (`investment` or `primary`) - `inputs.yaml`

The minimum facts (12):

1. `meta.kind` - `investment` or `primary` (default `investment`)
2. `loan.lender` - key of the lender profile, e.g. `boi`
3. `loan.drawdown_amount`
4. `loan.drawdown_date`
5. `loan.total_term_months`
6. `loan.property_value`
7. `loan.first_payment_date`
8. `loan.repayment_day` - a day of month `1`-`31` or `month_end`
9. `loan.contracts` - at least one contract, each with `id`, `start_date`,
   `rate`, `rate_type`; the first contract normally also carries `instalment`
10. `modelling.end_date` - the modelling horizon
11. `tax.enabled` (`true` for an investment let, `false` for your own home)
12. For tax on: a tenancy file beside the inputs file (see 3.5)

Minimal example (see `data_sample/property_a/inputs.sample.yaml` for a full one):

```yaml
meta:
  property_id: property-a
  name: "Property A"
  kind: investment
loan:
  property_id: property-a
  lender: boi
  drawdown_amount: 495000
  drawdown_date: 2024-03-26
  total_term_months: 420
  property_value: 550000
  property_growth_pa: 0.03
  repayment_day: 5
  first_payment_date: 2024-08-14
  contracts:
    - id: A1
      start_date: 2024-03-26
      end_date: 2028-02-29
      rate: 0.0365
      rate_type: fixed
      instalment: 2123.44
    - id: A2
      start_date: 2028-03-01
      end_date: 2032-03-31
      rate: 0.0475
      rate_type: fixed
      instalment: null          # derived via PMT at the refix
    - id: A3
      start_date: 2032-04-01
      end_date: null            # open-ended final contract
      rate: 0.0400
      rate_type: variable
      instalment: null
strategy_at_refix: RecalculatePayment
modelling:
  end_date: 2059-04-05
  day_count: ACT/365
output:
  currency: EUR
tax:
  enabled: true
  tenancy_file: tenancy.local.yaml
```

**Contracts rules (validated by the loader):**

- Each contract starts the day **after** the previous one ends (no gap, no
  overlap). No end date is allowed only on the **last** contract.
- `instalment` on the first contract is the agreed payment. A later contract
  with `instalment: null` recomputes a PMT at the refix over the remaining term.
- **Keep boundaries on month ends.** The engine picks one contract per calendar
  month (the contract whose start month <= model month <= end month), so end a
  contract on the **last day of a month** and start the next on the **1st of the
  following month**. This matters most when the instalment changes, for example
  a fixed-rate renewal whose first revised repayment falls due at the end of the
  following month: with a mid-month boundary the new instalment (and any
  `standing_overpayment` ending that month) would take effect in the boundary
  month. Keep the real letter date in a comment.

  ```yaml
  contracts:
    - id: loan-a1
      start_date: 2020-03-15
      end_date: 2025-06-30        # month-aligned end of the old rate/instalment
      rate: 0.0200
      rate_type: fixed
      instalment: 1200.00
    - id: loan-a2
      start_date: 2025-07-01      # first month of the revised instalment
      end_date: 2029-06-30        # fixed to 23/06/2029 per the bank letter (month-aligned)
      rate: 0.0300
      rate_type: fixed
      instalment: 1500.00         # revised repayment, first due 31/07/2025
  ```

- Optional per contract: `standing_overpayment` (`amount`, `start_date`,
  `end_date`, `note`) for a recurring extra, and `payment_events`
  (`type: payment_holiday`, `start_date`, `end_date`, `treatment:
  interest_only|full_deferral`, `note`) for a payment break. Payment holidays
  are parsed and validated today but not yet applied to the schedule.
- Optional at `loan` level: `valuation_blocks` for revaluations
  (`start`, `value`, `growth_pa`).

### 3.3 Owned-outright property (valuation only)

Required: `meta.kind: owned_outright`, `valuation.base_value` (> 0),
`valuation.base_date`, and `modelling.end_date`. No `loan` block and no
`actuals.csv`.

Optional: `valuation.growth_pa` (default 0; `0.035` and `3.5` both mean 3.5%),
`valuation.as_of_date` (deterministic portfolio snapshot date),
`valuation.cost_basis_value` / `valuation.cost_basis_note` (reference-only
acquisition cost), `valuation.blocks` (future revaluations), `output.currency`.

```yaml
meta:
  property_id: property-c
  name: "Property C"
  kind: owned_outright
valuation:
  base_date: 2020-01-01
  base_value: 10000000
  growth_pa: 0.035
  as_of_date: 2026-07-17
output:
  currency: PKR
modelling:
  end_date: 2045-01-01
```

Without `valuation.as_of_date`, the summary snapshot falls at
`modelling.end_date` (the value at the end of the horizon, for example 2056)
instead of today. Set `as_of_date` to the date you want "What it is worth" to
show, and move it forward when you next review the valuation.

### 3.4 Bank feed - `actuals.csv`

| Column | Required | Notes |
| --- | --- | --- |
| `date` | yes | ISO date, e.g. `2024-08-14` |
| `type` | yes | `Payment`, `Interest`, `Drawdown` (reconcile compares `Payment` and `Interest`) |
| `amount` | yes | Signed: payments negative, interest and drawdown positive |
| `run_balance` | no | Bank running balance, used by the reconcile tolerances |

One row per transaction, chronological, UTF-8 CSV with a header row.
Export from online banking as CSV and reduce it to these columns; an Excel
export is not read directly.

While you are waiting for an up-to-date statement, you can add the bank debits
you know as `Payment` rows only (leave `run_balance` empty): the payment dates
and amounts feed the schedule, and the summary's as-of date moves to the latest
payment. Rows without a bank balance show `CHECK` in `reconcile.csv` (reason
`>threshold`) purely because there is no balance to compare — the payment
amounts still match the model. Add the `Interest` rows and `run_balance` when
the statement arrives to make the balance check bank-confirmed.

### 3.5 Tenancy - `tenancy.local.yaml` (tax on only)

Required per entry: `id` and `start`. Also read by the loader: `end` (`null` if
ongoing), `rent_amount`, `rent_frequency` (default `monthly`), `pay_in_advance`,
`rent_due_day` (day of month), `security_deposit`, `rtb` (`registered`,
`registration_number`, `registration_date`), `rpz` (a free-form block recorded
for audit), `admin_charges` (a free-form block recorded for audit). A top-level
`policy.gaps_count_as_available` (default `true`) treats gaps between tenancies
as available-to-let days.

> Use `rent_due_day` (day of month) for the payment day. The older sample
> spelling `payment_day_of_month` is not read by the loader; `tools.doctor`
> warns if it sees it.

Where it lives: `tax.tenancy_file` (default `tenancy.local.yaml`) relative to
the property's `inputs.yaml`. When that file is missing the engine falls back to
`tenancy.sample.yaml` beside it; `tools.doctor` warns when the fallback is used.

### 3.6 Lender profile - `lenders/<lender>.local.yaml`

Resolution order inside `<data folder>/lenders/`: `<lender>.local.yaml`, then
`<lender>.yaml`, then `sample_lender.yaml`. `<lender>` is `loan.lender` in the
property's `inputs.yaml`. A missing profile is a problem: the overpayment cap,
breakage reference and payment-date convention are then unavailable.

Keys read:

| Key | Required | Notes |
| --- | --- | --- |
| `lender_id` | yes | Free text identifier |
| `display_name` | no | Shown in output |
| `rule_versions` | yes | At least one entry; the latest `effective_from` <= the anchor date wins |
| `rule_versions[].effective_from` | yes | ISO date |
| `rule_versions[].overpayment_cap` | no | `basis` (`percent_of_monthly_repayment`), `percent`, `floor_eur`, `rolls_over` |
| `rule_versions[].breakage` | no | `formula` (reference text only) |
| `rule_versions[].payment_date_convention` | no | `modified_following` (Irish business days) or `day_clamp` |
| `rule_versions[].day_count` | no | `ACT/365` |
| `money_market_rates` | no | `as_of`, `funding_rate`, `deposit_rate`, `note` - private; leave empty in a public repo |

## 4. `inputs.yaml` key reference (every block)

### `meta`
| Key | Default | Notes |
| --- | --- | --- |
| `property_id` | `""` | Free identifier |
| `name` | `""` | Display name (also drives the output slug) |
| `kind` | `investment` | `investment` (aliases btl/rental/let), `primary` (residence/ppr/home), `owned_outright` (outright/owned) |
| `mortgage` / `tax` / `valuation` | from kind | Per-module override (`true`/`false`); `*_enabled` spellings also read |

Kind defaults: investment = mortgage on, tax on, valuation on; primary =
mortgage on, tax off, valuation on; owned_outright = mortgage off, tax off,
valuation on.

### `loan` (mortgage properties)
| Key | Required | Default | Notes |
| --- | --- | --- | --- |
| `lender` | recommended | - | Key into `<data>/lenders/` |
| `drawdown_amount` | yes | - | New money advanced |
| `drawdown_date` | yes | - | Value date / loan start |
| `total_term_months` | yes | - | Contractual term |
| `property_value` | yes | - | Valuation at drawdown (LTV) |
| `property_growth_pa` | no | `0` | Decimal (`0.03`) or percent (`3`) |
| `repayment_day` | no | `1` | Day of month 1-31 or `month_end` (used when no bank payment exists) |
| `first_payment_date` | yes | - | Anchors the projected schedule |
| `maturity_date` | no | - | Optional explicit maturity |
| `contracts` | yes | - | List, see 3.2 and below |

`loan.contracts[]`:

| Key | Required | Notes |
| --- | --- | --- |
| `id` | yes | Contract label |
| `start_date` / `end_date` | yes / last only | Contiguous dates; only the last may be `null` |
| `rate` | yes | Decimal per annum (`0.0365`) |
| `rate_type` | no | `fixed` (default) or `variable` |
| `instalment` | first contract | Agreed monthly payment; `null` = recalculate a PMT at a refix |
| `standing_overpayment` | no | `amount`, `start_date`, `end_date`, `note` |
| `payment_events` | no | `type` (`payment_holiday`), `start_date`, `end_date`, `treatment` (`interest_only` / `full_deferral`), `note` |

### Other blocks
| Key | Meaning |
| --- | --- |
| `strategy_at_refix` | `RecalculatePayment` (default). Behaviour at a contract boundary with no stated instalment |
| `lump_sums` | One-off overpayments: list of `{date, amount}` |
| `bank.merge_standing_extra_into_payment` | `auto` (default) / `true` / `false`: fold the standing extra into an existing bank payment |
| `bank.posting_order` | `debit_then_post` (default) or `post_then_debit` |
| `reconcile.ok_abs_eur` | Tolerance for a model-vs-bank row to read OK (default `0.01`) |
| `reconcile.snapshots` | List of `{date, balance}` portal snapshots |
| `output.write_excel` / `write_csv` / `include_daily_events` | Booleans, all default `true` |
| `output.currency` | ISO code, default `EUR` (sets the workbook money format and the rollup grouping) |
| `output.csv_subdir` | CSV sub-folder name, default `csv`; empty string = flat layout |
| `modelling.end_date` | Modelling horizon (required for an owned-outright property) |
| `modelling.day_count` | `ACT/365` (informational; the accrual divisor is /365) |
| `tax.enabled` | Turn the Form 11 tax outputs on/off |
| `tax.tenancy_file` | Tenancy file name beside `inputs.yaml` (default `tenancy.local.yaml`) |
| `tax.deductible_percentage_by_year` | `{default: 1.0, <year>: <pct>}` scaling the allowable interest |
| `tax.audit.write_monthly` | Write the month-level tax audit (default `true`) |
| `attribution.payment_unattributed_ok_abs_eur` | Difference tolerance (default `0.01`) |
| `valuation` | Owned-outright block, see 3.3 |
| `loan.valuation_blocks` | Revaluation blocks `{start, value, growth_pa}` for a mortgage property |

## 5. Keys that do nothing (yet), are retired, or are simply wrong

`tools.doctor` lists these for your file so a setting that looks active is
never a surprise. The bundled samples and templates carry none of these keys.

**Unknown blocks and keys fail fast.** The loader rejects a block or key it does
not recognise and names it in the error (`<key>: unknown key ...`), so a typo
can never be silently ignored. Check a file before a run with
`python -m tools.doctor`.

**Retired legacy keys still load, with a warning.** A half-migrated file keeps
working, but the loader prints a deprecation warning naming the replacement:

| Key | Replace with |
| --- | --- |
| `loan.overpayment_cap_pct` | Nothing: the cap comes from the lender profile (`lenders/<lender>.local.yaml`) |
| `rate_blocks` | `loan.contracts` |
| `overpay_rules` | `loan.contracts[].standing_overpayment` |
| `contractual_ladder` (root or `loan`) | `loan.contracts[].instalment` |
| `meta.mode` | `meta.kind` |
| `loan.property_price` | `loan.property_value` |
| `loan.principal_at_drawdown` | `loan.drawdown_amount` |
| `loan.known_first_payment` | `loan.contracts[0].instalment` |
| `loan.repayment_day_default` | `loan.repayment_day` |

**Parsed but not applied / not read (notes, harmless):**

| Key | Status |
| --- | --- |
| `bank.day_count`, `bank.rounding_decimals`, `bank.interest_posting_rule` | Not read |
| `bank.payment_holidays` | Parsed and validated, not yet applied to the schedule |
| `output.locale` | Recorded, not used for formatting |
| `tax.jurisdiction`, `tax.use_posting_date_for_year`, `tax.deductible_windows` | Not read |
| `contracts[].follow_on`, `contracts[].overpayment_cap_override`, `contracts[].breakage_override` | Parsed, not yet applied |

## 6. Command cheat-sheet

The short route is the unified command (`python -m mortflow <command>`); the
underlying `python -m tools.<name>` commands behave the same and remain
available.

| Goal | Command |
| --- | --- |
| Point at your data (once) | `python -m mortflow setup --data <dir> --out <dir>` |
| See where mortflow will read/write | `python -m mortflow setup --check` |
| Check the inputs before a run | `python -m mortflow check` (or `python -m tools.doctor --portfolio <path>`) |
| Add a property | `python -m mortflow new-property --name "Flat 2" --kind investment` |
| Create the Excel input workbook | `python -m mortflow workbook template` (then fill the yellow cells) |
| Run everything (baseline + portfolio + run record) | `python -m mortflow run` (prints a per-property recap) |
| Windows one-click update | double-click `run.bat` (`run.bat menu` for the numbered menu; `run.bat check`, `run.bat open`, `run.bat setup`, `run.bat app` for one step) |
| Open the plain-English results page | `python -m mortflow open` |
| Run one property | `python -m mortflow run --stage portfolio --only "Property A"` |
| Rollup only | `python -m tools.portfolio` (defaults to the configured portfolio) |
| Contract-only baseline | `python -m mortflow baseline --strict-baseline` |
| Single property, low level | `python -m src.engine --inputs <inputs.yaml> --actuals <actuals.csv> --out <dir>` |
| Bundled sample | `run_sample.bat` (Windows) or `python -m tools.pipeline` with no config |

## 7. Typical errors and what they mean

| Message | Fix |
| --- | --- |
| `no portfolio file at ...` (doctor, exit 2) | Point `--data` at the folder that holds `portfolio.yaml` |
| `mortgage module is enabled but the 'loan' block is missing` | Add `loan:` or set the kind to `owned_outright` |
| `the 'contracts' array is present but empty` | Add at least one contract, or remove `contracts` if using the legacy schema |
| `contracts are not contiguous: ... expected ... to start ...` | Make each contract start the day after the previous one ends |
| `contract 'X' has no end_date but is not the last contract` | Only the final contract may be open-ended |
| `Unknown property kind '...'` | Use `investment`, `primary` or `owned_outright` (or an alias) |
| `repayment_day ... is not a day of month or 'month_end'` | Use `1`-`31` or `month_end` |
| `valuation-only run needs a positive base value and a base date` | Add `valuation.base_value` and `valuation.base_date` |
| `valuation-only run needs a modelling horizon` | Add `modelling.end_date` |
| `lender profile '...' not found under ...` | Add `<data>/lenders/<lender>.local.yaml` or fix `loan.lender` |
| `--actuals is required for a mortgage-enabled property` | Pass `--actuals` or list `actuals:` in `portfolio.yaml` |
| `<key>: unknown key ... Fix the key name or remove it` | Correct or remove the key (section 5); run `python -m tools.doctor` to list it |
| `actuals.csv is missing column(s) ...` (doctor) | Export the bank feed with `date`, `type`, `amount` columns |
| `tax is enabled but no tenancy file exists` (doctor) | Add `tenancy.local.yaml` beside `inputs.yaml` or set `tax.enabled: false` |

## 8. Privacy

Your real data belongs outside Git: keep it in a private folder (or the
git-ignored `data/`) and never commit addresses, identifiers, `*.local.yaml`
files or outputs. See `docs/privacy.md` for the rules and the audit command.



