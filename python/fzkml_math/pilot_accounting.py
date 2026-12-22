"""FZK-R029 (#57): complete observer-transcript accounting for pilot-a1.

Two parts, both reference calculations:

1. Every declared observer view of a pilot-a1 round (#194 table,
   `specs/privacy/observer-views-pilot-a1-v1.json`) is given one of the four #57 classes,
   once for the runtime today and once for the target design in which the #55 mechanism is
   integrated as requested (noise where S is reconstructed, the clean S removed from the
   coordinator result, the status block and the receipt). The target column shows which
   observers that design would actually protect, and why the rest stay unprotected.
2. A charged, fixed-cohort ledger scenario for one observer under the target design, using
   the existing durable `ReferenceAccountant`: every reservation is one #55 application,
   aborted and retried reservations keep their charge, identical redelivery is free, and
   budget exhaustion or an unprotected observation blocks further protected release.

Nothing here is integrated: the runtime adds no noise and keeps no accountant (#55, #56).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from fractions import Fraction
from functools import cache
from pathlib import Path
from typing import Any

from fzkml_transcript.entropy import EntropyPolicy
from fzkml_transcript.ledger import (
    LedgerPolicy,
    MechanismContract,
    Observation,
    ReferenceAccountant,
    digest,
)
from python.fzkml_math import pilot_mechanism as pm
from python.fzkml_math import pilot_sensitivity as ps

VERSION = "accounting-pilot-a1-v1"
RECORD_PATH = Path(__file__).resolve().parents[2] / "specs/privacy/accounting-pilot-a1-v1.json"
CLASSES = (
    "accounted-release",
    "post-processing",
    "computationally-hidden",
    "explicitly-unprotected",
)


@dataclass(frozen=True)
class Entry:
    today: str
    target: str
    reason: str


U, P, H, A = CLASSES[3], CLASSES[1], CLASSES[2], CLASSES[0]

# (observer, item) -> classification. Observer "client-j" and "recipient-j" stand for each
# index. Items an observer cannot read ("none" access in the #194 table) are not listed.
TABLE: dict[tuple[str, str], Entry] = {
    ("client-j", "client-input"): Entry(P, P, "own input: fixed context of its own view"),
    ("client-j", "packet-share"): Entry(P, P, "own shares: a function of its own input"),
    ("client-j", "accepted-envelope"): Entry(P, P, "own envelope: a function of its own input"),
    ("client-j", "availability-ack"): Entry(
        P, P, "signed acknowledgement of its own contribution and public context"
    ),
    ("client-j", "weighted-sum"): Entry(
        U, P, "today the status release block carries S; target: noisy model only (#55 S03)"
    ),
    ("client-j", "submission-status"): Entry(P, P, "own serial only"),
    ("recipient-j", "packet-share"): Entry(
        H, H, "one Shamir share and Pedersen blind per client; trivial kappa = 1 until #107"
    ),
    ("recipient-j", "accepted-envelope"): Entry(
        H,
        H,
        "commitments and Groth16 proof (kappa = 1 until #107); roster and weights are public "
        "context of the fixed cohort",
    ),
    ("recipient-j", "aggregate-share"): Entry(
        H, H, "one share of S below threshold 2; trivial kappa = 1 until #107"
    ),
    ("coordinator", "accepted-envelope"): Entry(
        H, H, "commitments and proofs (kappa = 1 until #107); roster public"
    ),
    ("coordinator", "aggregate-share"): Entry(
        U,
        U,
        "holds at least two shares, which reconstruct the clean S; removing S from the "
        "result does not help unless the shares are sealed to the authority (finding A1)",
    ),
    ("coordinator", "weighted-sum"): Entry(
        U, U, "reconstructible from the shares it holds (finding A1)"
    ),
    ("authority", "accepted-envelope"): Entry(H, H, "commitments and proofs (kappa = 1)"),
    ("authority", "aggregate-share"): Entry(
        U, U, "reconstructs S; central noise is added after it sees S (#56)"
    ),
    ("authority", "weighted-sum"): Entry(
        U, U, "central placement: the noise-adding party sees the clean S (#56)"
    ),
    ("operator", "weighted-sum"): Entry(
        U, P, "today the status release block carries S; target: noisy model only (#55 S03)"
    ),
    ("operator", "submission-status"): Entry(
        U,
        U,
        "rejection codes and pending states can depend on private inputs; no mechanism "
        "covers them (finding A2)",
    ),
    ("operator", "run-events"): Entry(
        U, U, "event kinds and order include data-dependent rejections (finding A2)"
    ),
    ("operator", "logs-and-metrics"): Entry(
        U,
        U,
        "phase seconds include proving and sampling times; the #55 sampler loop length "
        "reveals the noise (finding A3)",
    ),
    ("auditor", "accepted-envelope"): Entry(H, H, "commitments and proofs (kappa = 1)"),
    ("auditor", "aggregate-share"): Entry(
        U,
        U,
        "the receipt carries the shares used, which reconstruct S; removing weighted_sum "
        "from the receipt is not enough (finding A1)",
    ),
    ("auditor", "weighted-sum"): Entry(U, U, "reconstructible from the receipt shares (A1)"),
    ("public", "release-identity"): Entry(P, P, "release_id and roots: public context"),
    ("public", "released-model"): Entry(
        U, A, "today a deterministic function of S; target: one #55 application per reservation"
    ),
    ("public", "timing"): Entry(
        U,
        P,
        "today unaccounted; target: public context only if the schedule is data-independent "
        "and the sampler is fixed-time (finding A3)",
    ),
}


# Rows where this table differs from a class57 label in the #194 table, with the reason.
TABLE_CORRECTIONS = {
    ("recipient-j", "aggregate-share"): (
        "the #194 row labels the own aggregate share by its permit-and-context ledger row "
        "(post-processing); the share is held under held-shares-and-aggregate-share, which "
        "release_identity.ROW_CLASSES classes as computationally hidden (finding A4)"
    ),
}


def view_keys(path: Path = pm.VIEWS_PATH) -> set[tuple[str, str]]:
    """(observer, item) pairs of the #194 table that the observer can read."""
    views = json.loads(path.read_text(encoding="utf-8"))["views"]
    return {(v["observer"], v["item"]) for v in views if not v["access"].startswith("none")}


