# CPU result, summary and artifact checks

The inspected main revision was `1a8192fb1552ae4e124ef305841e81f540079d43`. It contains the
1.0.0 and 1.1.0 schemas, the proof-result validator, the journal summary and the public-report
verifier. The [hosted CPU proof job](https://github.com/FZKML/fzkml/actions/runs/45717479071/job/139567142536)
completed its tiny-reference profile. The run's artifact inventory contained zero entries.
The measurements below are reproducible locally with the repository's pinned tools.

## #15 · Validate a CPU result

In a clean checkout of that main revision, with the pinned Rust and Python tools available, run

```sh
./scripts/research init tiny-reference && ./scripts/research run tiny-reference
PYTHONPATH=src uv run --locked python - <<'PY'
from pathlib import Path
from fzkml_ci.research import proof_results
from fzkml_ci.validate import load, validate_bundle
from hashlib import sha256
from subprocess import check_output
p = Path("research/proof-results.json")
bundle = load(p)
proof_results(bundle)
validate_bundle(bundle, load(Path("claims/registry.json")))
row = next(r for r in bundle["results"] if r["scenario"]["id"] == "tiny-proof")
assert row["provenance"]["source_commit"] == check_output(["git", "rev-parse", "HEAD"], text=True).strip()
fixture = Path("assets/public/numeric-v1.json")
assert row["scenario"]["dataset"]["version"] == "numeric-v1"
assert row["scenario"]["dataset"]["digest"] == "sha256:" + sha256(fixture.read_bytes()).hexdigest()
print(bundle["schema_version"], row["outcome"]["status"], sha256(p.read_bytes()).hexdigest())
PY
```

The producer and both validators passed. One fresh public-arithmetic Groth16 proof
produced three related records; five mandatory negative checks rejected. The recorded
result was `1.1.0 successful`. The bundle SHA-256 for this repetition was
`d1c963b628197fa68ad5955a8d399bdb4671fd0067d90ea0a6c46daf00edd8be`.
Fresh keys and timings change the bundle digest across runs. The fixture digest was
`454af1102b6eff77c878b9012600320bdb25c797447ff067c716ea9242d693b8`.
The record identifies Rust 1.85.1, Python 3.11.14, the dependency digest, Darwin
arm64, 19,327,352,832 bytes of RAM, and no accelerator. Execution was local with
null workflow IDs and an unavailable hosted image revision. The scientific bundle
remains local with publication review pending. Existing schema compatibility tests
cover local and hosted identities.

## #17 · Read the job summary

Run these commands at the PR revision.

```sh
PYTHONPATH=src uv run --locked python -m fzkml_ci.job_summary
PYTHONPATH=src:tests uv run --locked python -m unittest -v test_pipeline.JobSummaryTests
```

The first command reads the committed `examples/results.json` blob and links to that
blob at the checked-out SHA. All five historical fixture rows say `not-run` and
show their reason. The CPU proof and conformance jobs continue to summarize their
own execution journals. The mixed-case test uses the existing validator fixture
with 2 s and 4 s dummy measurements, an explicitly skipped scenario encoded as
`not-run`, and failed attempts with timeouts. It also checks rejection of a
publication-pending record. Fixture timings have no benchmark interpretation.

## #18 · Exercise the publication boundary locally

Use a **disposable checkout** with a fresh output directory. These commands modify two
fixture inputs in that checkout. The empty example registry keeps the exercise synthetic.

```sh
cp examples/claims.json claims/registry.json
./scripts/build-public-report && ./scripts/verify-public-report
mv dist permitted-report
cp -R permitted-report dist
python -c 'from pathlib import Path; Path("dist/report.md").write_bytes(b"x" * 1_000_001)'
./scripts/verify-public-report  # expected exit 1, file-size-limit
mv dist oversized-report
python - <<'PY'
import json
from pathlib import Path
p = Path("examples/results.json")
bundle = json.loads(p.read_text())
bundle["results"][0]["witness"] = "DUMMY-RESTRICTED-CANARY"
p.write_text(json.dumps(bundle))
PY
./scripts/build-public-report  # expected exit 1, bundle-schema-invalid
test ! -e dist
```

On the pinned main revision the permitted six-file tree regenerated and verified.
The one-byte-over-limit file failed verification. The restricted field failed before
creation of the output directory. Both logs contained only the validation code.
The protected scientific publisher has separate requirements. Running
`./scripts/s04-report --verify` locally refused publication. The wrapper now forwards
`--verify` to Python so the hosted verifier selects the comparison branch.
The [main publication run](https://github.com/FZKML/fzkml/actions/runs/45717479224)
was pending at inspection. The policy is proposed and its human approval is null.
