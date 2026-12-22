"""CI-19 (#114), S02-E2: four-way parameter gate before any DP mode on the pilot profile.

The gate reads a declared configuration for the pilot-a1 profile. Any privacy mode other
than ``exact-aggregate-unprotected`` is refused unless four digests are present and agree
with the references on main and with each other:

1. the released-function digest of the #54 sensitivity record;
2. the mechanism and theorem digest of the #55 mechanism record;
3. the accountant policy digest of the #57 fixed-cohort ledger policy;
4. a reviewer attestation digest (#107) over the first three.

Beyond the digests, the gate re-derives every declared parameter from the references:
adjacency, clipping, sensitivity, the noise family and its sampler, the finite ring
(odd modulus, wrap bound), the per-release epsilon, the cohort, amplification and
repeated-release accounting. The declared parameter set is closed: a field the gate does not
know is refused, because an ignored field could change the mechanism the theorem covers.
Every rejection code names the theorem condition or record it protects (`conditions` in the
verdict, `theorem_conditions` in the contract). It recomputes the local-update table from the
declared rounding rule and denominators, so a half-up or denominator change is caught
semantically and not only by a digest.

The gate stays disabled for the pilot. The profile says DP is unsupported, the runtime
adds no noise (#55 not integrated) and no reviewer is named (DEC-10). A complete
configuration can only reach ``accepted-synthetic``, and only on a synthetic profile with
synthetic stand-ins explicitly allowed. A real ``accepted`` DP outcome is unreachable in
this version by construction. This is a reference checker; it proves no privacy.
"""

from __future__ import annotations

import argparse
import copy
import dataclasses
import hashlib
import json
import subprocess
import sys
from collections.abc import Callable
from fractions import Fraction
from functools import cache
from itertools import product
from pathlib import Path
from typing import Any

from fzkml_transcript.ledger import digest
from python.fzkml_math import pilot_accounting as pa
from python.fzkml_math import pilot_mechanism as pm
from python.fzkml_math import pilot_sensitivity as ps

ROOT = Path(__file__).resolve().parents[2]
VERSION = "dp-gate-pilot-a1-v2"
CONTRACT_PATH = ROOT / "specs/privacy/dp-gate-pilot-a1-v2.json"
FIXTURES_PATH = ROOT / "specs/privacy/dp-gate-fixtures-pilot-a1-v2.json"
PROFILE_PATH = ROOT / "specs/profiles/pilot-a1.json"
ATTESTATION_TEMPLATE = ROOT / "reviews/fzk-r069-v2/disposition.template.json"
SCHEMA_PATH = ROOT / "schemas/dp-gate-result-2.0.0.json"
CONFIG_VERSION = "dp-gate-config-2.0.0"
RESULT_VERSION = "dp-gate-result-2.0.0"

UNPROTECTED = "exact-aggregate-unprotected"
DP_MODE = "dp-discrete-laplace-v1"
FAMILY = "discrete-laplace"
SAMPLER = "geometric-difference-v1"
PLACEMENT = "reconstructing-party-before-any-derived-output"
CLIPPING = "none-beyond-proved-ranges"
MODEL_RULE = "clamp-rne-of-noisy-sum"
SUPPORT = "all-integers-untruncated"
ARITHMETIC = "exact-or-overflow-checked"
SEMANTICS = {
    "rounding": "nearest-ties-to-even",
    "prediction_denominator": 16,
    "step_denominator": 4,
}
DIGESTS = (
    "released_function_sha256",
    "mechanism_theorem_sha256",
    "accountant_policy_sha256",
    "attestation_sha256",
)
CHECKS = (
    "profile",
    "privacy-mode",
    "digests-present",
    "released-function",
    "mechanism",
    "accountant",
    "attestation",
    "profile-admits-dp",
)
SYNTHETIC_DP = "synthetic-test-only"
UNPROTECTED_KEYS = frozenset({"schema_version", "profile_sha256", "privacy_mode"})
# The closed parameter set of a DP configuration. `released_function` is compared whole with
# the #54 record, and `attestation` is bound by its digest and reviewed digests.
DP_KEYS = UNPROTECTED_KEYS | {
    "released_function",
    "semantics",
    "mechanism",
    "accountant",
    "attestation",
    *DIGESTS,
}
SECTION_KEYS = {
    "semantics": frozenset(SEMANTICS),
    "mechanism": frozenset(
        "family sampler support arithmetic a b modulus sensitivity adjacency clipping placement "
        "model_rule epsilon_per_release delta".split()
    ),
    "accountant": frozenset(
        "observer epsilon_cap rounds cohort amplification composition retry_charge "
        "releases_per_parent epsilon_limit delta_limit".split()
    ),
}
WRAP_LIMIT = Fraction(1, 2**64)


