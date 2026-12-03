# Multivariate refinement evidence

Tested clean source:6b80c4d68bd4c1f567bd9696566098f741fbd9af.
Raw SHA256:c765b3ea425f5674f0fef6a8f7d607514315bf46abfd9ed907040de284e4a12a.
144 step/local/objective budgets pass:6 scales ×24 steps. Two new tests pass,
including independent eigenbasis exact-trajectory comparison, negative ties,
overflow/domain rejection and small/large margin certificates. Existing21 math
tests pass with1 missing optional Rust CLI skip;17 pipeline tests pass.
Ruff/format/strict mypy pass. All numbers are exact rational calculations or
finite observed checks; no performance measurements or proof costs are implied.

Final fixed parameters:
S1/2/4/8:(1,-1), S16:(3/4,-5/8), S32:(17/32,-13/32).
Final Linf errors versus exact trajectory approximately .709072431,
.334072431 and .115322431, respectively. Absolute objective gaps approximately
.180951812,.056299034,.010878027. All displayed decimals are calculated rounded
renderings; exact fractions and derived conservative bounds are in run.json.
All six boundary classes changed and were not certified; all six large-margin
controls certified. Coarse stagnation is retained as an outcome.

No circuit or multi-feature v1 encoding is asserted. Full derivation, operation
order, overflow assumptions, scope and remaining #85 criteria are documented in
experiments/s02-refinement/README.md. Contributor DCO for this new #85 work is
pending explicit authorization; no sign-off is invented. Independent mathematical
and security review remain open. This work does not modify #100 or #142/#143.
