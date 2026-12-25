# App design notes: `python -m mortflow app`

The working notes behind the one-window app (`tools/app.py` + `tools/app_page.html`).
These are design decisions, not new product rules: the app reuses the existing tools
and computes no number of its own.

## Surface brief

| Item | Decision |
| --- | --- |
| Surface mode | Operate (the visitor completes a task): scanability, consistency and the real usage scene lead |
| User | The property owner, non-technical, on Windows, revisiting every month or after a change |
| Job | Point at folders, fill one workbook, check, run, read the summary, open or copy a schedule |
| Window | Chromeless app window via Edge/Chrome/Opera `--app=URL`; falls back to the default browser when no Chromium browser is installed |

## Visual world (refinement, not redesign)

The summary page already set a paper-and-ink identity (warm paper, deep green
accent, serif headings, sans UI text). The app keeps it and turns the single
stacked page into an app shell: a left rail with the wordmark, status pill and
six ordered steps, and a scrolling main pane. Tokens live in one `:root` block
with a `prefers-color-scheme: dark` variant; text, control and focus contrast
are 4.5:1 or better in both themes. No external fonts, images, scripts or
requests: the page is one self-contained file.

Steps are numbered because the order is the workflow (folders -> workbook ->
check -> run -> results -> files). Sections are separated by space and quiet
fills, not rules or stacked cards; sub-panels (folder fields, check results,
run status, file rows) sit on one quiet fill with no nested borders.

## Motion thesis

Operate mode: motion serves feedback and state only; there is no entrance
choreography.

| Moment | Job | Material |
| --- | --- | --- |
| Run stage trail (focal) | Show which real pipeline stage is running and which finished; ticks are driven by actual log lines (`[pipeline] imported`, `[baseline] Building`, `[engine` / `[tools.portfolio]`, `[tools.portfolio] summary page:`, `[pipeline] run complete`), never by a timer | Marker swaps dot -> spinner arc -> check drawn with `stroke-dashoffset` (`0.35s cubic-bezier(0.16, 1, 0.3, 1)`) |
| Copy path (borrowed pattern) | Acknowledge the copy without a toast | Clipboard icon scales out, check draws in, label swaps to "Copied" for 1.7s, announced through a live region |
| Buttons and steps | Immediate feedback | Colour and 1px press shift, 0.1-0.15s |

Under `prefers-reduced-motion: reduce` all durations collapse, the spinner stops
rotating, and every state change (done, active, bad) stays readable through its
colour, icon shape and label.

## States covered

- Status pill: Ready, Workbook changed (workbook newer than `start_here.html`),
  No workbook yet, Needs setup (no `portfolio.yaml`), Sample data, Not connected.
- Run: idle, running (trail + elapsed + Stop), finished (time + results reload),
  stopped by the user, failed partway (log opens, first unfinished stage marked),
  lost contact.
- Check: ok / warnings / needs fixing per property, disabled entries, missing
  portfolio, check failure.
- Empty states: Results before the first run (what will appear, why, one button);
  Files before the first run (what will appear).
- Files: `Portfolio` group from `out/portfolio/`, then one group per property
  (named from `portfolio.yaml`, its `baseline/` files sorted last), labels by
  file name, long names wrap, trailing `runs/` history is never listed.

## Sources used in this pass

| Source | How it was used |
| --- | --- |
| taste-skill (`design-taste-frontend`) | Dashboard guidance (start inside the task, pair answers with evidence, labels grouped with values), plain-language rule, finish checks applied by eye and by screenshot |
| taste-copywriting | Short verb+object button labels, one new fact per section, error copy that names problem and recovery |
| impeccable (`craft-floor`, `animate`, `onboard`, `clarify`, `distill`, `polish`) | Contrast and depth rules, one authored motion moment, honest progress wording, empty states with next action, reduced-motion path, copy hierarchy |
| ui-moments (gallery) | The Copy Button micro-interaction (icon swap with drawn check, label swap, live-region announcement) |

Note: `ui-moments` is a gallery, not an agent skill; only its interaction
pattern was borrowed, written from scratch in the page's own tokens and icons.

## Verification performed

- Contrast: every text/background pair in both themes measured at 4.5:1 or
  better (lowest 5.51:1, light muted on quiet).
- Browser pass (headless Chromium via Playwright, dev-only): desktop 1240x940,
  dark scheme, mobile 390x844, reduced motion; Check click and a full Run click;
  zero console errors, zero horizontal overflow at both widths, trail reaches
  all four done states, Stop ends a run as "Stopped".
- Server tests: `tests/test_app.py` covers status, check, workbook template,
  async run job, results listing, path-traversal guards and window helpers.