# References on main.


def profile_record(path: Path = PROFILE_PATH) -> dict[str, Any]:
    value: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return value


def mechanism_theorem_digest(record: dict[str, Any] | None = None) -> str:
    """Digest of the #55 record's mechanism, theorem, conditions and released-function pin."""
    rec = pm.load_record() if record is None else record
    keys = ("version", "released_function_sha256", "mechanism", "theorem", "conditions")
    return digest({k: rec[k] for k in keys})


def sensitivity() -> int:
    return pa.sensitivity()


def _divide(n: int, d: int, rounding: str) -> int:
    if rounding == "nearest-ties-to-even":
        return ps.rne(n, d)
    if rounding == "nearest-ties-up":
        return (2 * n + d) // (2 * d)
    if rounding == "floor":
        return n // d
    raise ValueError("unknown-rounding")


@cache
def update_table_digest(rounding: str, prediction_denominator: int, step_denominator: int) -> str:
    """The #54 local-update table digest, recomputed from a declared rounding and denominators.

    Same encoding as `pilot_sensitivity.table_digest`. An update outside the proved output
    range makes the declared function a different relation: reported as out-of-range.
    """
    h = hashlib.sha256()
    low, high = ps.INPUT_RANGE
    span = range(low, high + 1)
    for w, x, y in product(span, span, span):
        prediction = _divide(w * x, prediction_denominator, rounding)
        gradient = _divide((prediction - y) * x, prediction_denominator, rounding)
        value = w - _divide(gradient, step_denominator, rounding)
        if not ps.OUTPUT_RANGE[0] <= value <= ps.OUTPUT_RANGE[1]:
            return "out-of-range"
        h.update(f"{w},{x},{y},{value}\n".encode())
    return h.hexdigest()


# Configurations.


def accountant_policy(accountant: dict[str, Any]) -> dict[str, Any]:
    """The #57 ledger policy record for the declared observer, cap and round count."""
    return pa.policy(
        accountant["observer"], Fraction(accountant["epsilon_cap"]), accountant["rounds"]
    ).record()


def unprotected_config(profile: dict[str, Any] | None = None) -> dict[str, Any]:
    """The pilot as it runs: exact clean aggregate, no DP claim, no DP parameters."""
    return {
        "schema_version": CONFIG_VERSION,
        "profile_sha256": digest(profile_record() if profile is None else profile),
        "privacy_mode": UNPROTECTED,
    }


def dp_config(
    epsilon_cap: Fraction = Fraction(1),
    rounds: int = 2,
    profile: dict[str, Any] | None = None,
    attestation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """A DP configuration consistent with the #54/#55/#57 references.

    Without an attestation the fourth digest is null; `synthetic_attestation` supplies a
    clearly synthetic stand-in for tests only.
    """
    delta = sensitivity()
    a = pm.calibrate(delta, epsilon_cap)
    mech = pm.Mechanism(a, 2**16, pm.DEMO_MODULUS)
    per_release = mech.epsilon_upper(delta)
    accountant = {
        "observer": "public",
        "epsilon_cap": str(epsilon_cap),
        "rounds": rounds,
        "cohort": list(pa.COHORT),
        "amplification": "none",
        "composition": "basic-sequential",
        "retry_charge": "charged-at-reservation",
        "releases_per_parent": 1,
        "epsilon_limit": str(rounds * per_release),
        "delta_limit": "0",
    }
    config = {
        "schema_version": CONFIG_VERSION,
        "profile_sha256": digest(profile_record() if profile is None else profile),
        "privacy_mode": DP_MODE,
        "released_function": ps.load_record()["released_function"],
        "semantics": dict(SEMANTICS),
        "released_function_sha256": pm.released_function_digest(),
        "mechanism": {
            "family": FAMILY,
            "sampler": SAMPLER,
            "support": SUPPORT,
            "arithmetic": ARITHMETIC,
            "a": a,
            "b": mech.b,
            "modulus": mech.modulus,
            "sensitivity": delta,
            "adjacency": ps.ADJACENCY,
            "clipping": CLIPPING,
            "placement": PLACEMENT,
            "model_rule": MODEL_RULE,
            "epsilon_per_release": str(per_release),
            "delta": "0",
        },
        "mechanism_theorem_sha256": mechanism_theorem_digest(),
        "accountant": accountant,
        "accountant_policy_sha256": digest(accountant_policy(accountant)),
        "attestation": attestation,
        "attestation_sha256": None if attestation is None else digest(attestation),
    }
    return config


def reviewed_digests(config: dict[str, Any]) -> dict[str, Any]:
    return {k: config.get(k) for k in DIGESTS[:3]}


def synthetic_attestation(config: dict[str, Any]) -> dict[str, Any]:
    """A synthetic stand-in in the #107 disposition shape. Never a review."""
    return {
        "template_only": False,
        "synthetic": True,
        "candidate_sha": "0" * 40,
        "reviewer": "synthetic:reviewer",
        "independence_and_conflicts": "synthetic:none",
        "maintainer_appointment_reference": "synthetic:appointment",
        "reviewed_scope_ids": ["synthetic:dp-pilot-a1"],
        "reviewed_digests": reviewed_digests(config),
        "written_report_reference": "synthetic:report",
        "disposition": "synthetic:accepted-for-test",
        "findings": [],
        "unresolved_obligations": [],
        "release_scope_and_limitations": "synthetic test fixture; reviews nothing",
        "date": "1970-01-01",
    }


def attach(config: dict[str, Any], attestation: dict[str, Any] | None) -> dict[str, Any]:
    out = copy.deepcopy(config)
    out["attestation"] = attestation
    out["attestation_sha256"] = None if attestation is None else digest(attestation)
    return out


# The gate.

Codes = list[str]


@cache
def theorem_conditions() -> dict[str, dict[str, str]]:
    """Code -> the theorem condition or record it protects, from the versioned contract."""
    value: dict[str, dict[str, str]] = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))[
        "theorem_conditions"
    ]
    return value


