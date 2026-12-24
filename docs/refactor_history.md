# Refactor history

This file keeps the historical narration that used to sit inside the module
docstrings of the codebase: the "Phase N / Sx note" paragraphs recording how
each module or behaviour arrived. The code itself now carries only its
finance-readable summary, its technical summary, and any maintenance notes, so a
reader sees the current contract without wading through the history.

Each section below is the text exactly as it stood in the module docstring,
listed in file order. This is history, not a live contract: where this file and
the code disagree, the code and its tests are right.


## src/engine/__init__.py

Phase 5 / S1 note: structural only. No behaviour change.

## src/engine/calendar_ie.py

Phase 10 / S4 note: new module. Wiring the profile's payment_date_convention
(modified_following) into the projected payment date is the one deliberate
behaviour change of Phase 10; it moves the Property A golden once, which S4
re-baselines.

## src/engine/helpers.py

Phase 5 / S1 note: this file was lifted verbatim out of the original
``src/engine.py`` "Helpers" section. Behaviour is unchanged; only the module
header, per-function finance notes, and the stderr status line were added.

Phase 5 / S6 note: ``growth_to_decimal`` was added here as the single home for
the whole-percent-vs-decimal rule that previously existed as three copies
(``_growth_to_decimal`` in valuation.py, ``_to_dec`` inside
``schema.load_inputs``, and an inline coercion in __main__.py). Behaviour is
identical; the duplicates now call this one function.

Phase 8 / S2 note: ``slugify`` was added here as the single home for the
property-name-to-slug rule. The output folder name and the per-property
workbook name (``<slug>_model.xlsx``) are now both derived from this one
function, so the file and its folder can never disagree. The logic is identical
to the slug that ``tools/portfolio.py`` used before, which is repointed to this
one in the same session.

## src/engine/monthly.py

Phase 5 / S3 note: lifted verbatim out of ``simulate.py``. Behaviour is
unchanged; only the module location and imports differ. The golden master
still reads 46 passed, 2 skipped, plus the S1 characterization test.

Phase 7 / S2 note: ``build_monthly_schedule`` takes one extra collector,
``month_contractual`` (the agreed or projected contractual instalment per
month, computed read-only in the daily loop), and emits it as the new
``contractual_payment`` column. This is additive: it adds a single column and
leaves every existing column and value unchanged, so the golden master diffs
to exactly that one new column.

Phase 7 / S3 note: ``build_monthly_schedule`` now emits the principled
attribution split on top of the S2 baseline: ``total_paid`` (the full monthly
debit), ``overpayment`` (the agreed standing extra from ``overpay_rules``),
``payment_unattributed`` (the explicit Difference residual), and the
``overpayment_mismatch`` reconciliation flag. The split is derived entirely
from figures the daily loop already settled, so every conserved quantity (total
paid, interest, principal, balance, payoff) stays byte-identical to v1.7.0; only
the agreed-terms split is new and the merge flag no longer decides it. A
dedicated tolerance, ``payment_unattributed_ok_abs_eur`` (default one cent),
governs the mismatch flag.

Phase 7 / S4 note: the monthly schedule now emits the final attribution
vocabulary. ``contractual_payment`` is renamed to ``contractual``,
``lump_amount`` to ``lump``, and ``payment_unattributed`` to ``difference``;
``overpayment`` and ``total_paid`` keep their S3 names. The legacy
``payment_amount`` and ``extra_amount`` columns are retired: they were the
merge-flag-dependent split that the principled contractual / overpayment /
difference attribution now wholly supersedes. This is a pure rename plus the
removal of those two duplicated columns; every retained figure (total paid,
interest, principal, balance, payoff) stays byte-identical to S3, and only the
column names and the two dropped columns change.

