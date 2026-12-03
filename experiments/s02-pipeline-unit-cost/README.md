# Local pipeline phase and unit costs

The harness uses the existing public `numeric-v1` row at index 2. The native
fzknum-1.0.0 proof binds the same 84-byte statement, the three declared
contributions and output 9. The checked Python reduction is the acceptance
aggregation. The local reference computation also produces a preview reduction
as part of its existing API. Repetitions are separate benchmark instances of
the same public workload. The counts are per admitted fixture contribution,
not unique participants or production authorizations.

One fresh process constructs a cold key and two real proofs in its session.
The first proof verifies and produces a local receipt. The second is first
verified against an intentionally wrong output and rejected. A retry verifies
the same proof against the correct output and publishes its receipt. The
schedule also retains a modeled early skip, a simulated deadline and a measured
missing-file error. A certified result in this report means a local receipt
written after this native verifier and the independent reduction both accept.
The receipts retain digests and outcomes. The ephemeral key and proof bytes
are absent from the retained runs, so reproduction executes fresh proofs.

Each phase records elapsed monotonic wall time and whole-process CPU time,
including native threads. The witness and proving clocks provided by Rust are
nested inside the combined timed call and are not added to its outer duration.
Process RSS high-water samples are cumulative and cannot be differenced into
independent phase memory peaks. Input/output block-operation counters are
available, as are explicit application file bytes. They do not measure
physical disk traffic. The simulated delay requests are separate from the
observed sleep duration and from network RTT. Physical disk bytes, actual
network transfer, VRAM, accelerator measurements, time to learning quality and
separate native witness/prove CPU times are unavailable. This is a bounded
instrumentation check rather than a throughput or security claim.

| Trial | Schedule wall ms | CPU ms | Peak process RSS bytes | Wall ms per accepted, all / successful only | Wall ms per certified, all / successful only |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 171.374 | 153.050 | 33,062,912 | 28.529 / 22.384 | 85.586 / 67.153 |
| 2 | 178.891 | 142.755 | 33,423,360 | 29.781 / 23.799 | 89.343 / 71.398 |

The exact rates use the sum of disjoint attempt spans. Schedule totals also
include work between those spans. The full inventory has two verified and
published results and six accepted contributions in each trial, with one
rejection, skip, deadline and failure. Removing unsuccessful attempts makes
the apparent certified-attempt rate jump from 1/3 to 1 and lowers the unit
cost despite unchanged output counts. The reusable comparison also supports
runs with accepted contributions that later fail publication or with no
accepted/certified denominator. Such an undefined unit cost is null.

The raw reports are from the same clean tested SHA and a native wheel rebuilt
from this branch's identical Rust sources. On macOS ARM64, the retained wheel
SHA-256 was `afada65179621e4b503518a8e5ddd31051e7cab56d1e59538f0628d5612873c2`
and the loaded extension SHA-256 is embedded in both reports. A rebuilt wheel
may differ in archive or build metadata. No raw time is a regression threshold.
Existing manuscript Amdahl and batching results remain pinned in PR #124.
The collaborative/trusted cross-backend comparison remains in PR #167.

With the repository's locked Python dependencies, native toolchain and
`maturin` available, build and install the existing wheel, then run twice in
separate processes with fresh output directories.

```sh
(cd bindings && maturin build --release --locked --out /tmp/s02-pipeline-wheels -i "$(command -v python)")
python -m pip install --no-deps /tmp/s02-pipeline-wheels/fzkml_native-*.whl
RAYON_NUM_THREADS=2 PYTHONPATH=.:src python scripts/s02_pipeline_unit_cost.py --output /tmp/s02-pipeline-1
RAYON_NUM_THREADS=2 PYTHONPATH=.:src python scripts/s02_pipeline_unit_cost.py --output /tmp/s02-pipeline-2
PYTHONPATH=.:src python -m unittest discover -s tests -p test_s02_cost_accounting.py -v
```
