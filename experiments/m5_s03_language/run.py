"""Offline small-language adaptation, controlled retrieval and transfer."""

from __future__ import annotations

import hashlib
import json
import platform
import subprocess
import time
import tracemalloc
from collections import Counter
from fractions import Fraction as Q
from pathlib import Path

HERE = Path(__file__).resolve().parent


def pairs(sentence: str, vocabulary: tuple[str, ...]) -> list[tuple[str, str]]:
    words = sentence.split(" ")
    if len(words) < 2 or any(word not in vocabulary for word in words):
        raise ValueError("tokenizer-domain")
    return list(zip(words[:-1], words[1:], strict=True))


def fit_adapter(
    rows: list[tuple[str, str]], scores: dict[str, tuple[Q, ...]], vocabulary: tuple[str, ...]
) -> tuple[Q, ...]:
    gradient = [Q(0)] * len(vocabulary)
    for context, label in rows:
        for i, word in enumerate(vocabulary):
            gradient[i] += int(word == label) - scores[context][i]
    return tuple(value / (2 * len(rows)) for value in gradient)


def score(
    table: dict[str, tuple[Q, ...]], rows: list[tuple[str, str]], vocab: tuple[str, ...]
) -> dict:
    return {
        "rows": len(rows),
        "mean_brier": sum(
            sum((v - int(w == y)) ** 2 for v, w in zip(table[x], vocab, strict=True))
            for x, y in rows
        )
        / len(rows),
        "top1_correct": sum(
            vocab[max(range(len(vocab)), key=table[x].__getitem__)] == y for x, y in rows
        ),
    }


def retrieve(principal: str, query: str, vocabulary: tuple[str, ...]) -> tuple[str, ...]:
    documents = (
        ("alpha-1", "alpha", "east solar ok"),
        ("alpha-2", "alpha", "east wind alert"),
        ("beta-1", "beta", "west wind hold rosebud"),
    )
    if principal not in {"alpha", "beta"}:
        raise PermissionError("unauthorized-principal")
    tokens = query.split(" ")
    if any(token not in vocabulary for token in tokens):
        raise ValueError("tokenizer-domain")
    query_set = set(tokens)
    eligible = [(key, set(body.split(" "))) for key, owner, body in documents if owner == principal]
    scored = [(Q(len(query_set & doc), len(query_set | doc)), key) for key, doc in eligible]
    return tuple(
        key for similarity, key in sorted(scored, key=lambda x: (-x[0], x[1]))[:1] if similarity
    )


