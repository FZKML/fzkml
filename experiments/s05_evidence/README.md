# Evidence for each S05 study

[studies-v1.json](studies-v1.json) has one entry per study, for the CI owners (#115, #116, #118,
#119, #120) and for reviewers. Each entry gives:

- the issues and pull requests it serves;
- what it shows and what it does not show;
- the command that checks the retained result, and the commands that run it again;
- the records and fixtures, with digests;
- tests that change the evidence and must be refused;
- what is still needed before its issues can close.

A changed record fails `tests/test_s05_evidence.py` until its digest is updated here.

## Record for the outcome gate (#119)

`src/fzkml_ci/evidence_gates.py` reports both protected arms as unsupported because no matched
relation existed. [gate-seeds-v1.json](gate-seeds-v1.json) holds genuine runs of the gate's own
seeds, 17, 23 and 41, which the matched study had left out:

- `protected_plus_proof` can become `completed`. In every seed the released model equals the
  gate's own reference, and each round has three proofs. The scope is one weight, three clients,
  one process and one host. A proof covers one client's local step, not the truth of its record.
- `protected_federated` stays `unsupported`. The reason changes: the protocol refuses a
  contribution without a valid proof.

The owner of the gate decides whether to use this. Nothing here changes the gate.

```bash
cargo build --release --locked -p fzkml-core --bin fzkml-matched-arms
uv run --locked python experiments/s05_evidence/gate_seeds.py --output GATE.json
PYTHONPATH=.:src uv run --locked python -m unittest tests.test_s05_evidence
```
