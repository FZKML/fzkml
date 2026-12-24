# Experiments that need something outside this repository (#87, #91, #95, #105, #106)

**None of these has run.** [requirements-v1.json](requirements-v1.json) states, for each issue, the
missing resource, licensed candidates, the commands that exist today, the code still to be written,
hardware, budget, analysis, expected evidence and how failures count.

| Issue | Missing | Runnable once it exists? |
| --- | --- | --- |
| #87 | A licensed small transformer, or a decision that the synthetic backbone is enough | No, a runner is needed |
| #91 | The same model and a machine. Certified latency also needs a new proof relation | No, a runner is needed |
| #95 | Two physical edge devices | No, a device runner is needed |
| #105 | An approved study with institutions | The analysis is; the study is not |
| #106 | Two different machines | **Yes** |

Licences are those stated on the linked pages on 2026-12-23. They still need the terms review that
`assets/manifest.json` requires before anything is downloaded. Seeds, clients and thresholds are
proposals until the plan is committed, which must happen before the first run.

[authorization-template.md](authorization-template.md) is for the owner of a machine, dataset or
institution.

## Two machines (#106)

Build and run the matched arms on each machine from the same clean commit, then compare:

```bash
cargo build --release --locked -p fzkml-core --bin fzkml-matched-arms
uv run --locked python experiments/s05_matched_arms/run.py --output HOST-A.json
uv run --locked python experiments/s05_external/compare_hosts.py HOST-A.json HOST-B.json
```

The comparison refuses partial or altered runs, different commits or plans, hosts with the same
processor and system, and runs whose released models differ. The host description comes from the
record itself, so it does not prove that the machines are different. The signed authorization names
them. All roles still run on one machine at a time.