Phase 10 / S2 note: the rate lookup and the recurring overpayment are repointed
onto the date-based contracts model. ``rate_lookup_for(inputs)`` builds the
month-to-rate lookup from each contract's start_date/end_date (converted to
1-based model months from drawdown), and ``month_tables`` expands each
contract's ``standing_overpayment`` date window into the per-month recurring
extra. Both keep a legacy fallback: a file with no contracts still reads
``rate_blocks`` and ``overpay_rules`` exactly as before, so the still-legacy
Property B/C samples stay byte-identical. Property A (converted to contracts)
reproduces its retired rate windows and its month-17 / EUR200 standing extra
exactly, so the Property A golden does not move.

Phase 12 / S1 note: ``build_monthly_schedule`` takes one more collector,
``month_cap_allowance`` (the per-payment BOI overpayment-cap allowance in euro
resolved read-only in the daily loop from the contract in effect), and emits it
as the new ``overpayment_cap_allowance_eur`` column. Additive: it adds a single
column and changes no existing column or value, so the golden master diffs to
exactly that one new column (re-baselined at S3). A month with no resolvable
allowance carries a null, distinct from a real zero.

Phase 12 / S2 note: three more additive columns join the schedule beside the S1
allowance, and no collector or signature changes because all three derive from
figures the assembly already has. ``overpayment_cap_headroom_eur`` is that
month's allowance minus the month's recognised voluntary overpayment (the Phase
7 ``overpayment`` figure). The basis is per payment, not cumulative across a
year, because the BOI cap does not roll over and has no calendar reset, so each
month is measured against its own allowance. ``overpayment_cap_flag`` labels the
month ok / approaching / breached via ``overpayment_cap_flag`` using the single
``OVERPAYMENT_CAP_APPROACHING_THRESHOLD`` constant, so the amber trip point is
retuned in one place. ``overpayment_cumulative_eur`` is a lifetime running total
of the recognised voluntary overpayment, emitted for context only and never fed
back into the headroom or the flag. Both cap figures are null in months with no
resolvable allowance, keeping "unknown" distinct from a real zero. Additive:
three new columns, no conserved figure moves, re-baselined at S3.

## src/engine/profile.py

Phase 10 / S1 note: new module, introduced additively alongside the existing
schema. Nothing in the engine consumes a resolved profile yet; load_inputs
attaches one only when a loan carries a lender key, which no committed sample
does until S2. See docs/lender_profile.md and docs/contract_data_model.md
Section B.

## src/engine/reconcile.py

Phase 5 / S4 note: pure relocation. The join keys, the diff direction (model
minus bank), and the tolerance defaults are unchanged. The roughly EUR 300
accepted model-vs-bank gap is data, not logic, and is untouched here. The
golden master still reads 46 passed, 2 skipped, plus the S1 characterization
test.

## src/engine/report.py

Phase 5 / S1 note: lifted verbatim out of the original ``src/engine.py`` \"XLSX
helpers\" and \"Portal-style Summary metrics\" sections. Behaviour is unchanged;
only the module header, per-function finance notes, and the stderr status line
were added.

Phase 6 / S4 note: currency formatting is now data-driven. ``money_number_format``
maps an ISO currency code to the Excel money mask, and ``_format_sheet`` takes an
optional ``money_format`` argument. Both default to the original euro mask
(``€#,##0.00``), so every pre-S4 caller and the locked outputs are unchanged; the
CLI and the valuation-only path pass the currency-derived mask so the ``output``
block's ``currency`` knob is honoured in one place.

Phase 10 / S2 note: the portal metric's interest re-accrual is repointed onto
the contracts model. It now calls ``rate_lookup_for(inputs)`` (contracts, with a
rate_blocks fallback) instead of ``build_rate_lookup(inputs.rate_blocks)``.
Contracts reproduce the same per-month rate, so the portal principal and
year-to-date interest are byte-identical. ``day_count`` stays sourced from
``inputs.day_count``; sourcing it from the lender profile is deferred to a later
session so the golden accrual divisor does not move here.

## src/engine/simulate.py

Phase 5 / S5 note: ``run_engine`` was thinned into an orchestrator and the
daily loop (plus its setup) was extracted into ``_simulate_daily`` returning a
``DailyRunResult``. Pure relocation: the daily accrual, the pre/post-debit
interest posting order, the Payment/Extra/Lump debit application, and the
final-payment trim are byte-for-byte the same lines, only moved. No behaviour
change; the golden master and the S1 characterization test stay green.

Phase 7 / S2 note: an additive contractual-baseline column is computed here.
On each payment day the loop records the contractual instalment agreed for that
month into a new ``month_contractual`` collector: the agreed ladder amount
(from the Phase 7 / S1 schema) where the bank has confirmed a step, otherwise
the model's projected scheduled payment (the same ``payment_for_month`` value
the engine already uses). This is strictly read-only with respect to the loan
maths: it never touches the balance, the debit applied, the carried-forward
base payment, or the interest posting, so every existing figure (total paid,
interest, principal, balance, payoff) stays byte-identical to v1.7.0. The value
is threaded through ``DailyRunResult`` to ``build_monthly_schedule``, which
emits it as the new ``contractual_payment`` monthly column.