def condition(code: str) -> str:
    """The record and JSON pointer a code refers to; the part after ':' is only detail."""
    entry = theorem_conditions().get(code.split(":")[0])
    if entry is None:
        raise ValueError(f"code-without-theorem-condition: {code}")
    return f"{entry['record']}#{entry['pointer']}"


def _undeclared(config: dict[str, Any], dp: bool) -> Codes:
    unknown = sorted(set(config) - (DP_KEYS if dp else UNPROTECTED_KEYS))
    if dp:
        for name, known in SECTION_KEYS.items():
            section = config.get(name)
            if isinstance(section, dict):
                unknown += [f"{name}.{key}" for key in sorted(set(section) - known)]
    return [f"undeclared-parameter: {key}" for key in unknown]


def _check_profile(config: dict[str, Any], profile: dict[str, Any]) -> Codes:
    codes = []
    if config.get("profile_sha256") != digest(profile):
        codes.append("profile-digest-mismatch")
    if profile.get("profile_label") != "pilot-a1":
        codes.append("profile-not-pilot-a1")
    return codes


def _check_released_function(config: dict[str, Any]) -> Codes:
    codes: Codes = []
    function = config.get("released_function")
    if not isinstance(function, dict):
        return ["released-function-missing"]
    try:
        ps.require_compatible(ps.load_record(), function)
    except ValueError as error:
        codes.append(str(error))
    encoded = json.dumps(function, sort_keys=True, separators=(",", ":")).encode()
    if config.get("released_function_sha256") != hashlib.sha256(encoded).hexdigest():
        codes.append("released-function-digest-mismatch")
    if config.get("released_function_sha256") != pm.load_record()["released_function_sha256"]:
        codes.append("released-function-not-the-55-function")
    semantics = config.get("semantics") or {}
    try:
        table = update_table_digest(
            semantics["rounding"],
            semantics["prediction_denominator"],
            semantics["step_denominator"],
        )
    except (KeyError, TypeError, ValueError):
        table = "unevaluable"
    if table != ps.load_record()["released_function"]["local_update_table_sha256"]:
        codes.append("released-function-table-mismatch")
    return codes


