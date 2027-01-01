# Load bounds of the pilot-a1 roles (#77)

The authority, the coordinator and the recipients each bound the connections, bytes and
work they accept. `crates/fzkml-run/src/load.rs` holds the values (`PILOT_A1`). There is
no option to change them.

## Bounds, per role process

| Bound | Value | When it is reached |
|---|---|---|
| Open connections | 32 | `connection-limit`; the connection is closed unread |
| Of these, held by clients | 16 | `connection-limit` after the hello; the other places stay free for the coordinator and the operator |
| One frame | 65,536 bytes | `oversized-frame`, from the length alone |
| Bytes read or held at once, for clients and before a hello | 1 MiB | `verification-queue-full`; the frame is not read and the connection is closed |
| Further bytes for the coordinator and the operator | 256 KiB | the same |
| Waiting submissions | 8, of which 2 for one client key | `verification-queue-full`; the connection stays open |
| Wait for a worker | 30 s | the same |
| Proofs the authority checks at once | 2 | the next one waits |
| From connecting to a complete hello | 5 s | `role-unavailable` |
| From the first byte of a frame to its last | 10 s | `role-unavailable`; bytes that keep trickling in do not extend it |
| Between two frames | 120 s | `role-unavailable` |
| Age of a connection | 900 s | `role-unavailable`; it takes no further frame |
| Peers still connected when the role stops | 5 s | closed |

A submission passes these steps:

1. The authority checks the client key and the enrollment. A submission that fails here
   takes no worker and no place in the line.
2. It waits for a worker, first come first served. The enrollment is checked again after
   the wait.
3. A worker checks the proof and the acknowledgements, without the ledger lock. `status`
   and `cancel` therefore do not wait for a proof.
4. The ledger commits it in one transaction, which checks the writer epoch, deadline,
   phase, parent, revocation and uniqueness again.

**A refusal for load is not a verdict.** It happens before the proof is checked, writes no
ledger row, uses no release slot, and does not show in `status`. The same bytes may be
sent again.

**Retries.** A client that is refused for load sends the same stored bytes again, up to 8
times, after 0.2 s doubling to 5 s, each wait shortened at random by up to half. After
that it exits 3 with the code, and running the same command again is safe. The operator
commands and the coordinator's requests to recipients retry in the same way.

**Stopping.** When the coordinator has its three submissions it accepts no new connection.
Work already in the line is finished. Peers get 5 s to finish. Before this change one
silent connection could delay the release by up to 120 s, and one that sent a byte now and
then could delay it without limit.

## Reading the figures

`run/metrics/<role>-<pid>.json` has a `load` object: peak connections and bytes, refusals
per code, and for each line the peak depth, the peak number of workers, and the wait and
work times in microseconds (p50, p95, p99, max). Percentiles are the upper edge of a
bucket twice as wide as the one before, so they can read up to twice the true value.
Refusals are all counted, but each code is logged at most once a second, so a flood does
not fill the disk.

## Measured

One run of each stress test on a shared 4-core container, release build, synthetic
inputs. This shows that the bounds hold, not how fast the system is.

```bash
cargo test --release --locked -p fzkml-run --features fault-injection --test load -- --nocapture --test-threads 1
```

**Verification at the authority.** 24 coordinator connections sent 192 submissions in 8
waves: valid ones, exact repeats of them, and genuine proofs that belong to another
client. Each of the three client keys had one valid and one
invalid body.

| Figure | Value |
|---|---|
| Accepted, new or as an exact repeat | 37 |
| Refused after checking the proof (`invalid-private-transition-proof`) | 33 |
| Refused for load (`verification-queue-full`) | 122 |
| Peak waiting / workers / connections | 6 / 2 / 25 |
| Peak bytes held | 55,446 |
| Checked per second, over 0.37 s | 190 |
| Wait for a worker, p50 / p95 / p99 | 8.2 / 12.1 / 12.1 ms |
| Answer to an admitted submission, p50 / p95 / p99 / max | 11.4 / 16.6 / 17.6 / 17.6 ms |
| Peak memory of the authority | 11.4 MB |
| Ledger afterwards | 3 accepted rows, 3 `submission-accepted` events, round `open`, no release |

**One round under mixed load.** 20 silent connections each on the coordinator and on
recipient 1, renewed as they ended, four peers sending oversized or unreadable frames, and
two sending invalid proofs with client 3's key, while the three real clients ran at once
and client 1 ran twice.

| Figure | Value |
|---|---|
| Silent connections / oversized or unreadable frames / invalid proofs | 72 / 886 / 215 |
| All three clients accepted after | 2.3 s |
| Peak connections, coordinator / recipient 1 | 27 / 21 |
| Peak bytes held by the coordinator | 7,876 |
| Peak memory, authority / coordinator / recipient 1 | 8.5 / 6.5 / 11.9 MB |
| Result | one release, model 9, one publication, 3 `submission-accepted` events |

## Limits

- **A local process that fills all 32 places again and again can keep clients out.** The
  sockets are in a `0700` directory, so it already runs as the same user. Nothing is
  released or recorded wrongly; the round only does not advance.
- The coordinator forwards one submission at a time. With one coordinator the authority
  therefore checks one proof at a time; two at once needs a second coordinator connection.
- Identical submissions are not merged while they wait. The two places per client key
  bound them, and the ledger accepts one.
- A client that disconnects while it waits keeps its place until its turn, at most 30 s.
- The byte bound counts encoded frames. Decoded messages and the proof library need more.
- One host and one user. No network, no independent review, and no claim beyond pilot-a1.

The queue in `experiments/s07/verifier-queue` stays as a separate reference. The roles do
not use it: each connection already has its own thread, so they need a line to wait in, not
job tickets and callbacks.