Phase 10 / S2 note: the rate path and the instalment are repointed onto the
date-based contracts model. ``_simulate_daily`` now takes its rate lookup from
``rate_lookup_for(inputs)``, and ``payment_for_month`` reads the contract in
effect: a contract that states an ``instalment`` carries it, and a refix (a new
contract start month) with no stated instalment recomputes the PMT over the
remaining term, exactly as the retired rate-block refix did. The
contractual-baseline capture prefers the in-effect contract's stated
instalment. Every branch keeps a legacy fallback (rate_blocks,
known_first_payment, and the contractual_ladder) for files with no contracts,
so the still-legacy Property B/C samples are unchanged and Property A's schedule
is byte-identical to the pre-migration model.

Phase 12 / S1 note: the daily loop now also captures the per-payment BOI
overpayment-cap allowance in euro. On each payment day it resolves
``overpayment_cap_for_contract(inputs.profile, contract_in_effect)`` (the Phase
10 reference-only resolver: max(percent * instalment, floor_eur) under the rule
in force on the contract start_date) into a new ``month_cap_allowance``
collector, threaded through ``DailyRunResult`` to ``build_monthly_schedule``,
which emits it as the additive ``overpayment_cap_allowance_eur`` monthly column.
This is read-only with respect to the loan maths: it never touches the balance,
the debit applied, the carried-forward base payment, or the interest posting, so
every existing figure stays byte-identical to v2.1.0. The allowance follows the
active contract, so it steps at a refix (Property B B2 -> B3). A month with no
resolvable allowance (no profile, no stated instalment, or no cap rule in force)
records None, kept distinct from a real zero. The new column shifts the golden
fixtures by exactly that one column, re-baselined at S3.

## src/engine/valuation.py

Phase 5 / S2 note: lifted verbatim out of ``src/engine/simulate.py``. Behaviour
is unchanged; only the module header and a stderr status line are new. The 46
passed, 2 skipped golden master plus the S1 characterization test stay green.

Phase 5 / S6 note: the local ``_growth_to_decimal`` was removed and replaced by
the shared ``helpers.growth_to_decimal`` so the whole-percent-vs-decimal rule
has a single definition across the package. Behaviour is identical.

## src/engine/valuation_only.py

Phase 6 / S3 note: new module. The CLI (``src/engine/__main__.py``) branches to
``run_valuation_only`` when ``meta.mortgage_enabled`` is False, so a no-mortgage
property runs end to end instead of crashing in the loan engine. Mortgage-
bearing properties never enter this path and are byte-for-byte unchanged.

Phase 6 / S4 note: the writer now honours the parsed ``output`` block. ``write_csv``
gates ``valuation_schedule.csv``; ``write_excel`` gates the workbook; ``currency``
selects the money mask via ``report.money_number_format``. ``include_daily_events``
does not apply because there is no daily event log on this path. Every default is
on with euro formatting, so a default valuation-only run is identical to S3.

Phase 8 / S2 note: the workbook is renamed to ``<slug>_model.xlsx`` (the slug
from ``helpers.slugify``, the same one the output folder uses) instead of the
generic ``valuation_outputs.xlsx``, and the Summary sheet is moved to the front
so it leads the Valuation sheet. These are file-name and tab-order changes only;
the value-over-time figures are unchanged.

