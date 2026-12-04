"""Fixed-slot folded geometric output and its synthetic observer inventory."""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from threading import Lock

from fzkml_protocol.geometric import Geometric, tuple_centered
from fzkml_protocol.integer import FixedSlotQuery, Vector
from fzkml_transcript.entropy import EntropyPolicy, EntropyUseRegistry
from fzkml_transcript.ledger import (
    LedgerPolicy,
    MechanismContract,
    Observation,
    ReferenceAccountant,
    digest,
    identifier,
)

VERSION = "s02-folded-observer-1.0.0"
THEOREM = "CKS 2020 Definition 28 and Lemma 29; coordinate product and fixed modulo"
QUERY = FixedSlotQuery()


@dataclass(frozen=True)
class ReleaseProfile:
    """One synthetic record per fixed slot, with a public roster and denominator."""

    cohort: tuple[str, str, str, str]
    adjacency: str
    noise: Geometric

    def __post_init__(self) -> None:
        if type(self.cohort) is not tuple or len(self.cohort) != 4 or len(set(self.cohort)) != 4:
            raise ValueError("four distinct public slots required")
        for slot in self.cohort:
            identifier(slot)
        if type(self.noise) is not Geometric:
            raise ValueError("folded-geometric profile required")
        QUERY.sensitivity(self.adjacency)

    @property
    def sensitivity(self) -> int:
        return QUERY.sensitivity(self.adjacency)

    def describe(self) -> dict[str, object]:
        return {
            "version": VERSION,
            "ordered_public_cohort": self.cohort,
            "adjacency": self.adjacency,
            "unit": "one synthetic record per fixed slot",
            "multiplicity": 1,
            "raw_abs_max": 2**31 - 1,
            "clipping": "coordinatewise before sum",
            "cap": QUERY.cap,
            "weights": (1, 1, 1, 1),
            "denominator": QUERY.slots,
            "rounding": "nearest with ties toward positive infinity",
            "sensitivity_l1": self.sensitivity,
            "a": self.noise.numerator,
            "b": self.noise.denominator,
            "modulus": self.noise.modulus,
        }

    def exact_output_law(self, records: tuple[Vector, ...]) -> dict[Vector, Fraction]:
        """Analytic law conditional on fresh ideal ranks at every coordinate."""
        result = QUERY.evaluate(records)
        mass = self.noise.pmf()
        return {
            tuple_centered((result[0] + i, result[1] + j), self.noise.modulus): pi * pj
            for i, pi in enumerate(mass)
            for j, pj in enumerate(mass)
        }


class ObserverReference:
    """Single-process synthetic observer, using an exclusive new journal.

    Only the modeled public output is protected by the conditional law. Calls
    serialize budget checks and sampling. Recovery may inspect the journal,
    but cannot reopen this executor or regenerate a value after process loss.
    """

    def __init__(
        self,
        path: Path,
        profile: ReleaseProfile,
        observer: str,
        entropy: EntropyPolicy,
        release_limit: int,
    ) -> None:
        epsilon, delta = profile.noise.account(QUERY, profile.adjacency)
        limit, _ = profile.noise.account(QUERY, profile.adjacency, releases=release_limit)
        self._profile = profile
        self._policy_digest = digest(profile.describe())
        self._mechanism_id = "synthetic:" + VERSION
        self._entropy = EntropyUseRegistry(entropy)
        self._accountant = ReferenceAccountant(
            path,
            LedgerPolicy(
                observer,
                "synthetic-record",
                self._policy_digest,
                profile.cohort,
                limit,
                delta,
                (
                    MechanismContract(
                        self._mechanism_id,
                        epsilon,
                        delta,
                        THEOREM,
                        entropy.source_reference,
                        "synthetic-conformance-only",
                        entropy,
                    ),
                ),
            ),
            create=True,
        )
        self._lock = Lock()
        self._applied: set[str] = set()
        self._results: dict[str, Vector] = {}
        self._release_limit = release_limit
        self._halted = False

    def release(
        self,
        application: str,
        records: tuple[Vector, ...],
        *,
        cohort: tuple[str, ...],
        entropy_instance: str,
    ) -> Vector:
        identifier(application)
        identifier(entropy_instance)
        with self._lock:
            if self._halted or len(self._applied) >= self._release_limit:
                raise ValueError("observer stopped or composition budget exhausted")
            if digest(self._profile.describe()) != self._policy_digest:
                raise ValueError("locked mechanism profile changed")
            if cohort != self._profile.cohort:
                raise ValueError("ordered fixed cohort required")
            if application in self._applied:
                raise ValueError("new attempt cannot reuse an application")
            self._entropy.bind(application, self._policy_digest, entropy_instance)
            self._applied.add(application)
            self._halted = True
            payload: Vector | None = None
            try:
                result = QUERY.evaluate(records)
                noise = self._profile.noise
                payload = tuple_centered(
                    (result[0] + noise.sample(), result[1] + noise.sample()), noise.modulus
                )
            finally:
                self._accountant.authorize(
                    Observation(
                        application,
                        application,
                        "aggregate" if payload is not None else "failure",
                        "accounted-release",
                        digest(payload),
                        THEOREM,
                        self._mechanism_id,
                        application,
                    )
                )
                if payload is None:
                    # Preserve the charge and disable further release. The failure bit
                    # can depend on protected validation or an external entropy source.
                    failure = "synthetic:failure-" + digest(application)
                    self._accountant.authorize(
                        Observation(
                            failure,
                            failure,
                            "failure",
                            "explicitly-unprotected",
                            digest("failed"),
                            "validation or sampling failure",
                        )
                    )
            self._halted = False
            self._results[application] = payload
            return payload

    def redeliver(self, application: str, event: str) -> Vector:
        with self._lock:
            if self._halted or application not in self._results:
                raise ValueError("cached value unavailable")
            payload = self._results[application]
            self._accountant.authorize(
                Observation(
                    event,
                    application,
                    "recovery",
                    "post-processing",
                    digest(payload),
                    "identical-redelivery",
                    parents=(application,),
                    no_new_protected_access=True,
                )
            )
            return payload

    def summary(self) -> dict[str, object]:
        with self._lock:
            return self._accountant.summary()
