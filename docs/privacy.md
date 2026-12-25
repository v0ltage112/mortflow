# Privacy: what stays out of the public repository

mortflow is developed in a public repository. The product code, the docs, the
tests and the bundled `data_sample/` are public; your real data is not.

## Never commit

- `data/` — your real data folder (portfolio, inputs, actuals, tenancy and
  lender profiles).
- `out/` — generated outputs; they contain your real figures.
- `*.local.yaml` — per-machine config and private overrides
  (`paths.local.yaml`, `tenancy.local.yaml`, `<lender>.local.yaml`).
- `_private/` — hand-off notes, backlog and internal planning.
- Real identifiers in any tracked file: addresses, Eircodes, account numbers,
  IBANs, RTB registration numbers, lender customer references, and the internal
  property codenames that predate the public `Property A` / `B` / `C` samples.

`.gitignore` covers all of the above, but a `.gitignore` only protects a file
until someone runs `git add -f`. The audit below turns that into a failing
build instead.

## The guard

```bash
python -m tools.audit_public
```

It scans the files Git tracks (not the working tree) and exits non-zero if it
finds a forbidden path or an identifier-shaped value (a retired property
codename, an Eircode, an IBAN). The GitHub Actions workflow runs it on every
push and pull request, and `tests/test_audit_public.py` runs the same check in
the test suite.

If the audit flags something, remove it from the tracked files before
committing. If it ever reaches published history, the only fix is a history
rewrite (`git filter-repo`) or a fresh repository — see the scrub record in the
repository history.

## The public sample

`data_sample/` is the anonymised demo: three placeholder properties (Property
A, Property B, Property C) and a representative lender profile. Numeric shapes
may mirror real structures, but no address, name or identifier may. Keep it
that way.

## Before you publish a change

1. `git status` — nothing under `data/`, `out/`, `_private/` or `*.local.yaml`.
2. `python -m tools.audit_public` — clean.
3. `python -m pytest` — green.
4. Read the diff once for anything that identifies a person or a property.