Phase 8 / S3 note: the value-over-time CSV (``valuation_schedule.csv``) is now
written into the ``output.csv_subdir`` sub-folder (default ``csv``) rather than
beside the workbook, matching the mortgage path. The workbook stays at the
property root; an empty ``csv_subdir`` restores the flat layout. The figures are
unchanged.

Phase 11 / S2 note: an optional ``cost_basis_value`` (and ``cost_basis_note``) on
the ``valuation`` block records what the property actually cost to acquire,
purely as a reference figure. It is never read by ``property_value_on``, so a
config that omits it produces byte-identical ``property_value`` figures to
before. When present, it is repeated on every row of ``valuation_schedule.csv``
as ``cost_basis_value`` and ``unrecoverable_acquisition_cost`` (cost basis minus
the modelled base value), and the same two figures land on the workbook Summary
sheet, so a reader of only the outputs never loses the acquisition-cost gap a
net-realisable-value valuation basis does not recover.

## tools/baseline.py

Phase 6 / S5 note: a no-mortgage, owned-outright property has no loan and no
actuals file, so there is nothing to baseline. Such a property is skipped here;
its value over time is produced by the engine's valuation-only path and rolled
up by tools/portfolio.py instead. Without this skip the loop would raise
KeyError on the missing actuals path and take the whole run down with it.

Phase 8 / S3 note: the three frozen baseline CSVs (``baseline_monthly.csv``,
``baseline_reconcile.csv``, ``baseline_events_daily.csv``) are now written into
the property's ``output.csv_subdir`` sub-folder (default ``csv``) rather than
beside the KPI workbook, matching the engine's writer paths. The
``baseline_kpis.xlsx`` and the ``baseline.effective.inputs.yaml`` snapshot stay
at the property root. CSV contents are unchanged, so the golden master (which
compares CSV values) stays green; only the paths moved.

Phase 10 / S3 note: the strict-baseline sanitiser now also strips each
contract's ``standing_overpayment``. When Property A was converted to the
contracts schema in S2, its recurring +EUR200/month overpayment moved off the
top-level ``overpay_rules`` and onto ``loan.contracts[].standing_overpayment``,
so clearing ``overpay_rules`` alone no longer produced a contract-only strict
baseline. Stripping the per-contract window restores exact equivalence with the
pre-migration strict baseline (which stripped that same extra via
``overpay_rules``). The legacy ``overpay_rules`` clear and the merge-off line are
kept so a strict baseline of a still-legacy property (B/C) is unchanged. Note
the golden master builds the baseline non-strict, so this change moves no locked
fixture.

## tools/portfolio.py

Phase 11 / S3 note: the interim guard is replaced with a permanent design. Two
columns are added: currency (the property's reporting currency) and
native_value (the property's value in that currency, always populated).
property_value stays euro-only, blank for a non-euro property, so it can always
be summed safely on its own. The only currency-safe total the runner produces
is grouped by currency (see build_currency_totals), written to
portfolio_totals_by_currency.csv and a second workbook sheet: the EUR row
aggregates Property A and B; the PKR row is Property C alone. Engine maths is
still untouched; this remains a read-and-aggregate layer only.

Phase 12 / S2 note: the rollup surfaces the live-position overpayment-cap state
for each mortgage property. Three columns are read straight off the current
monthly snapshot row (the same row the other live figures use):
overpayment_cap_allowance and overpayment_cap_headroom (both euro, taken from
the monthly overpayment_cap_allowance_eur / overpayment_cap_headroom_eur
columns) and overpayment_cap_flag (the ok / approaching / breached label the
engine already computed, so the rollup never re-derives the threshold). They sit
immediately after current_overpayment, moving the locked column set from 18 to
21. A valuation-only property has no loan and so leaves all three blank (the
reindex fills them). Engine maths is untouched; this stays a read-and-aggregate
layer.
