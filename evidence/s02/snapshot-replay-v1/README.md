# Clean-source snapshot replay evidence

Calculation source `5c066e732fec939aafaea0f21008fc943c157d7e`, clean, branch
`codex/s02/snapshot-replay`. Two separate runs in fresh temporary stores produced
byte-identical reports on this host (the case outcomes also omit paths/clocks).

- Result SHA256: `f89e08066a7292e5edd5f6e0e333ecaed2ffb3c874f47fbf0a90505a5b47bd0b`.
- Fixture SHA256: `2a887e567df73eee306b7c82870b83942285de81a3fde2361135c6bfed679d29`.
- Logical replay digest: `18103b0de5796082e202387d08dac460563863396cded0c3eb84e5b1fcafbec9`.
- Input/result schemas: `s02-snapshot-replay-1.0.0` /
  `s02-snapshot-replay-result-1.0.0`.

Four canonical/retry/reordered cases pass. Canonical state IDs, counts and sums
match all four PR132 historical releases exactly. Each final state records
5 accepted event versions and4 accounted observer events. Retrying an identical
event and redelivering a cached release add no accepted effect or disclosure.
Reordering the initial independent rows preserves identities; a correction with
its parent missing is rejected unchanged. Correction-before-late-arrival instead
changes the parent-bound transcript despite eventual source-data convergence.
Same-version mutation, stale parent and double release are rejected with unchanged
state. Restart preserves the head, roster, lineage and observer ledger.

Local tests:4 new replay cases plus20 existing data/math reference tests pass;
combined language70 discovered/69 passed/1 pre-existing optional external-runtime
skip. Ruff/format/strict mypy and byte-exact fixture regeneration pass. Governance17,
pipeline17 and research14 tests pass. Six committed-data/golden mutation families,
unknown-action/false-assurance schema checks, and CLI exit0/passed, exit1/failed
and exit2/unsupported are exercised. A development pipeline check initially found
missing `$id` registrations in the two new schemas; adding their stable IDs fixed
that error, and all17 pipeline tests then passed. No peer loader was changed.

The replay has no runtime timing or statistical inference. Hardware/software are
recorded as context, not a performance comparison. Logical event/arrival ticks
are declared synthetic. Detailed fixture paths, exact IDs/order, command, criteria
coverage and S01 #117 adapter expectations are in `experiments/s02-data/replay-v1.md`.
This is local reference conformance, not a new hosted experiment or real proof.
Only the authorized Guillaume Lauzier noreply DCO trailer is used for this
#97/#99 continuation. Independent scientific/security review, source truth/rights,
real population completeness, a private publisher, DP and Byzantine/power-loss
durability remain open. No issue/claim status is promoted and no merge requested.