def require_complete(path: Path = pm.VIEWS_PATH) -> None:
    """Every readable view is classified, and no classification is for an unknown view."""
    views, table = view_keys(path), set(TABLE)
    if views - table:
        raise ValueError(f"unclassified-observation: {sorted(views - table)}")
    if table - views:
        raise ValueError(f"stale-classification: {sorted(table - views)}")
    for entry in TABLE.values():
        if entry.today not in CLASSES or entry.target not in CLASSES or not entry.reason:
            raise ValueError("classification-required")


def no_unprotected_view(design: str) -> dict[str, bool]:
    """Observer -> True when none of its declared views is explicitly unprotected.

    Necessary for a DP claim about that observer, not sufficient: computationally hidden
    views carry only the trivial kappa = 1 until #107, and the accounted release still
    needs the integration and entropy conditions of #55 and #56.
    """
    if design not in ("today", "target"):
        raise ValueError("design")
    observers = sorted({o for o, _ in TABLE})
    return {
        o: all(getattr(e, design) != U for (obs, _), e in TABLE.items() if obs == o)
        for o in observers
    }


# Part 2: the charged ledger under the target design.

POLICY = EntropyPolicy("synthetic:pilot-a1-entropy-reference-56", True, True, True, True, True)
COHORT = ("synthetic:client-1", "synthetic:client-2", "synthetic:client-3")


def sensitivity() -> int:
    value: int = ps.summary()["max_weighted_sum_sensitivity"]["weighted_sum"]
    return value


def contract(epsilon_cap: Fraction, b: int = 2**16) -> MechanismContract:
    """The #55 mechanism calibrated to `epsilon_cap`, charged at its unamplified bound."""
    delta = sensitivity()
    mech = pm.Mechanism(pm.calibrate(delta, epsilon_cap, b), b, pm.DEMO_MODULUS)
    return MechanismContract(
        "synthetic:pilot-a1-discrete-laplace-" + pm.VERSION,
        mech.epsilon_upper(delta),
        Fraction(0),
        pm.THEOREM,
        "specs/privacy/entropy-pilot-a1-v1.md",
        "synthetic-conformance-only",
        POLICY,
    )


def require_unamplified(declared: MechanismContract, epsilon_cap: Fraction) -> None:
    """Fixed-cohort accounting charges the full #55 bound; a lower figure is an unmade claim."""
    if declared.epsilon < contract(epsilon_cap).epsilon or declared.delta != 0:
        raise ValueError("amplification-claim-not-supported: fixed cohort, no subsampling")


def policy(observer: str, epsilon_cap: Fraction, rounds: int) -> LedgerPolicy:
    mech = contract(epsilon_cap)
    return LedgerPolicy(
        "synthetic:" + observer,
        "synthetic-record",
        digest({"profile": "pilot-a1", "observer": observer, "version": VERSION}),
        COHORT,
        rounds * mech.epsilon,
        Fraction(0),
        (mech,),
    )


def charge(round_id: str, epsilon_cap: Fraction) -> Observation:
    """A reservation applies the mechanism once: the noisy sum exists from here on."""
    return Observation(
        event_id=f"synthetic:{round_id}:noise-applied",
        output_id=f"synthetic:{round_id}:noisy-sum",
        kind="aggregate",
        classification="accounted-release",
        payload_digest=digest({"round": round_id, "noisy": "commitment"}),
        justification="one-application-per-reservation",
        mechanism_id=contract(epsilon_cap).mechanism_id,
        application_id=f"synthetic:{round_id}",
    )


