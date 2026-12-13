# Replay a native pilot-a1 ledger

The adapter covers one stopped pilot-a1 run at a time. It uses the bounded
CI-16/17 state transitions from PR #131 and the adapter obligations in PR #161.
It reads the hash-checked native events and durable admission, observer and
release identifiers, then verifies the genuine receipt in a separate process
before projecting a successful release.

| Native evidence | Reference transition or check |
| --- | --- |
| Admission event and durable accepted serial | First arrival fills `c0`. The digest of the other two ordered arrivals fills `c1` after both arrive. Report native order and match the durable set. |
| Frozen cohort and reservation | Require three native admissions before freeze and freeze before reserve. Keep the possible-disclosure charge on abort. |
| Observed clean sum and verified threshold shares | Require observation after reservation. A separately verified receipt supports two share steps and a single release. |
| Durable release, status and outbox | Compare the same native release ID in all three, count one release event and at most one publication. |
| Abort | Project the terminal abort with its durable disclosure classification and no new release. |
| Observer rows | Preserve observer, kind, release ID, ordinal and accounting status. Check ordinal order and released row scope. |

The projection uses the fixed reference head label `h0` for each run. Use
`fzkml-verify receipt --chain` to verify actual parent linkage separately.
The adapter omits process IDs, times, packets, share contents and observation
values. The two-slot model cannot establish all native worker interleavings,
share or timeout ordering, or distributed consensus. Possible and observed
clean sums remain unprotected. The native K0–K6 and role tests exercise storage
and process faults separately.

After fetching PR #131's pinned commit, use a clean synthetic demo directory
and pass the release ID named by the first round of its report.

```sh
demo="$(mktemp -d)"
scripts/demo-multiprocess "$demo" --rounds 2
refdir="$(mktemp -d)"
git show 91445ba22f57eaa25ccbdefc074670a7aef08993:specifications/ci_assurance/rounds.py > "$refdir/rounds.py"
release="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["rounds"][0]["release_id"])' "$demo/demo-report.json")"
python3 scripts/replay_native_round.py --runtime target/release/fzkml-run \
  --setup "$demo/setup" --ledger "$demo/authority/ledger.sqlite" \
  --reference "$refdir/rounds.py" --verifier target/release/fzkml-verify \
  --receipt "$demo/$release.json" --anchors "$demo/anchors.json" \
  --role-logs "$demo/run/logs"
```

The report's `source` object records the checkout `commit`, a `dirty` flag
from `git status --porcelain` (both null outside a Git checkout) and the
SHA-256 of the `--runtime` and `--verifier` binaries as `runtime_sha256` and
`verifier_sha256` (a bare name is resolved on `PATH`; null without a verifier).

The optional role-log input checks that the coordinator reports the verified
release ID and each receipt share has a successful aggregate event at the
corresponding recipient. The report retains per-role input order and refusal
codes and omits timestamps and process IDs. It rejects a substituted release
ID in the coordinator trace. These logs provide process-level conformance
evidence. The hash-checked ledger and verified receipt supply the durable
identities.

For round two, select `rounds[1]`, `setup-round-2`, and `run-2/logs`. For the abort case, use
`fzkml-run demo --out DIR --variant b --verifier target/release/fzkml-verify`
and omit the receipt options from the replay. The two released rounds should
each show one published release and 14 observer rows. The pre-disclosure
abort should have no release, no publication and no disclosure charge.
The adapter rejects a duplicate release and a release reordered before
reservation as two explicit mutations of the native trace.
