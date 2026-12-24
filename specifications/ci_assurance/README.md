# CI assurance reference contracts 1.0.0

This original engineering package specifies CI-16–CI-20 for issues #111–#115.
It is separate from the manuscript claim registry, the shared result/bundle
schemas and Session 04's production pipeline. No scientific claim is promoted.
All values and traces are public synthetic fixtures. No manuscript text or new
book-derived numerical example is included.

Run from a clean checkout with the pinned environment:

```sh
./scripts/assurance contracts
PYTHONPATH=.:src uv run --locked python -m unittest discover -s tests -p test_ci_assurance.py -v
PYTHONPATH=.:src uv run --locked python -m unittest discover -s tests -p test_ci_matrix.py -v
```

The first command is a step of the required `conformance` job in
`.github/workflows/cpu.yml` (read-only permission, no checkout credentials, 15-minute
bound). It runs the baseline, requires the duplicate-release mutant to fail and an
exhausted model bound to be inconclusive, and then plans, executes and checks the
synthetic CI-20 matrix. `scripts/validate` runs the two test files.

`native-cases-v1.json` names the Rust tests that exercise the CI-16 and CI-17 fault
classes against the real ledger and role binaries. `scripts/validate-aggregation`
saves the cargo output and `fzkml_ci.native_cases` requires each named test to appear
once with `ok`: a renamed, filtered, ignored or failed test fails the `proof` job.

The reference runner is
bounded independently: 64 events per trace, 4096 model states, 12 transition
depth, 256 authority events, four concurrency workers, 4 MiB total public-view
bytes, 64 scan entries, two new DP releases and 16 matrix jobs. Exceeding a bound
fails or returns inconclusive, never successful. The CLI test timeout is 15s.

| Contract | Specification and executable acceptance | Negative fixtures | Remaining integration |
| --- | --- | --- | --- |
| CI-16 / #111 | Canonical accepted cohort, reserve before potential disclosure, at most one cached release; duplicate, timeout, dropped-share, reorder and restart traces | Premature/repeated release, rolled-back snapshot, changed positive fixture | #46/#48/#49 actual aggregation, admission and recovery |
| CI-17 / #112 | Exhaust finite two-client/two-share graph; compare a separate lock-based reference against its linearized model history | Conflicting heads and nullifiers, deliberate duplicate-release mutant, exhausted exploration budget | #47/#48/#51 native service, authenticated storage and consensus refinement |
| CI-18 / #113 | Inventory logs, public inputs, metrics, uploads and recovery views; scan bounded declared files | Raw/hex/base64/percent canaries in each channel, omitted/unlisted exports, symlink/traversal/size | #18/#52/#57 actual public/proof/export paths and complete observer analysis |
| CI-19 / #114 | Hash-bound conditional finite cyclic geometric proposition, exact ticket law, supported clipped-query adjacency and ratio composition | Wrong sampler/ring/scale/clipping/cohort/scope, unsupported amplification, noise reuse and unaccounted repeats | #54/#55/#57 actual entropy/sampler, mechanism and full-transcript analysis |
| CI-20 / #115 | Digest-bound offline matrix, explicit CPU/GPU/RAM/disk/time quotas, pre-expansion product check | Wildcards, mutable/mismatched inputs, unauthorized digest/context, runaway product, missing quota, live dispatch | #38/#15/#40 real reviewed experiments, resource policy and isolated execution |

Dependencies are reviewed here as **interfaces and outstanding obligations**,
not adopted as completed native implementations. Their relevant prior local
specification bytes are pinned in `contracts-v1.json`. Issue numbers are GitHub
references, not claims of test coverage for peer-owned implementations.

The pure state model and mutable authority share the State representation,
invariant predicates and deterministic synthetic release digest; their transition
logic is separate. This is a refinement regression for one trusted lock-based
authority, not an independent implementation of distributed consensus. All 34
reachable states and 374 action edges under the fixed 11-action alphabet satisfy
the checked predicates. This finite closure says nothing about more clients,
network partitions, malicious authorities, arbitrary payloads or production code.
The duplicate-release mutation gives an eight-event counterexample. A lower
exploration budget yields inconclusive. Liveness is not asserted.

An accepted cohort is frozen only after both distinct admissions. Out-of-order
operations that lack prerequisites are ignored. Valid complete reordered traces
freeze the same bindings; conflicting payloads use the first linearized binding,
so different schedules can legitimately select different payloads. A wrong head
cannot change the single-authority state. Restart restores a serialized state
only under the **external** assumption of authenticated latest atomic storage
and a trusted anti-rollback version floor. No actual durable database, Byzantine
consensus, signature verification or protected share network is implemented here.

