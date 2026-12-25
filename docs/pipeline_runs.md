# Pipeline runs

This document describes how a full pipeline run is executed, ordered and
recorded: the stage sequence, the optional `sequence:` key in `portfolio.yaml`,
the run id, the run manifest and the run index. It is bookkeeping around the
existing tools; no modelled figure is computed or changed here.

## What runs, and in what order

`python -m tools.pipeline` runs the same two tools the launchers always ran, in
the same order:

1. **baseline** (`python -m tools.baseline`) for every enabled property that
   carries a mortgage. A valuation-only property has no loan, so it has no
   baseline and is skipped here.
2. **portfolio** (`python -m tools.portfolio`): one engine run per enabled
   property, then the portfolio rollup. A valuation-only property runs the
   engine's valuation-only path.

The property-level sequence is therefore:

```
1. baseline property-a
2. baseline property-b
3. engine   property-a
4. engine   property-b
5. engine   property-c
6. rollup   portfolio
```

Both stages are the real tool commands, so a pipeline run writes exactly the
files a manual run writes. The pipeline adds only the run record under
`<out>/runs/`. Outputs are grouped by owner: `<out>/portfolio/` holds the
portfolio-wide workbooks and `csv/`; each property's frozen baseline lives in
`<out>/<slug>/baseline/`; the model outputs stay in `<out>/<slug>/` and
`<out>/<slug>/csv/`; and the portfolio stage also writes `start_here.html` and
`README.txt` at the output root.

## Usage

```bash
python -m tools.pipeline --portfolio data/portfolio.yaml --out out
python -m tools.pipeline --dry-run                 # print the ordered plan, write nothing
python -m tools.pipeline --stage portfolio         # skip the baseline stage
python -m tools.pipeline --stage baseline          # baselines only
python -m tools.pipeline --only "Property A"       # one property, portfolio stage only
```

`--portfolio` defaults to `portfolio.yaml` in the configured data folder, and
`--out` defaults to the resolved output folder (see `local_data.md`). Exit codes:
`0` when every stage succeeded, `1` when a stage failed (the run stops at the
first failure and the manifest records it), `2` for a usage or config problem
before anything ran.

`--only` runs the portfolio stage for one property. The baseline stage has no
single-property mode on a portfolio, so it is skipped when `--only` is given.

`run.bat` and `run_sample.bat` call `tools.pipeline`, so an interactive run
leaves the same record.

## Ordering: the `sequence:` key

Portfolio entries run in `portfolio.yaml` file order by default, exactly as
before. A portfolio can declare an explicit order with an optional `sequence:`
integer on each entry (lower runs first):

```yaml
properties:
  - name: Property A
    sequence: 10
    # ...
  - name: Property B
    sequence: 20
    # ...
```

Rules:

- If no entry declares `sequence:`, the file order is used and nothing changes.
- If any entry declares it, the sequenced entries run first in sequence order;
  entries without a sequence follow in file order. Ties keep file order.
- A non-integer sequence is a config error and raises rather than silently
  reordering the run.

The order is used by both stages and by the rollup rows, and it is recorded in
the manifest (`targets`, in order) and printed by `--dry-run`.

## Run identity

Every execution of `tools.pipeline` gets a run id:

```
YYYYMMDDTHHMMSSZ-xxxxxx      e.g. 20261224T174015Z-dec538
```

A UTC timestamp (so ids sort in the order runs happened) plus six random hex
characters (so two runs started in the same second stay distinct).

## The run record: manifest and index

Both live under the output root, in `runs/`:

```
<out>/runs/<run_id>/manifest.json    the full record of one run
<out>/runs/index.jsonl               one line per finished run, append-only
```

`runs/` sits beside the existing outputs and is never counted as a stage
output. The run id and all timestamps live only here: they are never written
into a CSV or workbook, so the golden-master fixtures are unaffected.

### Manifest schema (version 1)