def run() -> dict:
    raw = (HERE / "model-v1.json").read_bytes()
    data = json.loads(raw)
    vocab = tuple(data["tokenizer"]["tokens"])
    counts = Counter(pair for text in data["pretraining_corpus"] for pair in pairs(text, vocab))
    weights = {x: tuple(counts[x, y] + 1 for y in vocab) for x in vocab}
    if any(list(weights[x]) != data["weights"][x] for x in vocab):
        raise ValueError("pretraining-weight-drift")
    frozen = {x: tuple(Q(v, sum(row)) for v in row) for x, row in weights.items()}
    corpus = data["local_corpus_by_client"]
    test = data["holdout_corpus"]
    if set(test) & {text for local in corpus for text in local}:
        raise ValueError("sequence-split-overlap")
    locals_ = [
        [
            pair
            for text in group
            for pair in pairs(text, vocab)
            if pair[0] in {"solar", "wind", "hold"}
        ]
        for group in corpus
    ]
    eligible = (0, 1, 2)
    updates = {i: fit_adapter(locals_[i], frozen, vocab) for i in eligible}
    mass = sum(len(locals_[i]) for i in eligible)
    adapter = tuple(
        sum(updates[i][j] * len(locals_[i]) for i in eligible) / mass for j in range(len(vocab))
    )
    # Fixed rank-one gate activates on the three supported contexts. Projection
    # clips negative scores and renormalizes so Brier uses probabilities.
    adapted = {}
    for x, probabilities in frozen.items():
        row = (
            tuple(max(Q(0), v + adapter[j]) for j, v in enumerate(probabilities))
            if (x in {"solar", "wind", "hold"})
            else probabilities
        )
        adapted[x] = tuple(v / sum(row) for v in row)
    test_pairs = [pair for text in test for pair in pairs(text, vocab)]
    baseline_score = score(frozen, test_pairs, vocab)
    adapted_score = score(adapted, test_pairs, vocab)

    allowed = retrieve("alpha", "east solar", vocab)
    forbidden = retrieve("alpha", "west hold rosebud", vocab)
    beta = retrieve("beta", "west hold rosebud", vocab)
    try:
        retrieve("unknown", "east solar", vocab)
    except PermissionError:
        unauthorized = True
    else:
        raise AssertionError("unauthorized request accepted")
    if (allowed, forbidden, beta) != (("alpha-1",), (), ("beta-1",)):
        raise ValueError("unexpected-retrieval-outcome")

    # One exact student step per released teacher distribution, from uniform.
    teacher_contexts = ("solar", "wind")
    uniform = tuple(Q(1, len(vocab)) for _ in vocab)
    student = {x: uniform for x in vocab}
    release = {x: adapted[x] for x in teacher_contexts}
    for x in teacher_contexts:
        student[x] = tuple((a + b) / 2 for a, b in zip(uniform, release[x], strict=True))
    transfer_pairs = [(x, y) for x, y in test_pairs if x in teacher_contexts]
    preferences = (("solar", "alert", "ok"), ("wind", "alert", "ok"), ("solar", "ok", "alert"))
    member, control = vocab.index("rosebud"), vocab.index("thimble")
    unrecognized_token_rejected = False
    try:
        retrieve("alpha", "synthetic-unknown-token", vocab)
    except ValueError as exc:
        unrecognized_token_rejected = str(exc) == "tokenizer-domain"
    if not unrecognized_token_rejected:
        raise ValueError("unexpected-tokenizer-outcome")
    return {
        "model": data["model"],
        "model_license": data["model_license"],
        "dataset_license": data["dataset_license"],
        "tokenizer": data["tokenizer"],
        "weights_sha256": hashlib.sha256(
            json.dumps(weights, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
        "fixture_sha256": hashlib.sha256(raw).hexdigest(),
        "numeric": "exact Fraction; lexical whitespace tokenizer; add-one bigram; clipped scores",
        "budget": {
            "clients": 4,
            "eligible_ids": eligible,
            "records_seen": [len(r) for r in locals_],
            "scored_training_pairs": mass,
            "steps_per_eligible_client": 1,
            "learning_rate": Q(1, 2),
            "frozen_parameters": len(vocab) ** 2,
            "trainable_parameters": len(vocab),
            "rank": 1,
            "frozen_feature_lookup_coordinates": (mass + len(test_pairs)) * len(vocab),
        },
        "adaptation": {
            "frozen": baseline_score,
            "federated": adapted_score,
            "mean_delta": adapter,
            "max_probability_change": max(
                abs(a - b) for x in vocab for a, b in zip(frozen[x], adapted[x], strict=True)
            ),
        },
        "retrieval": {
            "allowed": allowed,
            "cross_owner_match": forbidden,
            "same_owner_match": beta,
            "unauthorized_denied": unauthorized,
            "unrecognized_token_rejected": unrecognized_token_rejected,
            "release": "one authorized synthetic ID; document text stays local",
        },
        "transfer": {
            "uniform": score({x: uniform for x in vocab}, transfer_pairs, vocab),
            "student": score(student, transfer_pairs, vocab),
            "released_teacher_targets": release,
            "target_release": "two synthetic distributions",
            "preference_correct": sum(
                student[x][vocab.index(a)] > student[x][vocab.index(b)] for x, a, b in preferences
            ),
            "preference_pairs": len(preferences),
        },
        "memorization": {
            "probe_context": "hold",
            "synthetic_member_frequency": counts["hold", "rosebud"]
            + sum(y == "rosebud" for i in eligible for x, y in locals_[i] if x == "hold"),
            "frozen_member_minus_control": frozen["hold"][member] - frozen["hold"][control],
            "adapted_member_minus_control": adapted["hold"][member] - adapted["hold"][control],
        },
        "proof_status": "unproved",
        "native_zk_integration": "unsupported",
        "privacy_mode": "plaintext-synthetic-reference",
        "observers": {
            "raw_sequences_and_documents": "synthetic local worker",
            "eligible_adapter_updates": "plaintext reference coordinator",
            "retrieval_requests_and_result_ids": "local service and authorized requester",
            "teacher_targets": "synthetic student; reported in this public evidence",
            "generated_text": "unsupported; only next-token scoring executed",
        },
        "privacy_unit": "one synthetic client for the FL analysis; one synthetic document for ACL",
    }


def main() -> None:
    start = time.process_time_ns()
    tracemalloc.start()
    report = run()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    report.update(
        schema_version="s03-language-experiment-1",
        runner_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        process_cpu_ns=time.process_time_ns() - start,
        peak_traced_python_bytes=peak,
        python=platform.python_version(),
        platform=platform.platform(),
        source_commit=subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        source_dirty=bool(subprocess.check_output(["git", "status", "--porcelain", "-uno"])),
    )
    print(json.dumps(report, default=str, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
