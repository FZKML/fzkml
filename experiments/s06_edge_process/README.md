# Local-process forecast availability scenario

This is one bounded #95 scenario. It reuses #177's running forecast and the
staggered availability schedule in #160 at
`f055006ec2ac039ed45ac290206300009d1d5df7`. It checks all retained source
digests before invoking the pinned forecast code. The original latest-time
and new-entity split is retained. Its baseline MSE is 5/2 and phase forecast
MSE is 1/4.

```sh
git show f055006ec2ac039ed45ac290206300009d1d5df7:experiments/m5/workloads.py > "$SCHEDULE"
uv run --locked python experiments/s06_edge_process/run.py --schedule-source "$SCHEDULE"
```

Four devices are logically invited. Three distinct local worker processes
return model outputs over subprocess pipes. Each worker runs the retained
forecast routine and emits only its selected device forecast. Two are
admitted by the retained modeled schedule, one is labeled late, and one
is refused under the modeled memory cap before dispatch. The intermittent
schedule remains a modeled comparison. The recorded process IDs establish
that workers executed on one host. They do not measure edge bandwidth,
native admission, deadline compliance or CPU/memory heterogeneity.

S03's native hooks would need to accept a forecast relation and retain
invitation, result, timeout and admission as separate events. S07 can measure
actual timing and memory once a compatible runtime workload is available.
Proofs, network transport and operational control safety are outside this run.