def _check_mechanism(config: dict[str, Any]) -> Codes:
    codes: Codes = []
    m = config.get("mechanism")
    if not isinstance(m, dict):
        return ["mechanism-missing"]
    record = pm.load_record()
    if config.get("mechanism_theorem_sha256") != mechanism_theorem_digest(record):
        codes.append("mechanism-theorem-digest-mismatch")
    if m.get("family") != FAMILY:
        codes.append("mismatched-integer-noise-mechanism")
    if m.get("sampler") != SAMPLER:
        codes.append("unsupported-sampler")
    if m.get("support") != SUPPORT:
        codes.append("noise-support-not-full")
    if m.get("arithmetic") != ARITHMETIC:
        codes.append("arithmetic-may-overflow")
    if m.get("adjacency") != ps.ADJACENCY:
        codes.append("unsupported-adjacency")
    if m.get("clipping") != CLIPPING:
        codes.append("clipping-not-covered-by-sensitivity")
    if m.get("placement") != PLACEMENT:
        codes.append("noise-placement-not-covered")
    if m.get("model_rule") != MODEL_RULE:
        codes.append("release-rule-not-post-processing")
    delta = sensitivity()
    if m.get("sensitivity") != delta:
        codes.append("sensitivity-mismatch")
    try:
        mech = pm.Mechanism(m.get("a"), m.get("b"), m.get("modulus"))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return [*codes, "unsupported-finite-mechanism"]
    if mech.modulus // 2 < pm.MAX_WEIGHTED_SUM or mech.wrap_bound() >= WRAP_LIMIT:
        codes.append("modulus-wrap-bound")
    try:
        declared = Fraction(m.get("epsilon_per_release"))  # type: ignore[arg-type]
        declared_delta = Fraction(m.get("delta"))  # type: ignore[arg-type]
    except (TypeError, ValueError, ZeroDivisionError):
        return [*codes, "epsilon-unparseable"]
    needed = mech.epsilon_upper(delta)
    if declared < needed:
        codes.append("epsilon-understated")
    elif declared != needed:
        codes.append("epsilon-not-the-theorem-bound")
    if declared_delta != 0:
        codes.append("delta-not-pure")
    return codes


def _check_accountant(config: dict[str, Any], profile: dict[str, Any]) -> Codes:
    codes: Codes = []
    acc = config.get("accountant")
    m = config.get("mechanism") or {}
    if not isinstance(acc, dict):
        return ["accountant-missing"]
    if acc.get("amplification") != "none":
        codes.append("amplification-claim-not-supported")
    if acc.get("composition") != "basic-sequential":
        codes.append("unsupported-composition")
    if sorted(acc.get("cohort") or []) != sorted(pa.COHORT) or len(pa.COHORT) != (
        profile.get("roles", {}).get("training_clients")
    ):
        codes.append("cohort-mismatch")
    try:
        cap = Fraction(acc["epsilon_cap"])
        rounds = acc["rounds"]
        limit = Fraction(acc["epsilon_limit"])
        delta_limit = Fraction(acc["delta_limit"])
        if type(rounds) is not int or rounds < 1 or cap <= 0:
            raise ValueError
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return [*codes, "accountant-unparseable"]
    observer = acc.get("observer")
    if not isinstance(observer, str) or not pa.no_unprotected_view("target").get(observer):
        codes.append("observer-not-protected")
    if m.get("a") != pm.calibrate(sensitivity(), cap):
        codes.append("accountant-mechanism-mismatch")
    try:
        per_release = Fraction(m.get("epsilon_per_release"))  # type: ignore[arg-type]
    except (TypeError, ValueError, ZeroDivisionError):
        per_release = pa.contract(cap).epsilon
    try:
        pa.require_unamplified(dataclasses.replace(pa.contract(cap), epsilon=per_release), cap)
    except ValueError:
        codes.append("amplification-claim-not-supported")
    unaccounted = (
        acc.get("retry_charge") != "charged-at-reservation"
        or acc.get("releases_per_parent") != 1
        or limit < rounds * pa.contract(cap).epsilon
    )
    if unaccounted:
        codes.append("unaccounted-repeated-release")
    if delta_limit != 0:
        codes.append("delta-not-pure")
    try:
        policy = accountant_policy(acc)
    except (KeyError, TypeError, ValueError):
        return [*codes, "accountant-policy-invalid"]
    if config.get("accountant_policy_sha256") != digest(policy):
        codes.append("accountant-policy-digest-mismatch")
    return sorted(set(codes), key=codes.index)


def _check_attestation(config: dict[str, Any], allow_synthetic: bool) -> Codes:
    codes: Codes = []
    att = config.get("attestation")
    if not isinstance(att, dict):
        return ["attestation-missing"]
    if config.get("attestation_sha256") != digest(att):
        codes.append("attestation-digest-mismatch")
    if att.get("template_only", True):
        codes.append("attestation-template-only")
    for field in ("reviewer", "maintainer_appointment_reference", "disposition"):
        if not att.get(field):
            codes.append(f"attestation-{field.replace('_', '-')}-missing")
    if att.get("unresolved_obligations"):
        codes.append("attestation-unresolved-obligations")
    if att.get("reviewed_digests") != reviewed_digests(config):
        codes.append("attestation-reviewed-digest-mismatch")
    synthetic = att.get("synthetic") is True or str(att.get("reviewer", "")).startswith(
        "synthetic:"
    )
    if synthetic and not allow_synthetic:
        codes.append("synthetic-attestation")
    return codes


