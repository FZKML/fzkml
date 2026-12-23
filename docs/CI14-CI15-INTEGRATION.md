# CI-14 / CI-15 main integration audit

On 2026-11-29, main was inspected at
`1a8192fb1552ae4e124ef305841e81f540079d43`. PR133's head
`468ef1a36a0cc1af7926753a542b675b4aba8814` and its merge
`6d832d6704d4f4956ba5829924e2c50ac7b62b1f` are not ancestors of that
main revision. Content comparison confirms the gate files are absent, not merely
renamed commits after a history rewrite. PR133 merged into
`codex/s04/model-capacity`; that did not activate these gates on main.

This integration reuses PR133's numerical generator, original fixtures, native
adapter and proof controller unchanged. It adds only their runtime dependencies,
inventories, targeted tests and mandatory CPU workflow calls. The unrelated
benchmark, review-packet and book-report commands from PR133 are excluded.
No core arithmetic/cryptography, scientific claims or shared evidence schemas
are changed. Session01's existing `./scripts/ci-evidence` step is preserved;
shared workflow ownership was coordinated with Session01.

The conformance job invokes `./scripts/assurance golden`. It compares independent
Python Fraction/struct calculations with actual Rust CLI output:1040 rounding
vectors,7 signed/Fr encodings,36 bounded batches and11 invalid inputs. Its three
intentional rounding-tie, negative-division and byte-order mutations must disagree
with actual native output even when that process exits0. Regeneration/digest
checks supplement native comparison; they do not replace it.

The proof job invokes `./scripts/assurance proof`. Rust creates a fresh
ResearchSession and actual Groth16 proof, then calls the existing native verifier
using the controller-owned key. Neither a receipt-supplied key nor its exit code
is an authorization. Ten zero-exit invalid receipt cases are rejected, including
mock, development, substituted/forged key identity, fake proof, changed output,
trailing bytes, skipped, unsupported and canceled execution. Unit tests select
actual mock/development/substituted-key candidates from the native producer,
observe producer exit0 and require the Python authenticity gate to reject them.
A positive/zero-exit mock receipt cannot satisfy the genuine check.

Reproduce with the repository's pinned uv0.13.17, Python3.11.14 and Rust1.85.1:

```sh
uv sync --locked
./scripts/assurance golden
./scripts/assurance proof
PYTHONPATH=.:src uv run --locked python -m unittest discover -s tests -p test_assurance.py -v
./scripts/validate
```

The targeted test command builds on the release binaries produced by the gate
scripts. The CI validation script builds them before running the targeted tests.
Runtime manifests in ignored `reports/assurance/` preserve actual source commit,
dirty flag, tool/hardware provenance and failure results. Clean local standard
proof results have null workflow IDs, empty scientific claim IDs and
publication approved=false. No scientific/security/DP or independent-review
claim follows from CI success.

Both workflow steps are mandatory without continue-on-error or skip conditions.
`required-cpu` requires successful validate/proof/conformance/registry jobs;
a failed or skipped proof/conformance job cannot satisfy it. As observed on the
main revision above, branch protection requires only governance and dco, with
strict=true. The maintainer still needs to review/merge this integration and
activate the exact `required-cpu` check in branch protection or the applicable
ruleset. No merge, auto-merge, branch-protection or ruleset mutation is performed
by this audit. The scientific publication policy remains proposed with null
human approval; updating its existing Cargo pins does not approve a new producer.
