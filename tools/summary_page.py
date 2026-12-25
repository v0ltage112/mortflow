# tools/summary_page.py
"""Write the one-page plain-English results summary (``start_here.html``).

Finance-readable summary
------------------------
Every portfolio run also writes one simple web page into the output folder. It
opens in any browser, works offline, and uses everyday words instead of
column names. Each property gets a card with six big figures (what you owe,
what it is worth, loan compared to value, monthly payment, when it finishes,
and the overpayment-limit check), plus a plain line saying whether the bank
records match the model. Links open the full Excel workbook and the monthly
CSV. Nothing here calculates a number: every figure is read from the rollup
row that already exists, so the HTML can never disagree with the CSV.

Technical summary
-----------------
``render_summary_page(entries, totals)`` is pure (dicts in, HTML string out);
``write_summary_page`` writes it to ``<out>/start_here.html``. One HTML file,
inline CSS, no external requests, light and dark mode, responsive.
"""
from __future__ import annotations

from datetime import date
from html import escape
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence

from src.paths import BASELINE_DIRNAME, PORTFOLIO_OUT_DIRNAME

PAGE_FILENAME = "start_here.html"
GUIDE_FILENAME = "README.txt"

_CURRENCY_SYMBOLS = {"EUR": "€", "GBP": "£", "USD": "$"}

_KIND_LABELS = {
    "investment": "Rented out (investment)",
    "primary": "Your home",
    "owned_outright": "Owned outright",
}


def _money(value, currency: str) -> str:
    """Format a figure in its own currency, or say it does not apply."""
    if value is None:
        return "not applicable"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return escape(str(value))
    code = (currency or "EUR").strip().upper()
    symbol = _CURRENCY_SYMBOLS.get(code)
    if symbol:
        return f"{symbol}{number:,.2f}"
    return f"{code} {number:,.2f}"


def _pct(value) -> str:
    """Format a decimal ratio as a percentage, or say it does not apply."""
    if value is None:
        return "not applicable"
    try:
        return f"{float(value) * 100:.1f}%"
    except (TypeError, ValueError):
        return "not applicable"


def _day(value) -> str:
    """Format a date-ish value as an ISO date, or 'not known'."""
    if value is None or value == "":
        return "not known"
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    return escape(text) if text else "not known"


def _kind_label(kind: str) -> str:
    """Return the everyday label for a property kind."""
    return _KIND_LABELS.get((kind or "").strip().lower(), escape(kind or "Property"))


def _cap_status(entry: Dict) -> Optional[Dict[str, str]]:
    """Return the overpayment-limit sentence for a property, or None."""
    flag = entry.get("cap_flag")
    if not flag:
        return None
    currency = entry.get("currency", "EUR")
    headroom = entry.get("cap_headroom")
    if flag == "ok":
        text = "Within the overpayment limit."
        if headroom is not None:
            text += f" About {_money(headroom, currency)} of room this month."
        return {"cls": "ok", "title": "Overpayment limit", "text": text}
    if flag == "approaching":
        text = "Close to the overpayment limit this month."
        if headroom is not None:
            text += f" About {_money(headroom, currency)} of room left."
        return {"cls": "warn", "title": "Overpayment limit", "text": text}
    if flag == "breached":
        text = "Over the overpayment limit this month."
        if headroom is not None:
            text += f" Over by about {_money(abs(float(headroom)), currency)}."
        return {"cls": "bad", "title": "Overpayment limit", "text": text}
    return None


def _bank_status(entry: Dict) -> Optional[Dict[str, str]]:
    """Return the plain sentence comparing the model with the bank, or None."""
    check = entry.get("bank_check") or {}
    status = check.get("status")
    if not status or status == "none":
        return None
    currency = entry.get("currency", "EUR")
    worst = check.get("worst")
    tolerance = check.get("tolerance")
    if status == "ok":
        return {
            "cls": "ok",
            "title": "Bank check",
            "text": (
                f"Bank records match the model. Biggest gap {_money(worst, currency)} "
                f"(your tolerance is {_money(tolerance, currency)})."
            ),
        }
    return {
        "cls": "warn",
        "title": "Bank check",
        "text": (
            f"Worth a look: the biggest gap between bank and model is "
            f"{_money(worst, currency)} (your tolerance is {_money(tolerance, currency)})."
        ),
    }


