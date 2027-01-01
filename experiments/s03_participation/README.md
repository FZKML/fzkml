# Prospective participation sensitivity

PR #156's [institution-level review protocol](../../specifications/data_outcomes/adoption-protocol-v1.md)
already defines the three offers, concealed assignment, and consent, withdrawal
and missingness rules for #105. It compares locality-only, secure aggregation,
and verified protected offers in a 1:1:1 stratified assignment. The primary
90-day intention-to-treat outcome requires documented authorization, delivery
and validated novelty in the assigned institution. Willingness and documentary
authorization remain separate outcomes. Denominators follow assignment,
with worst-case bounds for withheld or missing outcomes.

This standalone exact simulation varies three freely chosen assumptions for
the verified offer. They are willingness, documented authorization conditional
on willingness, and delivery conditional on authorization. Validated novelty
conditional on delivery is fixed at 0.9. The illustrative chain assumes a
willing internal champion is required for authorization. The actual study must
record both decisions; the assumption is neither a study eligibility rule nor
an empirical conclusion. Two fixed hypothetical offer profiles anchor the
comparison. The 18 combinations are uniformly listed for inspection, without
population weights or uncertainty intervals.

Thirteen cases lower the composite outcome versus locality alone, three raise
it and two leave it unchanged. Three cases pair higher willingness with a
lower composite. This identifies decision points the prospective protocol
should measure separately. The receipts report zero observed institutions.
Institutional review, launch consent, power and eventual collection remain
open. The exercise uses no survey or real decision records.

```sh
PYTHONPATH=.:src uv run --locked python experiments/s03_participation/simulate.py
```

[Raw exact sensitivity scenarios](simulation-v1.json).
