"""Model registry and promotion-record validator (OS-33, #220).

Usage: check_promotion.py SPECS_DIR PROMOTIONS_DIR
SPECS_DIR holds `model-registry-v1.json`, `promotion-v1.json`, the declared
initial states and, optionally, `evaluation-models-v1.json` (models evaluated
outside protocol rounds, not admitted by the run API); PROMOTIONS_DIR holds the
append-only promotion log, threshold declarations, utility results and a
release index (a synthetic stand-in for the OS-06/OS-12 release table until
that table is on main) and, optionally, `candidates/`: entries not yet appended,
each checked as the next log entry and reported `promotable` or `rejected`.
Exit codes: 0 valid, 1 rejected, 2 usage or input/output error.

A promotion records a decision. It does not show the model is good or safe.
Since Context/State v2 (OS-27 (#215), DEC-7) the pilot relation binds model ID,
model version, optimizer and initialization digest inside the proved context; the
signed run manifest repeats them. Before v2 they were bound by signature only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
HEX64 = re.compile(r"^[0-9a-f]{64}$")
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
ENTRY_FIELDS = {
    "sequence",
    "previous_entry_digest",
    "release_id",
    "model_id",
    "model_version",
    "utility_result",
    "utility_result_digest",
    "threshold",
    "threshold_digest",
    "approver",
    "supersedes",
    "recorded_at",
}


class PromotionError(ValueError):
    pass


BELOW_THRESHOLD = "utility-below-declared-threshold"


def require(ok: bool, message: str) -> None:
    if not ok:
        raise PromotionError(message)


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(value: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical(value)).hexdigest()


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def safe(base: Path, relative: str) -> Path:
    parts = Path(relative).parts
    require(
        bool(parts) and not Path(relative).is_absolute() and ".." not in parts,
        "unsafe-path: " + relative,
    )
    return base / relative


def check_registry(
    registry: dict[str, Any], specs: Path, registry_id: str = "model-registry-v1"
) -> dict[tuple[str, str], dict[str, Any]]:
    require(
        registry.get("version") == 1 and registry.get("id") == registry_id,
        "registry-version",
    )
    optimizers = {o["id"] for o in registry["optimizers"]}
    require(len(optimizers) == len(registry["optimizers"]), "registry-duplicate-optimizer")
    models: dict[tuple[str, str], dict[str, Any]] = {}
    for model in registry["models"]:
        key = (model["model_id"], model["version"])
        require(key not in models, "registry-duplicate-model-version")
        require(
            model["optimizer"] in optimizers,
            "registry-rejects-unregistered-optimizer-id: " + str(model["optimizer"]),
        )
        state = load(safe(specs, model["initial_state"]))
        require(state.get("optimizer") == model["optimizer"], "initial-state-optimizer-differs")
        require(
            DIGEST.match(model["initialization_digest"]) is not None
            and model["initialization_digest"] == digest(state),
            "initialization-digest-differs-from-declared-initial-state: " + model["model_id"],
        )
        models[key] = model
    return models


def admit_manifest(manifest_model: dict[str, Any], registry: dict[str, Any], specs: Path) -> None:
    """Start-time refusal for a run manifest's model identifiers (OS-10 wrapper)."""
    models = check_registry(registry, specs)
    key = (manifest_model.get("model_id"), manifest_model.get("model_version"))
    model = models.get(key)  # type: ignore[arg-type]
    require(model is not None, "manifest-unregistered-model-version")
    assert model is not None
    require(manifest_model.get("optimizer") == model["optimizer"], "manifest-optimizer-differs")
    require(
        manifest_model.get("initialization_digest") == model["initialization_digest"],
        "manifest-initialization-digest-differs",
    )


def passes(utility: dict[str, Any], threshold: dict[str, Any]) -> bool:
    value = Fraction(utility["value"])
    bound = Fraction(threshold["bound"])
    if threshold["direction"] == "lower-is-better":
        return value <= bound
    require(threshold["direction"] == "higher-is-better", "threshold-direction")
    return value >= bound


