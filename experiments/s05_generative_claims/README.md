# What the generative and agent toys do and do not show (#96)

`claims-v1.json` states the claim boundary for diffusion models and for world models with
agents. The bounded experiment itself is already in
[`m5_s03_families`](../m5_s03_families/README.md). The test here reruns it and checks that the
manifest counts its full path: 12 denoiser calls and 14 environment steps.

Four things are kept apart, because evidence for one says nothing about the others:

- a proof that a model was **trained** as claimed
- a proof that a **sample or action** came from that model, which must cover every step
- evidence that a **reward or environment event** really happened
- **privacy** of a transcript in which later queries depend on earlier answers

None of them is proved. Both toys are transparent reference runs on public synthetic data. In
the toy, the error falls from 5 to 1/8 after one denoising step and climbs back to 493/128 after
three, so a result for one step cannot stand in for the full path.

Expanding to a real model first needs the follow-up experiment in the manifest. It is specified
and has not been run. The specification comes from the unmerged
[PR 132](https://github.com/FZKML/fzkml/pull/132).