| Field | Contents |
| --- | --- |
| `manifest_version` | Schema version, `1` |
| `run_id` | The run id above |
| `run_name` | `pipeline` for a pipeline run |
| `started_at`, `finished_at` | UTC ISO-8601 timestamps |
| `duration_s` | Wall-clock duration of the run |
| `status` | `running`, `ok` or `failed` |
| `git` | `commit` (short hash), `branch`, `dirty` |
| `environment` | `python` version and the pinned `packages` versions |
| `args` | The resolved `portfolio`, `out`, `stage` and `only` arguments |
| `steps` | The stages in execution order (below) |

Each entry in `steps` has:

| Field | Contents |
| --- | --- |
| `seq` | 1-based execution order of the stage |
| `name`, `stage` | Stage label (`baseline` or `portfolio`) |
| `status` | `ok` or `failed` |
| `targets` | Property slugs this stage covered, in run order |
| `command` | The exact command line executed |
| `started_at`, `duration_s` | When it started and how long it took |
| `inputs` | Files it read: `path`, `sha256`, `bytes` |
| `outputs` | Files it wrote: `path`, `sha256`, `bytes` |
| `detail` | Exit `returncode` |

Paths inside the output root are recorded relative to it; inputs that live
elsewhere (the portfolio and the per-property inputs and actuals) are recorded
with their absolute path. A stage's outputs are the files it owns: for
`baseline`, each property's `baseline/` folder plus
`portfolio/portfolio_baseline_kpis.xlsx`; for `portfolio`, every other file
under each property folder plus `portfolio/portfolio_summary.xlsx`,
`portfolio/csv/portfolio_summary.csv`,
`portfolio/csv/portfolio_totals_by_currency.csv`, `start_here.html` and
`README.txt`.

Example (trimmed):

```json
{
  "manifest_version": 1,
  "run_id": "20261224T174015Z-dec538",
  "run_name": "pipeline",
  "started_at": "2026-12-24T17:40:15+00:00",
  "finished_at": "2026-12-24T17:40:22+00:00",
  "duration_s": 6.6577,
  "status": "ok",
  "git": {"commit": "4993714", "branch": "main", "dirty": false},
  "environment": {"python": "3.11.5", "packages": {"pandas": "3.0.3", "numpy": "2.4.6"}},
  "args": {"portfolio": "data_sample/portfolio.yaml", "out": "out", "stage": "all", "only": null},
  "steps": [
    {
      "seq": 1, "name": "baseline", "stage": "baseline", "status": "ok",
      "targets": ["property-a", "property-b"],
      "started_at": "2026-12-24T17:40:15+00:00", "duration_s": 1.1814,
      "inputs": [{"path": "data_sample/portfolio.yaml", "sha256": "8822091d...", "bytes": 1813}],
      "outputs": [{"path": "property-a/baseline/baseline_kpis.xlsx", "sha256": "70f328ad...", "bytes": 5203}],
      "detail": {"returncode": 0}
    }
  ]
}
```

### Index line

One JSON object per finished run, appended to `runs/index.jsonl`:

| Field | Contents |
| --- | --- |
| `run_id`, `run_name` | Identity |
| `started_at`, `finished_at`, `duration_s` | Timing |
| `status` | `ok` or `failed` |
| `git_commit`, `git_dirty` | Code version |
| `step_count`, `failed_steps` | Stage counts |
| `manifest` | Path to the manifest, relative to the output root |

The index is append-only: a run adds one line when it finishes, so the file is
the run history in the order runs happened. A failed run is recorded too, with
`status: "failed"`.

## Current limits

- Steps are recorded per stage invocation (`baseline`, `portfolio`). Per-property
  timings inside the portfolio stage are not timed separately yet.
- The portfolio rollup still reads its per-property CSVs back from disk.
- Every run rewrites the same output paths; earlier runs' outputs are not kept
  (only their manifest is).
- Nothing yet reads the manifest or the index; `tools/runs.py` and the run index
  workbook come later.
