# Privacy claims that pilot-a1 does not support, version 1 (FZK-R029, #57; S02-E3)

No pilot-a1 receipt, report or publication may state or imply any row below. The list
describes the runtime on `main`. It is not a review, and an absent row is not a supported
claim. A change needs a new version of this file, because receipts are meant to name it by
digest. **They do not do so yet:** that needs a receipt field from S03
(`receipt-privacy-statement-request-v1.json`).

| ID | Unsupported claim | Why |
| --- | --- | --- |
| U1 | A released model is differentially private | The runtime adds no noise |
| U2 | A privacy budget is tracked or enforced | The accountant is a Python reference only |
| U3 | The coordinator, authority or auditor cannot see the weighted sum | Each can rebuild it from the shares it holds |
| U4 | Client updates stay hidden from any two recipients | Two recipients' shares rebuild every update |
| U5 | One update stays hidden if the other two clients cooperate with a holder of the sum | They subtract their own updates |
| U6 | The released model hides its inputs | It is a fixed function of the weighted sum and can narrow down the inputs |
| U7 | Commitments, shares and proofs have a reviewed hiding bound | The review in #107 is open |
| U8 | Status, rejection codes, logs or timing reveal nothing about private data | No mechanism covers them |
| U9 | A person is protected | The unit is one client's record; the roster does not prove who a person is |
| U10 | A small cohort, sampling or shuffling gives extra privacy | The cohort is fixed and public; no amplification is proved |
| U11 | An abort or retry reveals nothing | An abort reason can depend on private data |
| U12 | A valid proof shows that noise came from an honest, unused seed | No proof covers entropy |
| U13 | A passing test or audit establishes a privacy guarantee | Tests can find leaks; they cannot rule them out |