def _check_profile_admits_dp(profile: dict[str, Any], allow_synthetic: bool) -> Codes:
    mode = profile.get("privacy", {}).get("DP")
    if mode == "unsupported":
        return ["profile-dp-unsupported"]
    if mode == SYNTHETIC_DP:
        return [] if allow_synthetic else ["synthetic-profile"]
    return ["profile-dp-mode-unknown"]


def evaluate(
    config: dict[str, Any], profile: dict[str, Any] | None = None, allow_synthetic: bool = False
) -> dict[str, Any]:
    """Every check with its raw status and codes, and the outcome they give."""
    prof = profile_record() if profile is None else profile
    checks: dict[str, dict[str, Any]] = {}

    def put(name: str, codes: Codes | None) -> None:
        if codes is None:
            checks[name] = {"status": "not-applicable", "codes": []}
        else:
            checks[name] = {"status": "failed" if codes else "passed", "codes": codes}

    put("profile", _check_profile(config, prof))
    mode = config.get("privacy_mode")
    dp = mode != UNPROTECTED
    known = config.get("schema_version") == CONFIG_VERSION and mode in (UNPROTECTED, DP_MODE)
    put("privacy-mode", ([] if known else ["unknown-privacy-mode"]) + _undeclared(config, dp))
    steps: list[tuple[str, Callable[[], Codes]]] = [
        ("digests-present", lambda: [f"missing-digest:{k}" for k in DIGESTS if not config.get(k)]),
        ("released-function", lambda: _check_released_function(config)),
        ("mechanism", lambda: _check_mechanism(config)),
        ("accountant", lambda: _check_accountant(config, prof)),
        ("attestation", lambda: _check_attestation(config, allow_synthetic)),
        ("profile-admits-dp", lambda: _check_profile_admits_dp(prof, allow_synthetic)),
    ]
    for name, run in steps:
        put(name, run() if dp else None)
    failed = any(c["status"] == "failed" for c in checks.values())
    if failed:
        outcome = "rejected"
    elif not dp:
        outcome = "accepted-unprotected"
    else:
        # Reachable only with allow_synthetic: the profile check refuses every real profile.
        outcome = "accepted-synthetic"
    codes = [code for c in checks.values() for code in c["codes"]]
    return {
        "outcome": outcome,
        "dp_claim": False,
        "checks": checks,
        "codes": codes,
        "conditions": {code: condition(code) for code in codes},
    }


# Fixtures.


def _apply(value: dict[str, Any], patch: list[dict[str, Any]]) -> dict[str, Any]:
    out = copy.deepcopy(value)
    for op in patch:
        if "rehash" in op:
            target = op["rehash"]
            if target == "attestation":
                out = attach(out, out.get("attestation"))
            elif target == "accountant_policy_sha256":
                out[target] = digest(accountant_policy(out["accountant"]))
            elif target == "released_function_sha256":
                encoded = json.dumps(
                    out["released_function"], sort_keys=True, separators=(",", ":")
                ).encode()
                out[target] = hashlib.sha256(encoded).hexdigest()
            else:
                raise ValueError("unknown-rehash")
            continue
        *parents, last = op["path"]
        node: Any = out
        for key in parents:
            node = node[key]
        if op.get("delete"):
            del node[last]
        else:
            node[last] = op["value"]
    return out


def load_fixtures(path: Path = FIXTURES_PATH) -> dict[str, Any]:
    value: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return value


def synthetic_profile() -> dict[str, Any]:
    profile = profile_record()
    profile["privacy"]["DP"] = SYNTHETIC_DP
    return profile


