# Synthetic M5 model-family references

This package addresses #93–#96 with five small offline references. The original
Apache-2.0 fixture has bounded records and uses no manuscript inputs.
Every run tracks process CPU and peak traced Python allocations per workload.
Those measurements include the positive reference only and are not host RSS or
edge-network measurements. The runner separately requires each invalid input
to fail for the named reason. All five proof relations are unproved and privacy
proofs remain unsupported.

| Issue | Input rows and split | Deterministic baseline and fitted result | Negative fixture |
| --- | --- | --- | --- |
| #93 | `(pair_id, visible integer)` and `(pair_id, masked target integer)`; 4 training and 2 held-out IDs | Predict masked view from its aligned counterpart. Marginal mean MSE 9, paired least squares 0, swapped labels 36 with identical marginals. | Unmatched pair ID rejects. |
| #94 | `(user_id, context, item_id)`, public item tags and allowed tags; 4 training and 2 disjoint held-out users | Item-tag hit@1 is 1/2 for global popularity and 1 for context-conditioned counts. | Unapproved item link rejects. |
| #95 | `(entity_id, event_time, phase, target)`; 4 training and 4 held-out rows with distinct entities and later times | Global training mean MSE 5/2, fitted phase means 1/4. | Training after the evaluation cutoff rejects. |
| #96 denoising | `(entity_id, noisy scalar, clean scalar)`; 4 training and 4 held-out IDs | Fit shrinkage 1/2. The noisy-input baseline and three successive denoising steps give MSE 5, 1/8, 61/32, 493/128. Twelve held-out denoiser calls execute. | Overlapping training and held-out ID rejects. |
| #96 world model and agent | `(state, action, next_state, reward)` plus `(episode_id, start_state, horizon)`; train on 4 table entries and run 2 unseen episode traces with horizons 3 and 4 | An explicit finite simulator executes 14 steps across always-stay and the learned greedy policy. Returns [0,12] versus [7,12]. | Incomplete training transition table rejects. |

Row arity, integer/string domains, bounded row counts, split rules and the
workload-specific constraints are enforced by the reference. The correspondence
result uses an authorized pair table and exposes cleartext paired views to its
tiny trainer. The recommender gives each synthetic user one authorized edge and
does not execute embeddings, message passing or negative sampling. The forecast
uses later held-out rows at new synthetic entities. It complements the simulated
edge schedule study in [PR #160](https://github.com/FZKML/fzkml/pull/160).
Real device, transport and resource admission measurements remain open.
[PR #158](https://github.com/FZKML/fzkml/pull/158) and its tiny neural proofs cover
different statements. No native proof backend is invoked here.

One denoising step helps in this small fitted example; iterating the same
operator degrades held-out quality. This is a different fixture from the
[untrained denoiser in PR #132](https://github.com/FZKML/fzkml/pull/132).
The simulated agent sees all four transitions in training, so the result
measures rollout policy behavior in its known table. Actual diffusion sampling,
image quality, world-model generalization, reward authenticity, adaptive
transcript privacy and operational control safety remain separate work.

```sh
python experiments/m5_s03_families/run.py
```

The [raw observation](observation-v1.json) includes the clean calculation SHA,
fixture hash, exact quality results and per-workload resource measurements.