def check_entry(
    entry: dict[str, Any],
    previous: dict[str, Any] | None,
    promoted_before: set[str],
    models: dict[tuple[str, str], dict[str, Any]],
    releases: dict[str, dict[str, Any]],
    promotions: Path,
) -> None:
    require(isinstance(entry, dict) and set(entry) == ENTRY_FIELDS, "promotion-entry-fields")
    expected_sequence = 0 if previous is None else previous["sequence"] + 1
    require(entry["sequence"] == expected_sequence, "promotion-log-sequence")
    require(
        entry["previous_entry_digest"] == (None if previous is None else digest(previous)),
        "promotion-log-not-append-only",
    )
    require(HEX64.match(entry["release_id"]) is not None, "promotion-release-id")
    require(TIMESTAMP.match(entry["recorded_at"]) is not None, "promotion-recorded-at")
    require(
        isinstance(entry["approver"], str) and bool(entry["approver"].strip()),
        "promotion-without-approver",
    )
    require((entry["model_id"], entry["model_version"]) in models, "promotion-unregistered-model")
    release = releases.get(entry["release_id"])
    require(release is not None, "promotion-unknown-release")
    assert release is not None
    require(release["status"] == "released", "promotion-of-aborted-round-rejected")
    require(
        (release["model_id"], release["model_version"])
        == (entry["model_id"], entry["model_version"]),
        "promotion-release-model-differs",
    )
    require(entry["release_id"] not in promoted_before, "promotion-rollback-rejected")
    require(
        entry["supersedes"] == (None if previous is None else previous["release_id"]),
        "promotion-must-supersede-current",
    )
    utility_path = safe(promotions, entry["utility_result"])
    require(utility_path.is_file(), "promotion-without-utility-record-rejected")
    utility = load(utility_path)
    require(digest(utility) == entry["utility_result_digest"], "utility-record-digest-differs")
    require(utility.get("release_id") == entry["release_id"], "utility-record-release-differs")
    threshold_path = safe(promotions, entry["threshold"])
    require(threshold_path.is_file(), "promotion-threshold-missing")
    threshold = load(threshold_path)
    require(
        digest(threshold) == entry["threshold_digest"],
        "promotion-threshold-edited-after-run-rejected",
    )
    require(
        TIMESTAMP.match(threshold["declared_at"]) is not None
        and TIMESTAMP.match(release["round_started_at"]) is not None
        and threshold["declared_at"] < release["round_started_at"],
        "promotion-threshold-not-declared-before-run",
    )
    require(threshold["metric"] == utility["metric"], "utility-metric-differs-from-threshold")
    check_evidence(utility, promotions)
    require(passes(utility, threshold), BELOW_THRESHOLD)


def check_evidence(utility: dict[str, Any], promotions: Path) -> None:
    """A utility record citing a measured result must match that result's digest and value."""
    reference = utility.get("evidence")
    if reference is None:
        return
    require(
        isinstance(reference, dict) and set(reference) == {"path", "result_digest"},
        "utility-evidence-fields",
    )
    path = safe(promotions.resolve().parent, reference["path"])
    require(path.is_file(), "utility-evidence-missing")
    evidence = load(path)
    require(
        digest(evidence["result"]) == evidence["result_digest"] == reference["result_digest"],
        "utility-evidence-digest-differs",
    )
    measured = evidence["result"]["utility"]
    require(
        all(measured[key] == utility[key] for key in ("release_id", "metric", "value")),
        "utility-differs-from-evidence",
    )


def check_candidates(
    promotions: Path,
    previous: dict[str, Any] | None,
    promoted: set[str],
    models: dict[tuple[str, str], dict[str, Any]],
    releases: dict[str, dict[str, Any]],
) -> dict[str, str]:
    """Check each candidate as the next log entry; only a missed threshold is a verdict.

    A candidate is an entry that has not been appended to the log. Every integrity rule
    applies to it as to a logged entry and a failure is an error; falling short of its
    declared threshold is reported as `rejected`, and passing it as `promotable`, which
    still needs a named approver to append it.
    """
    verdicts: dict[str, str] = {}
    folder = promotions / "candidates"
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        try:
            check_entry(load(path), previous, promoted, models, releases, promotions)
        except PromotionError as error:
            if str(error) != BELOW_THRESHOLD:
                raise PromotionError(f"candidate {path.name}: {error}") from None
            verdicts[path.name] = "rejected: " + BELOW_THRESHOLD
        else:
            verdicts[path.name] = "promotable"
    return verdicts


def read_log(path: Path) -> list[dict[str, Any]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def validate(specs: Path, promotions: Path) -> dict[str, Any]:
    registry = load(specs / "model-registry-v1.json")
    schema = load(specs / "promotion-v1.json")
    require(schema.get("id") == "promotion-v1", "promotion-schema-id")
    require(set(schema["entry_fields"]) == ENTRY_FIELDS, "promotion-schema-fields-differ")
    models = check_registry(registry, specs)
    evaluation_path = specs / "evaluation-models-v1.json"
    evaluation: dict[tuple[str, str], dict[str, Any]] = {}
    if evaluation_path.is_file():
        evaluation = check_registry(load(evaluation_path), specs, "evaluation-models-v1")
        require(not set(evaluation) & set(models), "registry-duplicate-model-version")
    models = {**models, **evaluation}
    index = load(promotions / "releases-v1.json")
    releases = {r["release_id"]: r for r in index["releases"]}
    entries = read_log(promotions / "promotion-log-v1.jsonl")
    previous: dict[str, Any] | None = None
    promoted: set[str] = set()
    for entry in entries:
        check_entry(entry, previous, promoted, models, releases, promotions)
        promoted.add(entry["release_id"])
        previous = entry
    candidates = check_candidates(promotions, previous, promoted, models, releases)
    return {
        "candidates": candidates,
        "evaluation_models": len(evaluation),
        "models": len(models) - len(evaluation),
        "promotions": len(entries),
        "promoted_release": None if previous is None else previous["release_id"],
        "registry_digest": digest(registry),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("specs", type=Path, nargs="?", default=ROOT / "specs/models")
    parser.add_argument("promotions", type=Path, nargs="?", default=ROOT / "promotions")
    args = parser.parse_args(argv)
    try:
        result = validate(args.specs, args.promotions)
    except (OSError, json.JSONDecodeError) as error:
        print("promotion input error: " + str(error), file=sys.stderr)
        return 2
    except (PromotionError, KeyError, TypeError, ValueError, ZeroDivisionError) as error:
        print("promotion check failed: " + str(error), file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