def bases() -> dict[str, tuple[dict[str, Any], dict[str, Any]]]:
    """Named (config, profile) pairs every fixture starts from, rebuilt from the references."""
    real = profile_record()
    synth = synthetic_profile()
    dp_real = dp_config(profile=real)
    dp_synth = dp_config(profile=synth)
    cap4 = dp_config(Fraction(4), 3, profile=synth)
    other = dict(real, profile_label="synthetic:other-profile")
    unknown = synthetic_profile()
    unknown["privacy"]["DP"] = "synthetic:unknown-mode"
    dp_unknown = dp_config(profile=unknown)
    return {
        "unprotected": (unprotected_config(real), real),
        "unprotected-other-profile": (unprotected_config(other), other),
        "dp-no-attestation": (dp_real, real),
        "dp-profile-mode-unknown": (
            attach(dp_unknown, synthetic_attestation(dp_unknown)),
            unknown,
        ),
        "dp-synthetic-complete": (attach(dp_synth, synthetic_attestation(dp_synth)), synth),
        "dp-synthetic-complete-cap4": (attach(cap4, synthetic_attestation(cap4)), synth),
        "dp-real-profile-synthetic-attestation": (
            attach(dp_real, synthetic_attestation(dp_real)),
            real,
        ),
        "dp-template-attestation": (
            attach(dp_synth, json.loads(ATTESTATION_TEMPLATE.read_text(encoding="utf-8"))),
            synth,
        ),
    }


def run_fixture(fixture: dict[str, Any], base: dict[str, Any] | None = None) -> dict[str, Any]:
    config, profile = (base or bases())[fixture["base"]]
    patched = _apply(config, fixture.get("patch", []))
    got = evaluate(patched, profile, allow_synthetic=fixture.get("allow_synthetic", False))
    matched = (
        got["outcome"] == fixture["expected_outcome"] and got["codes"] == fixture["expected_codes"]
    )
    return {
        "id": fixture["id"],
        "kind": fixture["kind"],
        "expected_outcome": fixture["expected_outcome"],
        "outcome": got["outcome"],
        "expected_codes": fixture["expected_codes"],
        "codes": got["codes"],
        "conditions": got["conditions"],
        "checks": got["checks"],
        "matched": matched,
    }


def source() -> dict[str, Any]:
    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()

    return {"commit": git("rev-parse", "HEAD"), "dirty": bool(git("status", "--porcelain"))}


def references() -> dict[str, str]:
    return {
        "profile_sha256": digest(profile_record()),
        "released_function_sha256": pm.released_function_digest(),
        "mechanism_theorem_sha256": mechanism_theorem_digest(),
        "accounting_record_sha256": hashlib.sha256(pa.RECORD_PATH.read_bytes()).hexdigest(),
        "local_update_table_sha256": ps.load_record()["released_function"][
            "local_update_table_sha256"
        ],
    }


def run_all(fixtures_path: Path = FIXTURES_PATH) -> dict[str, Any]:
    contract = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
    fixtures = load_fixtures(fixtures_path)
    built = bases()
    rows = [run_fixture(f, built) for f in fixtures["fixtures"]]
    failures = [r["id"] for r in rows if not r["matched"]]
    return {
        "schema_version": RESULT_VERSION,
        "contract": {
            "version": contract["version"],
            "sha256": hashlib.sha256(CONTRACT_PATH.read_bytes()).hexdigest(),
        },
        "fixtures_sha256": hashlib.sha256(fixtures_path.read_bytes()).hexdigest(),
        "source": source(),
        "references": references(),
        "fixtures": rows,
        "failures": failures,
        "outcome": "failed" if failures or not rows else "passed",
        "pilot_gate": evaluate(unprotected_config())["outcome"],
        "limitations": contract["limitations"],
    }


def validate(result: dict[str, Any]) -> None:
    import jsonschema

    jsonschema.validate(result, json.loads(SCHEMA_PATH.read_text(encoding="utf-8")))
    expected = "failed" if result["failures"] or not result["fixtures"] else "passed"
    if result["outcome"] != expected:
        raise ValueError("outcome-inconsistent-with-fixtures")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fixtures", action="store_true", help="run every checked-in fixture")
    mode.add_argument("--config", type=Path, help="evaluate one configuration on pilot-a1")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.fixtures:
        result = run_all()
        validate(result)
        args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", "utf-8")
        sys.stdout.write(
            json.dumps({"outcome": result["outcome"], "failures": result["failures"]}) + "\n"
        )
        return 0 if result["outcome"] == "passed" else 1
    config = json.loads(args.config.read_text(encoding="utf-8"))
    verdict = evaluate(config)  # the real profile, synthetic stand-ins refused
    args.output.write_text(json.dumps(verdict, indent=2, sort_keys=True) + "\n", "utf-8")
    sys.stdout.write(json.dumps({"outcome": verdict["outcome"], "codes": verdict["codes"]}) + "\n")
    return 0 if verdict["outcome"] == "accepted-unprotected" else 3


if __name__ == "__main__":
    raise SystemExit(main())