_STYLE = """
:root {
  --paper: #f5f0e6;
  --paper-2: #efe7d7;
  --card: #fffdf7;
  --ink: #1c2b25;
  --muted: #5c6b63;
  --line: #d9cfbb;
  --accent: #0f5a43;
  --accent-soft: #dfeee6;
  --ok: #1c6b48;
  --ok-bg: #e2f0e7;
  --warn: #8a5a00;
  --warn-bg: #f8ecd2;
  --bad: #9b2f2f;
  --bad-bg: #f7e0de;
  --shadow: 0 1px 0 rgba(28, 43, 37, .08), 6px 8px 0 rgba(28, 43, 37, .07);
  --serif: "Iowan Old Style", "Palatino Linotype", Palatino, Georgia, serif;
  --sans: "Avenir Next", "Segoe UI", system-ui, -apple-system, sans-serif;
}
@media (prefers-color-scheme: dark) {
  :root {
    --paper: #101614;
    --paper-2: #16201c;
    --card: #1a2420;
    --ink: #ece6d8;
    --muted: #9dab9f;
    --line: #2f3d36;
    --accent: #67c79e;
    --accent-soft: #1f3329;
    --ok: #7fd3a6;
    --ok-bg: #1d3328;
    --warn: #e3ac55;
    --warn-bg: #352a16;
    --bad: #ef8f8f;
    --bad-bg: #3a1f1e;
    --shadow: 0 1px 0 rgba(0, 0, 0, .4), 6px 8px 0 rgba(0, 0, 0, .35);
  }
}
* { box-sizing: border-box; }
html { background: var(--paper); }
body {
  margin: 0;
  color: var(--ink);
  font-family: var(--sans);
  font-size: 16px;
  line-height: 1.5;
  background:
    radial-gradient(1200px 600px at 85% -10%, var(--paper-2), transparent 70%),
    repeating-linear-gradient(0deg, transparent 0 39px, rgba(28, 43, 37, .035) 39px 40px),
    var(--paper);
}
.page { max-width: 1080px; margin: 0 auto; padding: 40px 22px 64px; }
.masthead { border-bottom: 2px solid var(--ink); padding-bottom: 18px; margin-bottom: 26px; }
.brand {
  margin: 0 0 6px; font-family: var(--serif); letter-spacing: .18em;
  text-transform: uppercase; font-size: 13px; color: var(--accent);
}
h1 { margin: 0; font-family: var(--serif); font-weight: 600; font-size: clamp(30px, 5vw, 46px); line-height: 1.08; }
.meta { margin: 8px 0 0; color: var(--muted); font-size: 14px; }
h2 { font-family: var(--serif); font-weight: 600; margin: 0; font-size: 23px; }
.totals { display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 14px; margin-bottom: 30px; }
.total {
  background: var(--card); border: 1px solid var(--line); border-radius: 12px;
  padding: 14px 16px; box-shadow: var(--shadow);
}
.total .code {
  display: inline-block; font-size: 11px; letter-spacing: .14em; text-transform: uppercase;
  color: var(--accent); background: var(--accent-soft); border-radius: 999px; padding: 2px 9px; margin-bottom: 6px;
}
.total strong { display: block; font-family: var(--serif); font-size: 26px; font-variant-numeric: tabular-nums; }
.total span.line { display: block; color: var(--muted); font-size: 13px; margin-top: 3px; font-variant-numeric: tabular-nums; }
.cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(330px, 1fr)); gap: 22px; }
.card {
  background: var(--card); border: 1px solid var(--line); border-radius: 14px;
  padding: 20px 20px 16px; box-shadow: var(--shadow); position: relative;
}
.card::before {
  content: ""; position: absolute; left: 0; top: 18px; bottom: 18px; width: 4px;
  background: var(--accent); border-radius: 0 3px 3px 0; opacity: .8;
}
.card-head { display: flex; justify-content: space-between; gap: 12px; align-items: flex-start; padding-left: 10px; }
.kind { margin: 4px 0 0; color: var(--muted); font-size: 13.5px; }
.stamp {
  font-size: 11.5px; letter-spacing: .12em; text-transform: uppercase; color: var(--muted);
  border: 1px solid var(--line); border-radius: 999px; padding: 3px 10px; white-space: nowrap;
}
.stats {
  display: grid; grid-template-columns: 1fr 1fr; gap: 4px 18px;
  margin: 16px 0 12px; padding: 14px 10px 2px; border-top: 1px dashed var(--line);
}
.stats div { padding: 7px 0; }
.stats .wide { grid-column: 1 / -1; }
dt { color: var(--muted); font-size: 12px; letter-spacing: .09em; text-transform: uppercase; }
dd { margin: 2px 0 0; font-family: var(--serif); font-size: 22px; font-variant-numeric: tabular-nums; line-height: 1.2; }
dd small { display: block; font-family: var(--sans); font-size: 12px; color: var(--muted); }
.status { list-style: none; margin: 8px 0 12px; padding: 0; padding-left: 10px; display: grid; gap: 8px; }
.status li { display: flex; flex-wrap: wrap; gap: 7px; align-items: baseline; font-size: 14px; }
.pill {
  font-size: 11.5px; letter-spacing: .07em; text-transform: uppercase; border-radius: 999px;
  padding: 2px 9px; white-space: nowrap; font-weight: 600;
}
.ok .pill { color: var(--ok); background: var(--ok-bg); }
.warn .pill { color: var(--warn); background: var(--warn-bg); }
.bad .pill { color: var(--bad); background: var(--bad-bg); }
.links { display: flex; flex-wrap: wrap; gap: 8px 16px; padding: 8px 0 0 10px; border-top: 1px solid var(--line); }
.links a {
  color: var(--accent); text-decoration: none; font-size: 13.5px; border-bottom: 1px solid transparent;
  padding: 3px 0;
}
.links a:hover, .links a:focus-visible { border-bottom-color: var(--accent); }
.links a:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; border-radius: 3px; }
.empty { color: var(--muted); font-style: italic; }
.defs { margin-top: 40px; border-top: 2px solid var(--ink); padding-top: 18px; }
.defs h2 { font-size: 19px; margin-bottom: 8px; }
.defs dl { display: grid; grid-template-columns: minmax(150px, 230px) 1fr; gap: 6px 18px; margin: 0; font-size: 14px; }
.defs dt { text-transform: none; letter-spacing: 0; font-size: 14px; color: var(--ink); font-weight: 600; }
.defs dd { margin: 0; font-family: var(--sans); font-size: 14px; }
footer { margin-top: 30px; color: var(--muted); font-size: 13px; }
code { font-family: "Cascadia Mono", Consolas, monospace; font-size: .92em; background: var(--paper-2); padding: 1px 5px; border-radius: 4px; }
@media (max-width: 560px) {
  .stats { grid-template-columns: 1fr; }
  .defs dl { grid-template-columns: 1fr; }
  .defs dd { margin-bottom: 8px; }
}
@media print {
  body { background: #fff; color: #111; }
  .card, .total { box-shadow: none; break-inside: avoid; }
}
"""

