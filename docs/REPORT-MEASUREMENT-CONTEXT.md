# Optional measurement context

Existing result and bundle schemas remain the source of measurements and
execution outcomes. This local sidecar is an optional reporting view. It
leaves original source, fixture, provenance and status records intact and
carries no new claim disposition or approval.

```sh
PYTHONPATH=src uv run --locked python -m fzkml_ci.report_context \
  results.json context.json
```

The context has integer `version: 1`, the `bundle_digest` from the existing
canonical digest function, and a `runs` list keyed by the recorded `run_id`.
Include only runs with a context record. A missing record supplies no extra
measurement evidence. The original result bundle remains the complete record.

| Per-run field | Accepted content |
| --- | --- |
| `observer` | A `declared` status with `audience` and synthetic or approved public `scope`, or `unavailable` with a null `audience` and a reason in `scope`. |
| `uncertainty` | `failed`, `not-run`, `unsupported` or `inconclusive` with a reason, or `estimated` with a method, unit, bounds and sample count. An estimate requires at least two included successful repetitions. Its statistical interpretation remains an explicit producer declaration. |
| `events` | Each event names an `id`, raw `repetition`, zero-based `measurement_index`, declared `basis` and `reuse_of`. A reused event must refer to an earlier origin with the same recorded measurement and basis. Only the origin contributes to totals. |

Cost bases distinguish wall time, CPU time, sent bytes, received bytes and
payload bytes. Subtotals also retain phase, repetition status and exclusion.
Statuses use the result schema vocabulary. The renderer preserves the
actual outcome, leaves unmeasured costs absent, and rejects duplicate raw
measurement references. This view defines no combined time or wire total.

Initial review is with the measurement and observer owners. The sidecar has
no trusted producer or publication-policy entry. Keep it outside public
bundles until its field vocabulary, provenance and policy have been reviewed.