def model(round_id: str) -> Observation:
    """The released model: RNE and clamp of the noisy sum (post-processing)."""
    return Observation(
        event_id=f"synthetic:{round_id}:model",
        output_id=f"synthetic:{round_id}:model",
        kind="aggregate",
        classification="post-processing",
        payload_digest=digest({"round": round_id, "model": "clamped-rne-of-noisy-sum"}),
        justification="rne-and-clamp-of-noisy-sum",
        parents=(f"synthetic:{round_id}:noisy-sum",),
        no_new_protected_access=True,
    )


def redelivery(round_id: str, attempt: int) -> Observation:
    """The same stored model delivered again: no new application, no new charge."""
    original = model(round_id)
    return Observation(
        event_id=f"synthetic:{round_id}:model-redelivery-{attempt}",
        output_id=original.output_id,
        kind="recovery",
        classification="post-processing",
        payload_digest=original.payload_digest,
        justification="identical-redelivery",
        parents=(original.output_id,),
        no_new_protected_access=True,
    )


def public_event(round_id: str, kind: str, name: str) -> Observation:
    return Observation(
        event_id=f"synthetic:{round_id}:{name}",
        output_id=f"synthetic:{round_id}:{name}",
        kind=kind,
        classification="post-processing",
        payload_digest=digest({"round": round_id, "event": name}),
        justification="public-context-only",
        no_new_protected_access=True,
    )


def private_abort(round_id: str) -> Observation:
    return Observation(
        event_id=f"synthetic:{round_id}:abort-private",
        output_id=f"synthetic:{round_id}:abort-private",
        kind="failure",
        classification="explicitly-unprotected",
        payload_digest=digest({"round": round_id, "event": "abort-private"}),
        justification="abort-reason-may-depend-on-clean-sum",
    )


def scenario(directory: Path, epsilon_cap: Fraction = Fraction(1)) -> dict[str, Any]:
    """Public observer, budget of two rounds: release, redelivery, abort, retry refused."""
    acct = ReferenceAccountant(
        directory / "public.jsonl", policy("public", epsilon_cap, 2), create=True
    )
    steps: list[tuple[str, str]] = []

    def run(name: str, item: Observation) -> None:
        try:
            acct.authorize(item)
            steps.append((name, "recorded"))
        except ValueError as error:
            steps.append((name, f"refused: {error}"))

    run("r1 reservation charged", charge("r1", epsilon_cap))
    run("r1 reservation metadata", public_event("r1", "diagnostic", "reservation-metadata"))
    run("r1 model released", model("r1"))
    run("r1 identical redelivery", redelivery("r1", 1))
    run("r2 reservation charged", charge("r2", epsilon_cap))
    run("r2 aborted (operator-cancel)", public_event("r2", "failure", "abort-public-reason"))
    run("r2 no-release successor", public_event("r2", "recovery", "no-release-successor"))
    run("r3 retry reservation", charge("r3", epsilon_cap))
    summary = ReferenceAccountant(directory / "public.jsonl", policy("public", epsilon_cap, 2))
    return {"steps": steps, "summary": summary.summary()}


@cache
def _summary() -> str:
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        result = scenario(Path(tmp))
    counts = {
        design: {c: sum(getattr(e, design) == c for e in TABLE.values()) for c in CLASSES}
        for design in ("today", "target")
    }
    per_round = contract(Fraction(1)).epsilon
    return json.dumps(
        {
            "sensitivity_used": sensitivity(),
            "classified_views": len(TABLE),
            "corrections_to_observer_table": sorted("/".join(k) for k in TABLE_CORRECTIONS),
            "counts": counts,
            "no_unprotected_view_today": no_unprotected_view("today"),
            "no_unprotected_view_target": no_unprotected_view("target"),
            "scenario": {
                "epsilon_cap_per_round": "1",
                "charged_epsilon_per_reservation": str(per_round),
                "budget": str(2 * per_round),
                "steps": [list(s) for s in result["steps"]],
                "epsilon_spent": result["summary"]["epsilon"],
                "events": result["summary"]["events"],
                "unprotected_transcript": result["summary"]["unprotected_transcript"],
            },
        }
    )


def summary() -> dict[str, Any]:
    value: dict[str, Any] = json.loads(_summary())
    return value


def table_record() -> list[dict[str, str]]:
    return [
        {"observer": o, "item": i, "today": e.today, "target": e.target, "reason": e.reason}
        for (o, i), e in sorted(TABLE.items())
    ]


def load_record(path: Path = RECORD_PATH) -> dict[str, Any]:
    value: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return value
