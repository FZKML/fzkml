# Public evidence boundaries

| Output | Producer and gate | Tested boundary |
| --- | --- | --- |
| Job summaries | Research journal schema and CI-25 result renderer | Typed, bounded public metadata. Raw prover and participant logs stay outside artifact inputs. |
| Scheduled research | `scripts/research verify-journal` and `verify-artifacts` | Exact journal/receipt schemas and a constrained artifact directory before upload. |
| Protected reports | Shared report rendering and exact verification under the proposed publication policy | Nested JSON keys and decoded/serialized synthetic canaries reject. The output directory rejects extra files, links and excess sizes. |
| Reconciliation | Metadata-only workflow reconciliation | Missing journals retain unknown repetition outcomes. |
| Tagged evidence | `scripts/release-evidence` | Version 2 closed inventory, exact bounded Git archive comparison, lock-derived inventory, scoped proof receipt and result binding, then signature verification. |

Synthetic markers cover witness material, participant records, unreleased
transcripts and restricted datasets. The tests exercise a canary inside an
escaped JSON value, a nested recovery object, a rendered Markdown file and
a rehashed compressed source archive. The archive is compared without
extracting its members. The archived source may contain intentionally
checked-in synthetic regression code. A newly introduced payload cannot be
substituted for that pinned source by changing only its manifest digest.

The proof receipt records the hosted execution and mandatory adversarial
outcomes for the named public arithmetic relation. A protected release still
requires actual publication authorization and independently verified
attestations. The existing result schema recognizes the protected reports workflow. It
does not recognize the tagged release workflow as a result producer. A
reviewed change to the producer schema or an approved handoff from protected
reports is still required, along with an actual digest-bound approval.
The hosted producer emits approval pending. No published release exists as of this
audit. The older synthetic inventory fixtures in the integration audit
tested the earlier manifest format.

These are bounded controls for known prohibited keys, marker strings,
archive mismatches and named artifact shapes. They do not establish
confidentiality under arbitrary encodings, identify every private dataset,
or substitute for a human audience/role review. Production participant
transcripts, authenticated recovery views and complete side-channel checks
remain outside these fixtures.
