# Default-branch gate reachability

For #149, reproduce the checked-in observation from a checkout containing
the audited main revision and with the project’s locked tools installed.

```sh
PYTHONPATH=src uv run --locked python -m fzkml_ci.gate_reachability \
  --revision 167d1c300b0029c97c741ce0850c8b70148ddcfd \
  --inventory ci/gate-inventory-v1.json \
  --observations ci/gate-observations-167d1c3.json
```

Omitting `--observations` inspects the implementation blob and the exact
named workflow/job/step/command in the pinned tree, with hosted execution
marked unavailable. The command makes no network calls. The fixture tests
cover session-only, committed without workflow invocation, invoked without a
receipt, a synthetic merge checkout, a skipped step and confirmed execution.

Both CI-14 and CI-15 are reachable through the integration in PR #140.
The Actions API identifies the run as a push to main. The job logs separately
identify the actual checkout as the same SHA. The conformance and proof steps
both passed. This is a record of functional gate execution. The CPU run's
`required-cpu` job passed, while the branch protection API listed only
`governance` and `dco` as required contexts at inspection.
[Main CPU run](https://github.com/FZKML/fzkml/actions/runs/47098090522),
[CI-14 job](https://github.com/FZKML/fzkml/actions/runs/47098090522/job/144224325931),
[CI-15 job](https://github.com/FZKML/fzkml/actions/runs/47098090522/job/144224325883).

The subsequent main checkout `7a0f7457be694f066e08320f8fd134bfadeb8916`
also passed both gates. Supply that SHA with
`--observations ci/gate-observations-7a0f745.json` to inspect the newer run.
[CI-14 job](https://github.com/FZKML/fzkml/actions/runs/47103069025/job/144241560885),
[CI-15 job](https://github.com/FZKML/fzkml/actions/runs/47103069025/job/144241561264).