Reservation is conservative: it precedes possible share exposure. Timeout before
reservation is `aborted-before-disclosure`; timeout after it is
`aborted-possible-disclosure`, retaining cost even if no actual information leak
was measured. A successful release is cached and retransmission adds neither a
release nor a cost. The synthetic release is a SHA-256 identifier for state, not
a protected aggregate, real proof or cryptographic privacy guarantee.

The scanner sees **only its generated public-view directory**. It requires the
five channel classes and scans every declared file, including recovery data.
Known raw, lower/upper hex, base64 and standard percent encodings are detected.
Its error output omits offending bytes, paths and exception details. It cannot
detect arbitrary re-encodings, correlations, low-entropy inference or unknown
exports outside that inventory. Canary rejection is a regression result, not a
proof of confidentiality. Its explicit public canary must never be replaced by
real private material.

`dp-geometric-v1.md` states the exact query, observer, finite law, adjacency,
ideal-uniform ticket assumption and composition. The checker enumerates all
residue/shift ratios and checks exact integer ticket multiplicities. It does not
sample entropy, prove a deployed sampler, validate arbitrary trainer sensitivity
or infer privacy from a byte scanner. Release-ID/noise-instance metadata requires
external binding to actual identical cached bytes. Full-view DP, theorem review,
formal proof and independent review remain open.

The reviewed-matrix interface takes an externally supplied trusted digest set.
`matrix-review-v1.json` injects a **synthetic test-only trust anchor** solely to
exercise acceptance and rejection. It contains no human approval or live approved
digests. All live dispatch requests are unsupported. Matrix changes require
separate review, refreshed software/dataset digests and a new authenticated trust
anchor; a contributor editing this test fixture cannot authorize real hardware.
The baseline expands four jobs, eight attempts, 480 worst-case serial/CPU seconds,
zero GPU seconds, 4096 MiB concurrent RAM, 2048 MiB concurrent disk and 8192 MiB
cumulative disk allowance. These are planned ceilings, not measured consumption.
No shell command is accepted. All six own Python source files are pinned through
`software-v1.json`; the dataset and software descriptors are themselves hashed.

The CI-20 follow-up snapshots the canonical reviewed descriptor, sorts axis names
so dictionary insertion order cannot change the ordered job list under the same
digest, and checks budgets both before expansion and against materialized row
count afterward. It compares the entire ordered expansion with the reviewed
Cartesian product before returning. An edit to the caller's descriptor during
planning rejects; no row list escapes that failed call. `validate_plan` rechecks
an already-returned plan against the trusted descriptor and input/software bytes;
a future consumer must call it before using mutable returned rows.

Boundary cases derive from the existing synthetic matrix: the four-job fixture
at all declared caps passes; five jobs against its four-job cap reject. A reviewed
16-job variant reaches the hard expansion cap; an injected 17-row expansion
rejects. Seventeen cannot be an ordinary Cartesian cardinality with each axis
limited to eight values, so that last case explicitly tests expansion corruption,
not a valid 17-value axis. Changed-after-review descriptors, changed software
bytes, reordered/tampered outputs and post-expansion quota overruns reject. The
existing CLI writes a schema-valid failure with an empty records list for a
rejected expansion; it does not expose a runnable job list. No schema is changed.

`src/fzkml_ci/matrix.py` is the plan's only consumer:

- **Approval.** Read from the committed `ci/matrix-approvals-v1.json` at the plan's
  source commit, which must be in the default branch's history. A working-tree edit or
  an unmerged branch approves nothing. The file is empty, and only the synthetic matrix
  runs without an approval. The planner also accepts only that matrix's producer, so a
  real experiment needs a reviewed planner change as well as an approval.
- **Identity.** The plan names the clean source commit and carries its own digest.
- **Revalidation.** `execute` and `check` derive the plan and its authorization again
  and refuse any difference before starting anything.
- **Budgets.** Wall time, CPU time, address space and file size per attempt, and
  `serial_seconds` for the run. Attempts run one at a time, below the concurrency cap.
- **Accounting.** `attempts` is the maximum per job; a retry follows only a failure or
  timeout and the failed attempt stays recorded. Cancelled, timed-out and never-started
  attempts are written to the journal, and `check` accepts only a run in which every
  planned job completed. A killed process leaves `running`, which `check` refuses.

`report-schema-v1.json` is a closed, separate engineering report, not a shared
scientific result or bundle. Successful records carry contract/issue/fixture IDs,
source commit/dirty flag/file hashes, observations and explicit limits. A failed
CLI call overwrites the requested output with a closed failure record and exits
1, so stale success cannot survive a failure. Inconclusive/unsupported/canceled
records cannot pass `check_report`; skipped is not a successful outcome. Direct
reference processes have no hosted receipt IDs; hosted workflow logs are linked
separately and must name their actual source. All publication records are
`approved=false`, with no scientific claim IDs. These records do not authorize
public scientific exports or adopt evidence into the manuscript registry.
