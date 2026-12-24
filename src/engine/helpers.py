# src/engine/helpers.py
"""Generic date and numeric helpers for the mortgage engine.

Finance-readable summary
------------------------
This module is the small toolbox of date and arithmetic helpers the engine
leans on. It runs before any mortgage logic and does not, by itself, produce a
final reported number. What it guarantees is the plumbing: every date becomes a
real calendar date, month-ends and payment days are always valid, the monthly
payment formula (PMT) behaves like a bank spreadsheet, the day-count divisor
matches the loan's interest convention, and a growth assumption is read the same
way (whole percent or decimal) everywhere it is used. If any of these were
wrong, every downstream figure (interest, balance, LTV) would silently inherit
the error, so keeping this layer clean protects the whole model.

Technical summary
-----------------
Pure, mortgage-unaware functions: date normalisation, month arithmetic, an
Excel-style PMT, the day-count divisor, the growth-input normaliser, and a
filesystem slug. No project state lives here, which keeps the module a safe
dependency-free leaf.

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
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pandas as pd


def ensure_date(x) -> date:
    """Return a :class:`datetime.date` regardless of the input type.

    Finance note: dates arrive as text, spreadsheet timestamps, or YAML values.
    Pinning them all to one true calendar date up front is what stops a payment
    or interest posting from later landing on the wrong day and shifting the
    final numbers.

    The project routinely deals with ``datetime``, ``pandas`` and YAML sourced
    values.  Normalising everything to a native ``date`` early keeps downstream
    code free from type-guarding clutter.
    """
    if isinstance(x, date):                 # already a native date: pass through
        return x
    if isinstance(x, pd.Timestamp):         # pandas timestamp: drop the time part
        return x.date()
    # Fall back to parsing an ISO yyyy-mm-dd string (YAML/CSV sourced value).
    return datetime.strptime(str(x), "%Y-%m-%d").date()


def try_ensure_date(x) -> date | None:
    """Return a :class:`datetime.date` for ``x``, or None when it cannot be read.

    Finance note: the KPI layer and the portfolio rollup read dates out of CSVs
    and configs where a missing or malformed value should read as "unknown"
    rather than stop the run. This is the lenient sibling of ``ensure_date``
    (which stays strict for the engine's own paths): it also accepts a
    ``datetime``/pandas timestamp and a YYYY/MM/DD spelling, and degrades a bad
    value to None instead of raising.

    Technical note: the single home for the lenient rule that used to exist as
    two private copies (``metrics._to_date`` and ``tools/portfolio._to_date``).
    """
    if x is None:
        return None
    if isinstance(x, datetime):
        # datetime (and pandas' Timestamp) carry a time part; keep just the day.
        return x.date()
    if isinstance(x, date):
        return x
    # pandas hands a missing CSV value over as NaN; treat it as "unknown".
    if isinstance(x, float) and pd.isna(x):
        return None
    try:
        # Accept 'YYYY-MM-DD' or 'YYYY/MM/DD'.
        return datetime.strptime(str(x).replace("/", "-"), "%Y-%m-%d").date()
    except Exception:
        pass
    ts = pd.to_datetime(x, errors="coerce")
    if pd.isna(ts):
        return None
    return ts.date()


def ym_int(d: date) -> int:
    """Return a ``YYYYMM`` integer that is convenient for joins/grouping.

    Finance note: many monthly totals (interest, payments) are grouped by
    calendar month. Turning a date into a single 202403-style number makes those
    monthly groupings exact and fast.
    """
    return d.year * 100 + d.month


def eom(d: date) -> date:
    """Return the calendar month-end for ``d``.

    Finance note: interest is posted at month-end when the bank gives no explicit
    posting date, so a correct month-end keeps interest in the right month and
    therefore the right tax year.
    """
    nm = d.replace(day=28) + timedelta(days=4)   # jump safely into the next month
    return nm - timedelta(days=nm.day)            # step back to this month's last day


def month_index(d0: date, d: date) -> int:
    """Return the 1-based number of months between ``d0`` and ``d``.

    Finance note: the rate schedule and payment recalculations are keyed off
    "month 1, month 2, ..." from drawdown, so this index decides which interest
    rate and payment apply in a given month.
    """
    return (d.year - d0.year) * 12 + (d.month - d0.month) + 1


def clamp_day(y: int, m: int, day: int) -> date:
    """Clamp ``(y, m, day)`` to that month's last valid day.

    Finance note: a standing payment day such as "the 31st" does not exist in
    every month. Clamping to the real month-end keeps projected payment dates
    valid so payments are not silently dropped.

    This protects against invalid dates such as 31 February when we need to
    project payment dates into future months.
    """
    last = eom(date(y, m, 1)).day
    return date(y, m, min(day, last))


def pmt(rate_m: float, n_months: int, pv: float) -> float:
    """Excel-like PMT (end-of-period) returning a positive payment amount.

    Finance note: this is the standard mortgage repayment formula. When a rate
    changes and the bank recalculates the instalment, this is the number it
    targets, so it feeds the projected payment in every scheduled month.
    """
    if n_months <= 0:                  # no remaining term: repay the whole balance
        return abs(pv)
    if abs(rate_m) < 1e-12:            # zero-rate: simply spread principal evenly
        return pv / n_months
    r = rate_m
    return pv * (r / (1 - (1 + r) ** (-n_months)))


def day_count_divisor(label: str) -> float:
    """Return the divisor implied by the day-count convention string.

    Finance note: daily interest is balance * rate / divisor. Choosing 360 vs
    365 changes every day's interest, so this mapping must match the loan
    contract.
    """
    lab = (label or "ACT/365").upper()
    if lab in {"ACT/360", "30/360"}:
        return 360.0
    return 365.0


def growth_to_decimal(g) -> float:
    """Normalise an annual growth input to a decimal per annum.

    Finance note: an analyst may type growth as ``5`` (meaning 5%) or as
    ``0.05``. Standardising to a decimal keeps the property-value path correct
    regardless of how the assumption was entered. This is the single source of
    truth for that rule: the schema loader, the valuation module, and the CLI
    summary all call it so the same number is produced everywhere.
    """
    # Coerce defensively: growth arrives from YAML/CSV as a string, number, or
    # None, so a bad value must degrade to "no growth" rather than raise.
    try:
        g = float(g or 0.0)
    except Exception:
        g = 0.0
    # A value above 1.0 is read as a whole percent (5 -> 0.05); 0.05 stays as is.
    return (g / 100.0) if g > 1.0 else g


def slugify(name: str) -> str:
    """Turn a property name into a filesystem-safe slug.

    Finance note: the slug is the per-property identity used both for the output
    sub-folder and for the workbook file name (for example 'Property A' ->
    'property-a', so the workbook is 'property-a_model.xlsx'). Centralising it
    here means the folder slug and the workbook slug are produced by one
    function and can never drift apart.
    """
    # Lower-case and trim so 'Property A' and ' property a ' resolve the same.
    s = (name or "").strip().lower()
    # Replace every separator or punctuation mark with a hyphen so the result is
    # safe as a file and folder name on every platform.
    for ch in [' ', '/', '\\', ',', '.', "'", '"', '&', '(', ')', '[', ']', ':', ';', '|', '?', '!']:
        s = s.replace(ch, '-')
    # Collapse any run of hyphens left by adjacent separators into a single one.
    while '--' in s:
        s = s.replace('--', '-')
    # Trim leading/trailing hyphens so the slug never starts or ends with one.
    return s.strip('-')