_DEFINITIONS = (
    ("What you still owe", "The model's balance after the last recorded payment."),
    ("What it is worth", "The property value on the same date, grown at the rate you entered."),
    ("Loan compared to value", "How much of the property's value is still owed."),
    ("Monthly payment", "The agreed repayment. A standing overpayment is shown beside it."),
    ("Finishes", "The month the model expects the loan to be fully paid off."),
    ("Bank check", "Compares the model with your bank rows using the tolerance you set."),
    ("Overpayment limit", "How much extra you can pay this month before reaching your lender's limit."),
    ("Interest this year", "Interest charged so far this calendar year."),
    ("Tax-deductible interest", "The part of this year's interest your tax settings allow."),
)


def _card_html(index: int, entry: Dict) -> str:
    """Return one property card as HTML."""
    name = escape(str(entry.get("name", "Property")))
    currency = str(entry.get("currency") or "EUR").strip().upper()
    kind = _kind_label(str(entry.get("kind", "")))
    stats: List[tuple] = []
    if entry.get("is_mortgage"):
        stats.append(("What you still owe", _money(entry.get("current_balance"), currency)))
        stats.append(("What it is worth", _money(entry.get("native_value"), currency)))
        stats.append(("Loan compared to value", _pct(entry.get("ltv"))))
        payment = _money(entry.get("contractual_payment"), currency)
        extra = entry.get("current_overpayment")
        if extra:
            payment += f"<small>includes {_money(extra, currency)} extra</small>"
        stats.append(("Monthly payment", payment))
        stats.append(("Finishes", _day(entry.get("payoff_date"))))
    else:
        stats.append(("What it is worth", _money(entry.get("native_value"), currency)))
        stats.append(("Mortgage", "None, owned outright"))
    if entry.get("tax_enabled"):
        stats.append(("Interest this year", _money(entry.get("current_year_interest"), currency)))
        stats.append(
            ("Tax-deductible interest", _money(entry.get("tax_deductible_interest"), currency))
        )
    stats_html = "".join(
        f"<div><dt>{escape(label)}</dt><dd>{value}</dd></div>" for label, value in stats
    )

    statuses = [s for s in (_bank_status(entry), _cap_status(entry)) if s]
    status_html = ""
    if statuses:
        items = "".join(
            f'<li class="{s["cls"]}"><span class="pill">{escape(s["title"])}</span> '
            f'<span>{s["text"]}</span></li>'
            for s in statuses
        )
        status_html = f'<ul class="status">{items}</ul>'

    links = entry.get("links") or []
    links_html = ""
    if links:
        anchors = "".join(
            f'<a href="{escape(str(link["href"]), quote=True)}">{escape(str(link["label"]))}</a>'
            for link in links
        )
        links_html = f'<nav class="links" aria-label="Files for {name}">{anchors}</nav>'

    return (
        f'<article class="card" aria-labelledby="p-{index}-title">'
        f'<header class="card-head"><div>'
        f'<h2 id="p-{index}-title">{name}</h2>'
        f'<p class="kind">{escape(kind)}</p></div>'
        f'<span class="stamp">{escape(currency)}</span></header>'
        f'<dl class="stats">{stats_html}</dl>'
        f"{status_html}{links_html}</article>"
    )


