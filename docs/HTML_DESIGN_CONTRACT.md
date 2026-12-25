# HTML design contract: `start_here.html`

One generated page, written by `tools/summary_page.py` at the end of every
portfolio rollup.

| Item | Contract |
| --- | --- |
| Page id / title | `start_here.html` - "mortflow - your properties at a glance" |
| Purpose | Plain-English answer to "how am I doing?" for a non-technical owner: one card per property, portfolio totals, one-click links to the full workbook and CSVs |
| Source data | The rollup rows that also write `portfolio_summary.csv` (and `_bank_check_for` reading `reconcile.csv`); no number is recalculated in the page |
| Grain | One card per enabled property; one totals card per currency; as-of date per property |
| Filters | None. The page is a read-only snapshot |
| Visuals | Cards + status pills (bank check, overpayment limit) + definition list. Text always states the status, so colour is never the only cue |
| Governed measures | Only the labels defined in `summary_page._DEFINITIONS`; wording must match what the rollup CSV holds |
| Missing data | A missing value reads "not applicable"; a missing bank check is omitted rather than shown as a pass |
| Format | One self-contained HTML file, inline CSS, no scripts, no external requests, opens offline by double-click |
| Accessibility | Semantic landmarks, real headings, labelled nav, visible focus outline, light and dark themes (`prefers-color-scheme`), responsive grid, print stylesheet |
| Acceptance | Unit tests in `tests/test_summary_page.py`; manual check by opening the generated file from a sample run in a browser (light and dark) |

Generated files are never hand-edited: change `tools/summary_page.py` and re-run.
