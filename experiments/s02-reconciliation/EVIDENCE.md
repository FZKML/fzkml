# Retained local evidence

* Implementation snapshot: `7dc673aa3519bb2b82020fa189e7b85656e54d98`.
* Clean calculation/runner commit: `45faf63f64c748b66d67078b90aac3472e0d54fb`.
* Raw `run.json` SHA-256:
  `0e94912d1d59d694195a64c4599b014f0fda6d5d2deacf02d0efc4dd761e5a93`.
* Runner SHA-256 and 16 exact source/configuration SHA-256 values are embedded
  in the raw file; every inspected file is checked byte-for-byte against the
  implementation snapshot before any result is calculated.
* Python3.11.14, macOS arm64; one calculation process. No training, GPU,
  external prover, network run, hardware attestation or manuscript input.

Command:

```sh
PYTHONPATH=.:src .venv/bin/python scripts/reproduce_s02_reconciliation.py --output /tmp/s02-reconciliation.json
```

`--only 96`, `--only 83`, `--only 80` and `--only 60` select individual checks.
Each deterministic result is a reference calculation/source-inspection finding.
The only new runtime measurements are these one-repetition local diagnostics:

| Issue | Function wall seconds | Process CPU seconds |
| --- | ---: | ---: |
| #96 | 0.0005828750036016572 | 0.0005819999999999992 |
| #83 | 0.0023944159984239377 | 0.0023939999999999934 |
| #80 | 0.0006851670004834887 | 0.000685000000000005 |
| #60 | 0.0005052079977758694 | 0.0005049999999999916 |

These timings include local result/trace construction and exclude imports,
provenance checks and JSON output. They neither estimate deployed costs nor
establish comparative performance. Modeled scheduler seconds and all rational
norm/MSE/return values are derived/calculated, not measured hardware costs.
Peak memory, real full-path/proof costs and deployment observations remain null
or explicitly not measured/not run. The CPU10s/wall30s limits are enforced by
the reproduction process.

Existing targeted test command at the same inspected implementation:

```sh
PYTHONPATH=.:src:tests .venv/bin/python -m unittest test_s02_data.ToyFamilyTests test_s02_protected.FrontierTests test_s02_protected.ExactSamplingTests test_s02_protected.InventoryTests -v
```

Actual result: 15 discovered, 14 passed, one optional external-runtime skip.
The initial sandbox prevented binding the loopback relay test; the authorized
local-socket rerun passes. This reference run does not install or invoke an
external collaborative prover, so no new collaborative-proof evidence is
claimed. The existing PR #126 raw HE/collaborative measurements are retained
unchanged and are historical evidence with their original scope.

Original PR #71 validation used a separate detached checkout at
`46161a8a0b82652958a7cf87d6ff0ce94eb425a8`:

```sh
PYTHONPATH=src:tests /path/to/python3.11.14 -m unittest test_privacy_performance.CompressionTests -v
```

All three tests pass. This checks its original source-linked golden and state
attacks; the new runner additionally compares independent, original synthetic
hand calculations without adding any manuscript content to this artifact.

The focused runner also passes Ruff, Ruff format and strict mypy:

```sh
.venv/bin/ruff check scripts/reproduce_s02_reconciliation.py
.venv/bin/ruff format --check scripts/reproduce_s02_reconciliation.py
MYPYPATH=src .venv/bin/mypy scripts/reproduce_s02_reconciliation.py
```

`publication_approved=false`. Existing signed contributions are preserved;
these new continuation commits are unsigned pending explicit contributor DCO
certification. No hosted run or independent scientific/security approval is
inferred from these local results.