def _totals_html(totals_rows: Iterable[Dict]) -> str:
    """Return the per-currency totals band as HTML."""
    cards: List[str] = []
    for row in totals_rows:
        currency = str(row.get("currency") or "EUR").strip().upper()
        count = row.get("property_count")
        count_text = f" across {int(count)} propert{'y' if int(count) == 1 else 'ies'}" if count else ""
        lines = [
            f'<span class="code">{escape(currency)}</span>',
            f'<strong>{_money(row.get("total_native_value"), currency)}</strong>',
            f'<span class="line">total value{count_text}</span>',
            (
                f'<span class="line">{_money(row.get("total_current_balance"), currency)} still owed '
                f'&middot; {_money(row.get("total_overpaid_to_date"), currency)} overpaid so far</span>'
            ),
        ]
        cards.append('<div class="total">' + "".join(lines) + "</div>")
    return "".join(cards)


def render_summary_page(entries: Sequence[Dict], totals) -> str:
    """Return the complete ``start_here.html`` document as a string."""
    entry_list = list(entries or [])
    if hasattr(totals, "to_dict"):  # a pandas DataFrame from the rollup
        total_rows = totals.to_dict("records")
    else:
        total_rows = list(totals or [])

    as_of_values = [str(e.get("as_of"))[:10] for e in entry_list if e.get("as_of")]
    as_of_text = max(as_of_values) if as_of_values else "the latest run"
    count = len(entry_list)
    meta = (
        f"As of {escape(as_of_text)} &middot; {count} "
        f"propert{'y' if count == 1 else 'ies'} &middot; "
        "each property is shown in its own currency"
    )

    cards = "".join(_card_html(i, e) for i, e in enumerate(entry_list, start=1))
    cards_html = cards or '<p class="empty">No enabled properties were run.</p>'
    defs = "".join(
        f"<dt>{escape(term)}</dt><dd>{escape(text)}</dd>" for term, text in _DEFINITIONS
    )

    return (
        "<!doctype html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>mortflow - your properties at a glance</title>"
        f"<style>{_STYLE}</style></head><body><main class=\"page\">"
        '<header class="masthead"><p class="brand">mortflow</p>'
        "<h1>Your properties at a glance</h1>"
        f'<p class="meta">{meta}</p></header>'
        f'<section class="totals" aria-label="Portfolio totals">{_totals_html(total_rows)}</section>'
        f'<section class="cards" aria-label="Properties">{cards_html}</section>'
        f'<section class="defs"><h2>What the numbers mean</h2><dl>{defs}</dl></section>'
        "<footer><p>This is a model built from the figures you entered and your bank "
        "records. It is not financial advice.</p>"
        "<p>Everything else is in this folder: the <code>portfolio</code> folder for "
        "the full table, one folder per property with its workbook and <code>csv</code> "
        "schedules, and <code>README.txt</code> for a map of the folder.</p></footer>"
        "</main></body></html>\n"
    )


