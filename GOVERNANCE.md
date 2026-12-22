# Governance and review

## Authority and decisions

Consenting maintainers are recorded in MAINTAINERS.md. Routine changes go
through a pull request with passing applicable checks and documented
validation. A sole maintainer may review their own routine work, record that
review in the pull request, and merge once the requirements are met. Release
authority belongs to a listed maintainer after the release checklist and
required reviews pass.

Protocol, cryptography, privacy, learning-validity, provenance-policy, or review
control changes need a public design issue stating the alternatives, assumptions,
affected claims, validation plan, and decision rationale. A qualified reviewer
independent of the author must approve security-sensitive changes. Record the
reviewer, reviewed revision, scope, and decision in the pull request before
merging. Cross-domain changes need evidence of review for each affected domain.
Keep the pull request open until the required independent review is recorded.

For contested protocol decisions, record objections and seek an independent domain
review. The maintainer records the resolution and dissent with a rationale; absent
adequate review or consensus on security assumptions, keep existing behavior and
defer the change. Conduct matters use the private route in CODE_OF_CONDUCT.md.

Maintainers join only with explicit consent, demonstrated contribution/review
capacity, a recorded appointment decision, and verified repository permissions.
Departures and succession require a recorded handover of review/release/security
responsibilities, contact routes, and access. If the sole maintainer is unavailable,
releases pause; contributors may propose a successor or maintain a clearly labeled
fork, but cannot claim existing authority without an authorized transfer.

## Review configuration

`.github/CODEOWNERS` routes owner review for protocol, cryptography, learning,
claims, provenance, and CI paths, including CODEOWNERS itself. GitHub uses the
last matching pattern.

In sole-maintainer mode, protect `main` with required pull requests, resolved
conversations, and passing `governance` and `dco` checks on an up-to-date
branch. Apply the protection to administrators. Disable direct-push bypasses,
force pushes, and deletion. Set required approvals to zero and turn off
mandatory code-owner approval and approval of the most recent push. Use
[GOV-05](https://github.com/FZKML/fzkml/issues/5) to track the review decision
and configuration evidence.

The GitHub approval settings apply to every pull request. The maintainer must
enforce the independent-review requirement for security-sensitive changes,
including changes to CODEOWNERS, workflow files, governance policy, and
validators. DEC-2 (2026-12-04) recorded that no independent reviewer had been
appointed and that the maintainer's review of workflow changes and the
OS-27/OS-28 protocol designs did not satisfy that requirement.

`docs/FOUNDATION-EVIDENCE.md` records the original configuration verification
and gaps. After owner, access, ruleset, or workflow changes, verify PR routing
and status-check enforcement through GitHub. Verify independent-review
evidence on the affected pull requests.

## Releases

A release sign-off records the exact commit/tag, actual passing checks, claim
status, known limitations, provenance/terms review, archive contents, contact
readiness, independent approvals, and citation version/date. A release
requires documented approval from a qualified reviewer independent of its
author. Do not release while mandatory review or reporting-channel verification
remains pending. Announce scientific results only to the extent supported by
linked evidence.

## Pilot readiness and operating-system coordination

No multi-institution trial or scale claim starts until the maintainer signs
`governance/pilot-readiness-v1.json` (#213). The checklist names participating
institutions and their signed authorization, data rights and release audience, an
independent reviewer and the reviewed commit, the registered profile ID, the
threat model copied from the profile file, the incident owner and contact, four
separately measured cost rows (client, recipient, verifier, proof generation),
a rollback plan, and separate training-client and recipient rosters with their
operators. `uv run --locked python scripts/check_governance.py --pilot-readiness
governance/pilot-readiness-v1.json` fails while any entry is empty or TBD, when a
recipient is identified with a training client, or when a multi-institution
recipient is operated by a client or coordinator operator. A complete checklist is
an administrative record, not a security or privacy finding.

The runtime-scope decision is ADR-003 (`docs/ADR-003-RUNTIME-SCOPE.md`, DEC-4).
`governance/os-epic-v1.json` lists every operating-system issue with one stage,
entry condition, exit test and owner; `scripts/check_os_epic.py` checks it offline
and, given an issue export, that every `[OS-nn]` issue appears exactly once.
