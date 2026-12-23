# Reproducible experiments

No scientific experiment has been run. New definitions record exact implementation
and specification versions, environment, asset provenance IDs, configuration,
seeds, commands, results, failures, and output artifact hashes. Publish only
approved public artifacts; private/restricted inputs stay outside tracked paths.

The [M0 preregistration](m0/preregistration-v0.1.md) fixes the initial comparison
and identifies unavailable protected arms. `m0/reporting-cases.json` contains
fictional acceptance cases for CI-04, not measured results. The model/assurance
matrix and primary-source replication cards in `m0/` state their current scope
and missing evidence. A source paper's results are never local run evidence.

## Model workload matrix (#86 to #96)

[workload-matrix-v1.json](../specs/models/workload-matrix-v1.json) lists every bounded model
workload once: architecture, state, data, training, numeric rules, the exact proved statement or
its absence, privacy assumptions, command, resource limits, outcomes and unsupported parts.

`tests/test_s05_workload_matrix.py` compares every outcome with its retained record, reruns the
three reference experiments and refuses a proof claim without a proof record. The CI entry is a
proposal: the matrix planner of #115 does not accept these commands yet.