def write_summary_page(out_root: Path, entries: Sequence[Dict], totals) -> Path:
    """Write ``start_here.html`` into ``out_root`` and return its path."""
    out_root = Path(out_root)
    out_root.mkdir(parents=True, exist_ok=True)
    page = out_root / PAGE_FILENAME
    page.write_text(render_summary_page(entries, totals), encoding="utf-8")
    return page


def render_output_guide(folders: Sequence[str]) -> str:
    """Return the plain-English map of the output folder (written as README.txt)."""
    rows: List[tuple] = [
        (
            PORTFOLIO_OUT_DIRNAME + "/",
            "totals for the whole portfolio: portfolio_summary.xlsx, csv/, "
            "portfolio_baseline_kpis.xlsx",
        ),
    ]
    for folder in folders:
        rows.append(
            (folder + "/", "one property: its model workbook, its csv/ schedules and its baseline/")
        )
    rows.append(("runs/", "one folder per run (history; safe to ignore)"))
    width = max(len(name) for name, _ in rows)
    lines = [
        "mortflow outputs",
        "",
        "Open start_here.html first: one plain-English page for the whole portfolio.",
        "",
        "In this folder:",
    ]
    for name, description in rows:
        lines.append(f"  {name:<{width}}  {description}")
    lines += [
        "",
        "Inside a property folder:",
        "  <slug>_model.xlsx   the full model workbook (all schedules)",
        "  csv/                the same schedules as CSV files",
        f"  {BASELINE_DIRNAME}/           the frozen contract-only baseline for comparison",
        "",
        "Every run rewrites these files. Change your workbook or data folder and run again.",
        "",
    ]
    return "\n".join(lines)


def write_output_guide(out_root: Path, folders: Sequence[str]) -> Path:
    """Write ``README.txt`` (a plain map of the output folder) and return its path."""
    out_root = Path(out_root)
    out_root.mkdir(parents=True, exist_ok=True)
    guide = out_root / GUIDE_FILENAME
    guide.write_text(render_output_guide(folders), encoding="utf-8")
    return guide



