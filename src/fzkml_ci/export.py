"""Public projection export of an accepted pilot-a1 round (OS-24).

`build` turns a round directory into a digest-listed bundle; `verify` re-derives every
digest from the retrieved bytes. Two input formats are accepted; anything else fails
closed:

- a protocol run (#241): a directory with a receipt-v1 `receipt.json`
  (`specs/run/receipt-v1.json`) and its `anchors.json`, as written by
  `scripts/demo-multiprocess`. Its client inputs are synthetic, so the projection is
  marked as a protocol run with synthetic inputs, never as participant data;
- the SYNTHETIC stand-in format of `ci/fixtures/export-round-pilot-a1-synthetic-v1`.

This module does not define, sign or verify a receipt: receipt verification is
delegated to the `fzkml-verify receipt` binary, and a protocol-run round is exported
only when that binary accepts the receipt. The field allowlist must
equal the "Public / verifier" column of the S02 observer table; without that table
nothing is built or verified. Provenance is not security evidence.

`verify` exit convention (OS-02): 0 accepted, 3 rejected (named code and path, or a
withdrawn payload), 2 usage or input/output error with no verdict.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from .publication import canonical_digest, observer_public_column, policy_digest
from .validate import MAX_TOTAL, ROOT, Invalid, bounded_file, load, public_tree

# New bundles use this version. `verify` and `withdraw` follow the version a bundle
# declares, so a released schema file and its `Contract` below are never edited.
SCHEMA_VERSION = "export-2.0.0"
PRODUCER = "src/fzkml_ci/export.py"
PROFILE = "protected-aggregation-v1-candidate"
LABEL = "pilot-a1"
CLIENTS = 3
RECIPIENTS = 3
THRESHOLD = 2
INPUT_FORMAT = "fzkml-synthetic-round-stand-in-v1"
PROJECTION_FORMAT = "fzkml-round-projection-provisional-v1"
PROTOCOL_PROJECTION_FORMAT = "fzkml-round-projection-protocol-run-synthetic-inputs-v1"
PROJECTION_FORMATS = frozenset({PROJECTION_FORMAT, PROTOCOL_PROJECTION_FORMAT})
RECEIPT_VERSION = "fzkml-receipt-v1"
OBSERVER_TABLE = "specs/privacy/observer-views-pilot-a1-v1.json"
OBSERVER_TABLE_PATH = ROOT / OBSERVER_TABLE
RECEIPT_SCHEMA = "specs/run/receipt-v1.json"
ROUND_POLICY = "ci/publication-policy-round-v1.json"
FIXTURE_POLICY_ID = "s04-public-synthetic-v1"
RECEIPT_VERIFIER = "fzkml-verify receipt"
# Built with `cargo build --release --locked -p fzkml-core --bin fzkml-verify`.
DEFAULT_VERIFIER = ROOT / "target" / "release" / "fzkml-verify"
VERIFIER_TIMEOUT = 300
# The OS-03 header identifies the receipt input as a Groth16 verifying-key file.
# The Rust verifier owns canonical decoding and its binding to the trusted anchors.
VERIFYING_KEY_BACKEND = b"groth16-bn254-arkworks-0.5"
VERIFYING_KEY_PREFIX = (
    b"FZKMLKEY\x01\x00\x02" + bytes((len(VERIFYING_KEY_BACKEND),)) + VERIFYING_KEY_BACKEND + b"\x20"
)
VERIFYING_KEY_HEADER_SIZE = len(VERIFYING_KEY_PREFIX) + 32 + 4 + 32 + 4
MAX_VERIFYING_KEY_BYTES = 32 * 1024
LOWER_HEX = re.compile(r"[0-9a-f]+")
VERIFIER_FIELDS = frozenset(
    {"sha256", "source_commit", "source_tree", "exit_code", "code", "anchors_sha256"}
)

MANIFEST = "manifest.json"
ANCHOR = "manifest.sha256"
PROJECTION = "receipt-projection.json"
EVIDENCE = "evidence.json"
LIMITATIONS_FILE = "limitations.txt"
POLICY = "policy.json"
CORRECTIONS = "corrections.json"
TOMBSTONES = "tombstones"
TEMPORARY = ".export-tmp-"
MAX_ENTRIES = 64

# Closed public projection as decided under DEC-9: model id, release_id and roots, plus
# the role identifiers kept in separate fields. `observer_check` requires it to equal the
# "Public / verifier" column of the S02 observer table on every build and verify.
PROJECTION_FIELDS = frozenset(
    {
        "format",
        "synthetic",
        "profile",
        "label",
        "model_id",
        "release_id",
        "roots",
        "training_clients",
        "aggregation_recipients",
        "threshold",
    }
)
ROOT_FIELDS = frozenset({"context", "accepted_root", "parent_state", "child_state"})
FORBIDDEN_FIELDS = frozenset(
    {
        "weighted_sum",
        "aggregate_share",
        "aggregate_shares",
        "accepted_envelope",
        "accepted_envelopes",
        "envelope",
        "envelopes",
        "share",
        "shares",
        "witness",
        "witnesses",
    }
)
# Also catches compound keys such as `secret_share` or `client_witness` in any bundle file.
FORBIDDEN_KEY = re.compile(r"(?:^|_)(?:weighted_sum|witness(?:es)?|shares?|envelopes?)(?:$|_)")
ALLOWLIST: dict[str, Any] = {
    "id": "round-projection-allowlist-v1",
    "status": "equals-observer-table-public-column",
    "observer_table": OBSERVER_TABLE,
    "fields": sorted(PROJECTION_FIELDS),
    "root_fields": sorted(ROOT_FIELDS),
    "forbidden": sorted(FORBIDDEN_FIELDS),
}
ROW_STATUSES = frozenset({"passed", "failed", "missing", "unsupported"})
FIXED_ROWS = (
    "round-journal",
    "receipt-release-binding",
    "projection-derivation",
    "receipt-verification",
    "receipt-schema",
    "observer-table",
    "release-certificate",
    "publication-policy",
)
IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
HEX64 = re.compile(r"[0-9a-f]{64}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
COMMIT = re.compile(r"[0-9a-f]{40}")
CODE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")

OPERATOR_WORDING = (
    "Local synthetic round: roles may be co-located on one host and no independence is "
    "claimed. Any multi-institution run: three distinct operators, none of which operates a "
    "training client or the coordinator. A recipient is always a separate role with its own "
    "key and is never identified with a training client."
)
LIMITATIONS = (
    OPERATOR_WORDING,
    "Provenance is not security evidence: the manifest digests show which bytes were "
    "exported, not that the round, its proofs or its participants are trustworthy.",
    "This bundle makes no privacy, differential-privacy or security statement.",
    "The field allowlist equals the Public / verifier column of the observer table "
    f"({OBSERVER_TABLE}), as decided under DEC-9 (model id, release_id and roots); it is "
    "only as correct as that table and is not a privacy analysis.",
    f"Receipt verification is delegated to `{RECEIPT_VERIFIER}`; while that check is "
    "unavailable the bundle records it as unsupported, never as passed.",
    "Integrity checks detect changes relative to the manifest. Without an independently "
    "obtained manifest digest (manifest.sha256 published separately), a consistently "
    "rewritten bundle is not detected.",
    "Independent retrieval needs a published location, which needs approval.",
)
SYNTHETIC_NOTICE = (
    "SYNTHETIC: exported from a synthetic round-directory fixture, not from a protocol run; "
    "identifiers and digests are made up."
)
# A protocol run of the pilot (scripts/demo-multiprocess) with synthetic client inputs.
PROTOCOL_NOTICES = (
    "SYNTHETIC INPUTS: exported from a receipt-v1 of a pilot-a1 protocol run whose client "
    "inputs are synthetic fixture values; it contains no participant data. Process separation "
    "on one host is not operator independence.",
    "The receipt was accepted by `fzkml-verify receipt` against the operator's anchors.json; "
    "that shows consistency with those anchors, not that the anchors are the right ones.",
    "Role identifiers are positional labels derived from the receipt's client and recipient "
    "counts, not identities. model_id is the registry identifier of the released model state; "
    "the model value is not exported.",
)


@dataclass(frozen=True)
class Contract:
    """What one declared bundle version promises; frozen once a bundle was built under it."""

    allowlist: dict[str, Any]
    limitations: tuple[str, ...]
    protocol_notices: tuple[str, ...]
    # export-1.0.0 recorded `model_id: null` for protocol runs.
    protocol_model_id_may_be_null: bool
    # The current allowlist claims to equal the live observer table. A superseded one is
    # compared with its own frozen value only, so editing the table cannot invalidate it.
    follows_observer_table: bool

    @property
    def publishable(self) -> bool:
        return self.follows_observer_table


CONTRACTS: dict[str, Contract] = {
    "export-1.0.0": Contract(
        allowlist={
            **ALLOWLIST,
            "id": "round-projection-allowlist-v0",
            "status": "provisional-until-observer-table",
        },
        limitations=(
            *LIMITATIONS[:3],
            "The field allowlist is provisional-until-observer-table "
            f"({OBSERVER_TABLE}); it follows the DEC-9 default (model id, release_id and "
            "roots) and is not a privacy analysis.",
            *LIMITATIONS[4:],
        ),
        protocol_notices=(
            *PROTOCOL_NOTICES[:2],
            "Role identifiers are positional labels derived from the receipt's client and "
            "recipient counts, not identities. model_id is null: receipt-v1 carries no model "
            "identifier.",
        ),
        protocol_model_id_may_be_null=True,
        follows_observer_table=False,
    ),
    SCHEMA_VERSION: Contract(
        allowlist=ALLOWLIST,
        limitations=LIMITATIONS,
        protocol_notices=PROTOCOL_NOTICES,
        protocol_model_id_may_be_null=False,
        follows_observer_table=True,
    ),
}


class Rejected(Invalid):
    """A verdict-bearing rejection: a fixed code and the bundle path it concerns."""

    def __init__(self, code: str, path: str) -> None:
        super().__init__(code)
        self.code = code
        self.path = path

    def __str__(self) -> str:
        return f"{self.code} path={self.path}"


class ReceiptRejected(Rejected):
    """`fzkml-verify receipt` rejected the round's receipt: the round is not exported."""

    def __init__(self, evidence_row: dict[str, Any]) -> None:
        super().__init__("export-receipt-rejected", "round:receipt.json")
        self.row = evidence_row


class UsageError(Exception):
    """Usage or input/output problem: no verdict is given (exit 2)."""


def reject(condition: bool, code: str, path: str) -> None:
    if not condition:
        raise Rejected(code, path)


def sha256(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def canonical(value: Any) -> bytes:
    """Deterministic serialization: identical input always gives identical bytes."""
    public_tree(value)
    text = json.dumps(value, sort_keys=True, indent=2, ensure_ascii=True, allow_nan=False)
    return (text + "\n").encode()


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise Invalid("duplicate-json-key")
        result[key] = value
    return result


def parse(data: bytes, path: str) -> Any:
    try:
        value = json.loads(data, object_pairs_hook=_pairs)
        public_tree(value)
    except Invalid as error:
        raise Rejected(f"export-{error}", path) from error
    except (ValueError, RecursionError, UnicodeError) as error:
        raise Rejected("export-invalid-json", path) from error
    return value


def read(path: Path, name: str) -> bytes:
    try:
        return bounded_file(path)
    except FileNotFoundError as error:
        raise Rejected("export-file-missing", name) from error
    except Invalid as error:
        raise Rejected(f"export-{error}", name) from error


def forbidden_keys(value: Any, path: str) -> None:
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            for key, child in item.items():
                reject(
                    key not in FORBIDDEN_FIELDS and not FORBIDDEN_KEY.search(key),
                    "export-forbidden-field",
                    path,
                )
                stack.append(child)
        elif isinstance(item, list):
            stack.extend(item)


def check_roles(clients: Any, recipients: Any, threshold: Any, path: str) -> None:
    for group, size in [(clients, CLIENTS), (recipients, RECIPIENTS)]:
        reject(
            isinstance(group, list)
            and len(group) == size
            and all(isinstance(x, str) and IDENTIFIER.fullmatch(x) for x in group)
            and len(set(group)) == size,
            "export-role-identifiers",
            path,
        )
    # Separate roles: a recipient id never equals, contains or is contained in a client id.
    reject(
        not any(r == c or r in c or c in r for r in recipients for c in clients),
        "export-recipient-reuses-client-identifier",
        path,
    )
    reject(type(threshold) is int and threshold == THRESHOLD, "export-threshold", path)


def check_projection(
    projection: Any, path: str = PROJECTION, contract: Contract = CONTRACTS[SCHEMA_VERSION]
) -> None:
    """Closed allowlist: unknown or forbidden fields are rejected, never dropped silently."""
    reject(isinstance(projection, dict), "export-projection-shape", path)
    forbidden_keys(projection, path)
    reject(set(projection) == PROJECTION_FIELDS, "export-projection-field-not-allowlisted", path)
    roots = projection["roots"]
    reject(
        isinstance(roots, dict) and set(roots) == ROOT_FIELDS,
        "export-projection-field-not-allowlisted",
        path,
    )
    reject(
        all(isinstance(v, str) and HEX64.fullmatch(v) for v in roots.values())
        and isinstance(projection["release_id"], str)
        and HEX64.fullmatch(projection["release_id"]) is not None,
        "export-projection-digest-format",
        path,
    )
    model_id = projection["model_id"]
    protocol = projection["format"] == PROTOCOL_PROJECTION_FORMAT
    reject(
        projection["format"] in PROJECTION_FORMATS
        and projection["profile"] == PROFILE
        and projection["label"] == LABEL
        and isinstance(projection["synthetic"], bool)
        # A protocol run is exported only with synthetic inputs: no participant data.
        and (projection["synthetic"] is True or not protocol)
        and (
            (isinstance(model_id, str) and 0 < len(model_id) <= 128)
            or (model_id is None and protocol and contract.protocol_model_id_may_be_null)
        ),
        "export-projection-scope",
        path,
    )
    check_roles(
        projection["training_clients"],
        projection["aggregation_recipients"],
        projection["threshold"],
        path,
    )


def check_approval(policy: dict[str, Any], path: str) -> dict[str, Any] | None:
    """Approval checks as in publication.authorize (publication.py:68-82); None if unapproved."""
    reject(
        {"version", "id", "status", "scope", "human_approval"} <= set(policy),
        "export-policy-fields",
        path,
    )
    # The existing policy covers only the public arithmetic fixture, not this producer.
    reject(
        isinstance(policy["id"], str)
        and 0 < len(policy["id"]) <= 128
        and policy["id"] != FIXTURE_POLICY_ID,
        "export-policy-scope",
        path,
    )
    approval = policy["human_approval"]
    if approval is None:
        reject(policy["status"] != "approved", "export-policy-status-without-approval", path)
        return None
    reject(
        policy["status"] == "approved" and isinstance(approval, dict),
        "export-policy-human-review-pending",
        path,
    )
    reject(
        set(approval) == {"reviewer", "date", "scope", "policy_digest", "evidence_url"},
        "export-human-approval-fields",
        path,
    )
    reject(
        all(isinstance(v, str) and bool(v.strip()) for v in approval.values()),
        "export-review-identity",
        path,
    )
    reject(approval["policy_digest"] == policy_digest(policy), "export-approval-policy-drift", path)
    reject(
        re.fullmatch(r"\d{4}-\d{2}-\d{2}", approval["date"]) is not None
        and approval["evidence_url"].startswith("https://github.com/FZKML/fzkml/"),
        "export-review-evidence",
        path,
    )
    return dict(approval)


def _receipt_input(data: bytes) -> Any:
    try:
        value = json.loads(data, object_pairs_hook=_pairs)
    except (ValueError, RecursionError, UnicodeError) as error:
        raise Invalid("invalid-json") from error
    if (
        isinstance(value, dict)
        and value.get("version") == RECEIPT_VERSION
        and "verifying_key" in value
    ):
        key = value["verifying_key"]
        if (
            not isinstance(key, str)
            or not 2 * VERIFYING_KEY_HEADER_SIZE < len(key) <= 2 * MAX_VERIFYING_KEY_BYTES
            or len(key) % 2
            or not LOWER_HEX.fullmatch(key)
        ):
            raise Invalid("receipt-verifying-key-encoding")
        encoded = bytes.fromhex(key)
        body_size = int.from_bytes(
            encoded[VERIFYING_KEY_HEADER_SIZE - 4 : VERIFYING_KEY_HEADER_SIZE], "little"
        )
        if not encoded.startswith(VERIFYING_KEY_PREFIX) or body_size != (
            len(encoded) - VERIFYING_KEY_HEADER_SIZE
        ):
            raise Invalid("receipt-verifying-key-encoding")
        # Exempt precisely this value from the generic string cap for internal receipt
        # input. The original key is passed to Rust and never included in the projection.
        public_tree({**value, "verifying_key": ""})
    else:
        public_tree(value)
    return value


def _input(round_dir: Path, name: str, required: bool = True) -> Any:
    path = round_dir / name
    if not path.exists():
        if required:
            raise UsageError(f"round-input-missing:{name}")
        return None
    try:
        return _receipt_input(bounded_file(path)) if name == "receipt.json" else load(path)
    except Invalid as error:
        raise Rejected(f"export-input-{error}", f"round:{name}") from error


def row(
    identifier: str,
    status: str,
    reason: str,
    tool: str,
    subject: str,
    subject_sha256: str | None = None,
) -> dict[str, Any]:
    return {
        "id": identifier,
        "status": status,
        "reason": reason,
        "tool": tool,
        "subject": subject,
        "subject_sha256": subject_sha256,
    }


def receipt_check() -> dict[str, Any]:
    # The stand-in format is not a receipt-v1 document, so `fzkml-verify receipt` cannot
    # check it; nothing is executed and the row is never `passed`.
    return row(
        "receipt-verification",
        "unsupported",
        f"the synthetic stand-in is not a receipt-v1 document; `{RECEIPT_VERIFIER}` "
        "cannot check it",
        RECEIPT_VERIFIER,
        "internal:receipt",
    )


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return "sha256:" + digest.hexdigest()


def _git(*args: str) -> str | None:
    try:
        process = subprocess.run(
            ["git", "-C", str(ROOT), *args],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return process.stdout if process.returncode == 0 else None


def source_identity() -> tuple[str | None, str | None]:
    """Commit and tracked-file state of the checkout the exporter runs in.

    The verifier binary is expected to be built from this checkout; that is recorded,
    not proven.
    """
    head = (_git("rev-parse", "HEAD") or "").strip()
    status = _git("status", "--porcelain", "--untracked-files=no")
    tree = None if status is None else ("clean" if not status.strip() else "modified")
    return (head if COMMIT.fullmatch(head) else None), tree


def _verdict(stdout: bytes) -> dict[str, Any]:
    lines = [line for line in stdout[:65536].splitlines() if line.strip()]
    try:
        value = json.loads(lines[0]) if len(lines) == 1 else None
    except (ValueError, UnicodeError):
        value = None
    return value if isinstance(value, dict) else {}


def receipt_verification(
    receipt: Path, anchors: Path, binary: Path
) -> tuple[dict[str, Any], str | None]:
    """Delegate to `fzkml-verify receipt <receipt> --trust <anchors>` (OS-02 convention).

    Exit 0 gives `passed`, exit 3 `failed` with the verifier's code, and anything else
    (exit 2, a missing binary, unexpected output) `unsupported`, never `passed`. Only the
    verdict, the code and the printed release_id are read from the output; nothing else
    the verifier prints is copied. Returns the evidence row and that release_id.
    """
    commit, tree = source_identity()
    record: dict[str, Any] = {
        "sha256": None,
        "source_commit": commit,
        "source_tree": tree,
        "exit_code": None,
        "code": None,
        "anchors_sha256": sha256(read(anchors, "round:anchors.json")),
    }
    status, release_id = "unsupported", None
    if not binary.is_file() or not os.access(binary, os.X_OK):
        reason = f"`{RECEIPT_VERIFIER}` binary not found; not checked"
    else:
        record["sha256"] = _file_digest(binary)
        try:
            process = subprocess.run(
                [str(binary), "receipt", str(receipt), "--trust", str(anchors)],
                capture_output=True,
                env={"LC_ALL": "C"},
                timeout=VERIFIER_TIMEOUT,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            reason = f"`{RECEIPT_VERIFIER}` could not be run; not checked"
        else:
            record["exit_code"] = process.returncode
            verdict = _verdict(process.stdout)
            printed, code = verdict.get("release_id"), verdict.get("code")
            if (
                process.returncode == 0
                and verdict.get("accepted") is True
                and isinstance(printed, str)
                and HEX64.fullmatch(printed)
            ):
                status, release_id = "passed", printed
                reason = "exit 0: receipt accepted against the round's anchors.json"
            elif (
                process.returncode == 3
                and verdict.get("accepted") is False
                and isinstance(code, str)
                and CODE.fullmatch(code)
            ):
                status, record["code"] = "failed", code
                reason = f"exit 3: receipt rejected with {code}"
            else:
                reason = (
                    f"exit {process.returncode}: usage or input/output error, or unexpected "
                    "output; no verdict"
                )
    entry = row(
        "receipt-verification",
        status,
        reason,
        RECEIPT_VERIFIER,
        "round:receipt.json",
        sha256(read(receipt, "round:receipt.json")),
    )
    entry["verifier"] = record
    return entry, release_id


def observer_check(data: bytes, path: str) -> set[str]:
    """As publication.round_candidate: the "Public / verifier" column of the observer table
    must equal the closed projection allowlist. Returns the unresolved cells."""
    table = parse(data, path)
    rows = table.get("fields") if isinstance(table, dict) else None
    reject(
        isinstance(rows, list) and all(isinstance(r, dict) for r in rows),
        "export-observer-table-fields",
        path,
    )
    try:
        public, unresolved = observer_public_column(table)
    except Invalid as error:
        raise Rejected(f"export-{error}", path) from error
    reject(
        public == PROJECTION_FIELDS, "export-allowlist-differs-from-observer-public-column", path
    )
    return unresolved


def observer_table() -> bytes:
    """The allowlist claims to equal this table's public column, so the table is required."""
    if not OBSERVER_TABLE_PATH.exists():
        raise UsageError(f"observer-table-missing:{OBSERVER_TABLE}")
    return read(OBSERVER_TABLE_PATH, f"repository:{OBSERVER_TABLE}")


def observer_row() -> dict[str, Any]:
    subject = f"repository:{OBSERVER_TABLE}"
    data = observer_table()
    unresolved = observer_check(data, subject)
    return row(
        "observer-table",
        "unsupported" if unresolved else "passed",
        "Public / verifier column equals the allowlist; unresolved cells, not exported: "
        + ", ".join(sorted(unresolved))
        if unresolved
        else "Public / verifier column equals the allowlist",
        "fzkml_ci.export",
        subject,
        sha256(data),
    )


def _hex(value: Any) -> str:
    return bytes(value).hex()


def _protocol_round(
    round_dir: Path, receipt: dict[str, Any], binary: Path
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """A receipt-v1 of a protocol run with synthetic inputs (scripts/demo-multiprocess)."""
    where, anchors_where = "round:receipt.json", "round:anchors.json"
    anchors = _input(round_dir, "anchors.json")
    schema_bytes = bounded_file(ROOT / RECEIPT_SCHEMA)
    schema = parse(schema_bytes, f"repository:{RECEIPT_SCHEMA}")
    reject(Draft202012Validator(schema).is_valid(receipt), "export-receipt-schema", where)
    anchors_schema = {"$defs": schema["$defs"], "$ref": "#/$defs/anchors"}
    reject(
        Draft202012Validator(anchors_schema).is_valid(anchors),
        "export-anchors-schema",
        anchors_where,
    )
    verification, printed = receipt_verification(
        round_dir / "receipt.json", round_dir / "anchors.json", binary
    )
    if verification["status"] == "failed":
        raise ReceiptRejected(verification)
    if verification["status"] != "passed":
        raise UsageError("receipt-verification-unsupported: " + verification["reason"])
    certificate, released, permit = receipt["certificate"], receipt["released"], receipt["permit"]
    context = receipt["context"]
    release_id = _hex(certificate["release_id"])
    # The release certificate binds the release_id the projection carries.
    reject(
        certificate["profile"] == LABEL
        and anchors["profile"] == LABEL
        and printed == release_id
        and all(
            certificate[name] == released[name] == permit[name]
            for name in ["release_id", "context", "accepted_root"]
        )
        and certificate["parent"] == released["parent"],
        "export-release-certificate-binding",
        where,
    )
    # State v2 names the registered model. The verifier recomputes this child from the
    # proved context and refuses an unregistered model or another child.
    model_id = released["child"].get("model_id")
    reject(isinstance(model_id, str), "export-receipt-model-id", where)
    clients, recipients = context.get("clients"), context.get("recipients")
    unavailable = context.get("max_unavailable_recipients")
    reject(
        isinstance(clients, list)
        and isinstance(recipients, list)
        and type(unavailable) is int
        and 0 <= unavailable < len(recipients),
        "export-role-identifiers",
        where,
    )
    # Positional labels from the counts: the receipt's role keys are not projected.
    training_clients = [f"client-{i}" for i in range(1, len(clients) + 1)]
    aggregation_recipients = [f"recipient-{i}" for i in range(1, len(recipients) + 1)]
    # Shares needed at release: the recipients minus the tolerated unavailable ones.
    threshold = len(recipients) - unavailable
    check_roles(training_clients, aggregation_recipients, threshold, where)
    projection = {
        "format": PROTOCOL_PROJECTION_FORMAT,
        "synthetic": True,
        "profile": PROFILE,
        "label": LABEL,
        "model_id": model_id,
        "release_id": release_id,
        "roots": {
            "context": _hex(certificate["context"]),
            "accepted_root": _hex(certificate["accepted_root"]),
            "parent_state": _hex(certificate["parent"]),
            "child_state": _hex(certificate["child"]),
        },
        "training_clients": training_clients,
        "aggregation_recipients": aggregation_recipients,
        "threshold": threshold,
    }
    check_projection(projection)
    every_proof = len(receipt["accepted"]) == len(clients)
    rows = [
        row(
            "round-journal",
            "missing",
            "a receipt-v1 round directory has no round journal; acceptance rests on the "
            "authority-signed release certificate checked by fzkml-verify receipt",
            "fzkml_ci.export",
            "internal:journal",
        ),
        row(
            "receipt-release-binding",
            "passed",
            "release certificate, released result and permit agree on release_id, context, "
            "accepted root and parent; release_id equals the verifier's output",
            "fzkml_ci.export",
            where,
        ),
        row(
            "projection-derivation",
            "passed",
            f"projected under the allowlist {ALLOWLIST['id']}",
            "fzkml_ci.export",
            PROJECTION,
            sha256(canonical(projection)),
        ),
        verification,
        row(
            "receipt-schema",
            "passed",
            f"receipt.json and anchors.json validate against {RECEIPT_SCHEMA}",
            "fzkml_ci.export",
            f"repository:{RECEIPT_SCHEMA}",
            sha256(schema_bytes),
        ),
        observer_row(),
        row(
            "release-certificate",
            "passed",
            "certificate member of the receipt binds this release_id (digest: SHA-256 of its "
            "sorted-key compact JSON); its signature is checked by fzkml-verify receipt",
            "fzkml_ci.export",
            f"{where}#certificate",
            canonical_digest(certificate),
        ),
    ]
    for client in training_clients:
        rows.append(
            row(
                f"proof-verification:{client}",
                "passed" if every_proof else "missing",
                "Groth16 proof of this accepted contribution checked by fzkml-verify receipt"
                if every_proof
                else "the receipt does not hold one accepted contribution per training client",
                RECEIPT_VERIFIER if every_proof else "fzkml_ci.export",
                f"internal:proof:{client}",
            )
        )
    return projection, rows


def assemble(
    round_dir: Path, policy_path: Path | None = None, verifier: Path | None = None
) -> dict[str, bytes]:
    """Return every bundle file (including manifest and anchor) as deterministic bytes."""
    if not round_dir.is_dir():
        raise UsageError("round-directory-not-found")
    receipt = _input(round_dir, "receipt.json")
    reject(isinstance(receipt, dict), "export-input-shape", "round:receipt.json")
    if receipt.get("version") == RECEIPT_VERSION:
        projection, rows = _protocol_round(round_dir, receipt, verifier or DEFAULT_VERIFIER)
        return _package(projection, rows, PROTOCOL_NOTICES, policy_path)
    projection, rows = _stand_in_round(round_dir, receipt)
    return _package(projection, rows, (SYNTHETIC_NOTICE,), policy_path)


def _stand_in_round(
    round_dir: Path, receipt: dict[str, Any]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The SYNTHETIC stand-in round directory (made-up values, not a protocol run)."""
    release = _input(round_dir, "release-record.json")
    journal = _input(round_dir, "journal.json")
    proofs = _input(round_dir, "proof-verification.json", required=False)
    where = "round:receipt.json"
    reject(receipt.get("format") == INPUT_FORMAT, "export-receipt-format-unsupported", where)
    reject(receipt.get("synthetic") is True, "export-synthetic-marker-required", where)
    reject(
        receipt.get("profile") == PROFILE and receipt.get("label") == LABEL,
        "export-profile-scope",
        where,
    )
    check_roles(
        receipt.get("training_clients"),
        receipt.get("aggregation_recipients"),
        receipt.get("threshold"),
        where,
    )
    clients: list[str] = receipt["training_clients"]
    roots = {name: receipt.get(name) for name in sorted(ROOT_FIELDS)}
    release_id = receipt.get("release_id")
    reject(
        isinstance(release, dict)
        and release.get("release_id") == release_id
        and release.get("context") == roots["context"]
        and release.get("accepted_root") == roots["accepted_root"]
        and release.get("parent") == roots["parent_state"]
        and release.get("child") == roots["child_state"],
        "export-round-binding-mismatch",
        "round:release-record.json",
    )
    events = journal.get("events") if isinstance(journal, dict) else None
    reject(
        isinstance(events, list)
        and bool(events)
        and all(isinstance(e, dict) for e in events)
        and [e.get("seq") for e in events] == list(range(1, len(events) + 1))
        and events[-1].get("event") == "round-accepted"
        and events[-1].get("release_id") == release_id,
        "export-round-not-accepted",
        "round:journal.json",
    )
    projection = {
        "format": PROJECTION_FORMAT,
        "synthetic": receipt["synthetic"],
        "profile": PROFILE,
        "label": LABEL,
        "model_id": receipt.get("model_id"),
        "release_id": release_id,
        "roots": roots,
        "training_clients": clients,
        "aggregation_recipients": receipt["aggregation_recipients"],
        "threshold": receipt["threshold"],
    }
    check_projection(projection)
    projection_bytes = canonical(projection)

    rows = [
        row(
            "round-journal",
            "passed",
            "terminal journal event is round-accepted for this release_id",
            "fzkml_ci.export",
            "internal:journal",
        ),
        row(
            "receipt-release-binding",
            "passed",
            "receipt and release record agree on release_id and roots",
            "fzkml_ci.export",
            "internal:release-record",
        ),
        row(
            "projection-derivation",
            "passed",
            f"projected under the allowlist {ALLOWLIST['id']}",
            "fzkml_ci.export",
            PROJECTION,
            sha256(projection_bytes),
        ),
        receipt_check(),
        row(
            "receipt-schema",
            "unsupported",
            f"the synthetic stand-in is not a receipt-v1 document ({RECEIPT_SCHEMA})",
            "fzkml_ci.export",
            f"repository:{RECEIPT_SCHEMA}",
        ),
        observer_row(),
        row(
            "release-certificate",
            "missing",
            "release certificate is not on main (OS-12 #200)",
            "fzkml_ci.export",
            "internal:release-certificate",
        ),
    ]
    # Every training client gets a proof row; absent rows are recorded as missing.
    reported: dict[str, dict[str, Any]] = {}
    proof_rows = proofs.get("rows") if isinstance(proofs, dict) else None
    if proofs is not None:
        reject(isinstance(proof_rows, list), "export-input-shape", "round:proof-verification.json")
    for entry in proof_rows or []:
        reject(
            isinstance(entry, dict)
            and set(entry) == {"client", "status", "reason"}
            and entry["client"] in clients
            and entry["client"] not in reported
            and entry["status"] in ROW_STATUSES
            and isinstance(entry["reason"], str)
            and 0 < len(entry["reason"]) <= 300,
            "export-proof-row-invalid",
            "round:proof-verification.json",
        )
        reported[entry["client"]] = entry
    for client in clients:
        entry = reported.get(client)
        rows.append(
            row(
                f"proof-verification:{client}",
                entry["status"] if entry else "missing",
                entry["reason"] if entry else "no proof-verification row for this client",
                "input:proof-verification.json",
                f"internal:proof:{client}",
            )
        )

    return projection, rows


def _package(
    projection: dict[str, Any],
    rows: list[dict[str, Any]],
    notices: Sequence[str],
    policy_path: Path | None,
) -> dict[str, bytes]:
    projection_bytes = canonical(projection)
    release_id = projection["release_id"]
    files: dict[str, bytes] = {PROJECTION: projection_bytes}
    policy_entry: dict[str, Any] | None = None
    approval: dict[str, Any] | None = None
    if policy_path is None and (ROOT / ROUND_POLICY).exists():
        policy_path = ROOT / ROUND_POLICY
    if policy_path is None:
        rows.append(
            row(
                "publication-policy",
                "missing",
                f"{ROUND_POLICY} is not on main (OS-32 #219); approval_state is none",
                "fzkml_ci.export",
                f"repository:{ROUND_POLICY}",
            )
        )
    else:
        try:
            policy_bytes = bounded_file(policy_path)
        except FileNotFoundError as error:
            raise UsageError("policy-not-found") from error
        except Invalid as error:
            raise Rejected(f"export-{error}", "policy") from error
        policy = parse(policy_bytes, "policy")
        reject(isinstance(policy, dict), "export-policy-fields", "policy")
        approval = check_approval(policy, "policy")
        files[POLICY] = policy_bytes
        policy_entry = {"id": policy["id"], "path": POLICY, "policy_digest": policy_digest(policy)}
        rows.append(
            row(
                "publication-policy",
                "passed" if approval else "missing",
                "approval bound to the policy digest"
                if approval
                else "policy human_approval is null; publication blocked, local export only",
                "fzkml_ci.export",
                POLICY,
                sha256(policy_bytes),
            )
        )
    reject({r["id"] for r in rows} >= set(FIXED_ROWS), "export-evidence-row-missing", EVIDENCE)
    files[EVIDENCE] = canonical({"rows": rows})
    lines = ["FZKML round export: limitations", ""]
    lines += [*notices, ""] if projection["synthetic"] else []
    files[LIMITATIONS_FILE] = ("\n".join(lines + list(LIMITATIONS)) + "\n").encode()
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "synthetic": projection["synthetic"],
        "profile": PROFILE,
        "label": LABEL,
        "release_id": release_id,
        "producer": {"path": PRODUCER, "sha256": sha256(bounded_file(ROOT / PRODUCER))},
        "allowlist": ALLOWLIST,
        "files": [
            {"path": name, "sha256": sha256(data), "bytes": len(data), "state": "present"}
            for name, data in sorted(files.items())
        ],
        "approval_state": "approved" if approval else "none",
        "policy": policy_entry,
        "approval": approval,
    }
    for name, data in files.items():
        if name.endswith(".json"):
            forbidden_keys(parse(data, name), name)
    manifest_bytes = finish_manifest(manifest)
    files[MANIFEST] = manifest_bytes
    files[ANCHOR] = anchor(manifest_bytes)
    reject(sum(len(v) for v in files.values()) <= MAX_TOTAL, "export-bundle-size", ".")
    return files


def check_manifest(manifest: Any) -> Contract:
    """Validate a manifest under the schema version it declares; unknown versions reject."""
    version = manifest.get("schema_version") if isinstance(manifest, dict) else None
    contract = CONTRACTS.get(version) if isinstance(version, str) else None
    if contract is None:
        raise Rejected("export-schema-version-unsupported", MANIFEST)
    schema = load(ROOT / "schemas" / f"{version}.json")
    reject(Draft202012Validator(schema).is_valid(manifest), "export-manifest-schema", MANIFEST)
    return contract


def finish_manifest(manifest: dict[str, Any]) -> bytes:
    check_manifest(manifest)
    return canonical(manifest)


def anchor(manifest_bytes: bytes) -> bytes:
    # sha256sum-compatible line; publish this digest separately to anchor the bundle.
    return f"{hashlib.sha256(manifest_bytes).hexdigest()}  {MANIFEST}\n".encode()


def _guard(path: Path) -> None:
    if path.absolute().is_relative_to(ROOT):
        current = ROOT
        for part in path.absolute().relative_to(ROOT).parts:
            current /= part
            if current.is_symlink():
                raise UsageError("output-path-symlink")


def write_atomic(path: Path, data: bytes) -> None:
    """Write via a temporary file in the same directory, fsync, then rename (as research.write)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=TEMPORARY, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)
    descriptor = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def listing(directory: Path) -> dict[str, Path]:
    """All entries below a bundle directory; symlinks and unexpected directories reject."""
    found: dict[str, Path] = {}
    for current, directories, names in os.walk(directory, followlinks=False):
        base = Path(current)
        for name in directories:
            relative = (base / name).relative_to(directory).as_posix()
            reject(
                relative == TOMBSTONES and not (base / name).is_symlink(),
                "export-unlisted-file",
                relative,
            )
        for name in names:
            relative = (base / name).relative_to(directory).as_posix()
            found[relative] = base / name
            reject(len(found) <= MAX_ENTRIES + 2, "export-bundle-entries", ".")
    return found


def _finish(output: Path, files: dict[str, bytes]) -> None:
    # Last step of an export: the anchor is written only after the manifest is durable.
    write_atomic(output / ANCHOR, files[ANCHOR])


def build(
    round_dir: Path,
    output: Path,
    policy_path: Path | None = None,
    verifier: Path | None = None,
) -> dict[str, Any]:
    """Export a bundle. Re-running into a partial export of the same round resumes it."""
    files = assemble(round_dir, policy_path, verifier)
    _guard(output)
    if output.exists() and not output.is_dir():
        raise UsageError("output-not-a-directory")
    output.mkdir(parents=True, exist_ok=True)
    for relative, path in listing(output).items():
        if path.name.startswith(TEMPORARY):
            path.unlink()  # Leftover of an interrupted atomic write; never a bundle file.
            continue
        reject(relative in files, "export-output-conflict", relative)
        reject(read(path, relative) == files[relative], "export-output-conflict", relative)
    for name in sorted(set(files) - {MANIFEST, ANCHOR}):
        write_atomic(output / name, files[name])
    write_atomic(output / MANIFEST, files[MANIFEST])
    _finish(output, files)
    manifest = json.loads(files[MANIFEST])
    return {
        "status": "exported",
        "manifest_sha256": sha256(files[MANIFEST]),
        "approval_state": manifest["approval_state"],
        "approved": manifest["approval_state"] == "approved",
        "files": len(manifest["files"]),
        "bytes": sum(len(v) for v in files.values()),
    }


def _manifest(bundle: Path) -> tuple[bytes, dict[str, Any], Contract]:
    if not bundle.is_dir():
        raise UsageError("bundle-not-found")
    path = bundle / MANIFEST
    if not path.exists() and not path.is_symlink():
        raise UsageError("manifest-not-found")
    data = read(path, MANIFEST)
    manifest = parse(data, MANIFEST)
    return data, manifest, check_manifest(manifest)


def verify(
    bundle: Path,
    expected_manifest_sha256: str | None = None,
    for_publication: bool = False,
) -> dict[str, Any]:
    """Re-derive every digest from the bytes on disk. Raises Rejected or UsageError."""
    manifest_bytes, manifest, contract = _manifest(bundle)
    found = listing(bundle)
    reject(ANCHOR in found, "export-bundle-incomplete", ANCHOR)
    reject(read(found[ANCHOR], ANCHOR) == anchor(manifest_bytes), "export-anchor-mismatch", ANCHOR)
    if expected_manifest_sha256 is not None:
        reject(
            expected_manifest_sha256.removeprefix("sha256:")
            == hashlib.sha256(manifest_bytes).hexdigest(),
            "export-manifest-anchor-mismatch",
            MANIFEST,
        )
    reject(manifest["allowlist"] == contract.allowlist, "export-allowlist-version", MANIFEST)
    entries = {e["path"]: e for e in manifest["files"]}
    reject(len(entries) == len(manifest["files"]), "export-duplicate-path", MANIFEST)
    reject(not ({MANIFEST, ANCHOR} & set(entries)), "export-manifest-self-listed", MANIFEST)
    present = {p for p, e in entries.items() if e["state"] == "present"}
    withdrawn = sorted(p for p, e in entries.items() if e["state"] == "withdrawn")
    for relative in sorted(found):
        reject(relative in present | {MANIFEST, ANCHOR}, "export-unlisted-file", relative)
    for relative in withdrawn:
        reject(relative not in found, "export-withdrawn-payload-present", relative)
        reject(
            relative not in {CORRECTIONS} and not relative.startswith(TOMBSTONES + "/"),
            "export-withdrawn-record",
            relative,
        )
    total = len(manifest_bytes)
    content: dict[str, bytes] = {}
    for relative in sorted(present):
        reject(relative in found, "export-file-missing", relative)
        data = read(found[relative], relative)
        reject(sha256(data) == entries[relative]["sha256"], "export-digest-mismatch", relative)
        reject(len(data) == entries[relative]["bytes"], "export-digest-mismatch", relative)
        content[relative] = data
        total += len(data)
    reject(total <= MAX_TOTAL, "export-bundle-size", ".")
    documents = {n: parse(d, n) for n, d in content.items() if n.endswith(".json")}
    for name, document in documents.items():
        forbidden_keys(document, name)
    for required in [EVIDENCE, LIMITATIONS_FILE, PROJECTION]:
        reject(required in entries, "export-file-missing", required)

    # None when the projection was withdrawn and its input format can't be re-derived.
    protocol: bool | None = None
    if PROJECTION in documents:
        projection = documents[PROJECTION]
        check_projection(projection, contract=contract)
        reject(
            projection["release_id"] == manifest["release_id"]
            and projection["synthetic"] == manifest["synthetic"],
            "export-receipt-binding-mismatch",
            PROJECTION,
        )
        protocol = projection["format"] == PROTOCOL_PROJECTION_FORMAT
    if contract.follows_observer_table:
        observer_check(observer_table(), f"repository:{OBSERVER_TABLE}")
    if EVIDENCE in documents:
        ids = _check_evidence(documents[EVIDENCE], entries, protocol)
        if PROJECTION in documents:
            clients = documents[PROJECTION]["training_clients"]
            reject(
                {f"proof-verification:{c}" for c in clients} <= ids,
                "export-evidence-row-missing",
                EVIDENCE,
            )
    if LIMITATIONS_FILE in content:
        lines = content[LIMITATIONS_FILE].decode("utf-8", "replace").splitlines()
        notices = [(SYNTHETIC_NOTICE,), contract.protocol_notices]
        if protocol is not None:
            notices = [contract.protocol_notices if protocol else (SYNTHETIC_NOTICE,)]
        reject(
            all(sentence in lines for sentence in contract.limitations)
            and (
                not manifest["synthetic"]
                or any(all(n in lines for n in notice) for notice in notices)
            ),
            "export-limitations-text",
            LIMITATIONS_FILE,
        )
    approved = _check_approval_state(manifest, entries, documents)
    _check_withdrawals(withdrawn, entries, documents)
    if for_publication:
        reject(approved, "export-publication-human-review-pending", MANIFEST)
        reject(not withdrawn, "export-payload-withdrawn", withdrawn[0] if withdrawn else MANIFEST)
        # A superseded version stays verifiable but is rebuilt before it is published.
        reject(contract.publishable, "export-publication-superseded-version", MANIFEST)
    return {
        "verdict": "withdrawn" if withdrawn else "accepted",
        "approved": approved,
        "withdrawn": withdrawn,
        "manifest_sha256": sha256(manifest_bytes),
        "schema_version": manifest["schema_version"],
    }


def _verifier_record(status: str, record: Any) -> bool:
    """A recorded `fzkml-verify receipt` run must agree with the row status."""
    if record is None:
        return status != "passed"
    if not (isinstance(record, dict) and set(record) == VERIFIER_FIELDS):
        return False
    binary, exit_code, code = record["sha256"], record["exit_code"], record["code"]
    commit = record["source_commit"]
    well_formed = (
        (binary is None or (isinstance(binary, str) and DIGEST.fullmatch(binary) is not None))
        and (commit is None or (isinstance(commit, str) and COMMIT.fullmatch(commit) is not None))
        and record["source_tree"] in {None, "clean", "modified"}
        and isinstance(record["anchors_sha256"], str)
        and DIGEST.fullmatch(record["anchors_sha256"]) is not None
        and (exit_code is None or type(exit_code) is int)
        and (code is None or (isinstance(code, str) and CODE.fullmatch(code) is not None))
    )
    if status == "passed":
        return well_formed and binary is not None and exit_code == 0 and code is None
    if status == "failed":
        return well_formed and exit_code == 3 and code is not None
    return well_formed and status == "unsupported" and exit_code not in {0, 3} and code is None


def _check_evidence(
    evidence: Any, entries: dict[str, dict[str, Any]], protocol: bool | None = None
) -> set[str]:
    fields = {"id", "status", "reason", "tool", "subject", "subject_sha256"}
    rows: Any = evidence.get("rows") if isinstance(evidence, dict) else None
    reject(
        isinstance(rows, list)
        and set(evidence) == {"rows"}
        and all(
            isinstance(r, dict)
            and (
                set(r) == fields
                or (r.get("id") == "receipt-verification" and set(r) == fields | {"verifier"})
            )
            and r["status"] in ROW_STATUSES
            for r in rows
        ),
        "export-evidence-shape",
        EVIDENCE,
    )
    ids = [r["id"] for r in rows]
    reject(len(ids) == len(set(ids)), "export-evidence-shape", EVIDENCE)
    # Rows are retained, never dropped: every fixed row must still be present.
    reject(set(FIXED_ROWS) <= set(ids), "export-evidence-row-missing", EVIDENCE)
    by_id = {r["id"]: r for r in rows}
    # The exporter never claims a receipt check it could not run: `passed` needs a recorded
    # fzkml-verify run with exit 0, and the stand-in format never has one.
    receipt = by_id["receipt-verification"]
    record = receipt.get("verifier")
    reject(
        receipt["tool"] == RECEIPT_VERIFIER
        and _verifier_record(receipt["status"], record)
        and (protocol is not False or record is None),
        "export-receipt-check-claimed",
        EVIDENCE,
    )
    # A protocol-run bundle exists only for a receipt the verifier accepted.
    reject(
        protocol is not True
        or (receipt["status"] == "passed" and by_id["release-certificate"]["status"] == "passed"),
        "export-receipt-verification-required",
        EVIDENCE,
    )
    for r in rows:
        subject = r["subject"]
        if subject in entries:
            # A substituted file whose manifest entry was rehashed no longer matches the
            # digest the evidence row recorded at export time.
            reject(
                r["subject_sha256"] == entries[subject]["sha256"],
                "export-receipt-binding-mismatch" if subject == PROJECTION else "export-binding",
                subject,
            )
        elif subject.startswith(("round:", "repository:")):
            # Digest of an input outside the bundle, for a holder of that input to compare.
            digest = r["subject_sha256"]
            reject(
                digest is None
                or (isinstance(digest, str) and DIGEST.fullmatch(digest) is not None),
                "export-binding",
                EVIDENCE,
            )
        else:
            reject(r["subject_sha256"] is None, "export-binding", EVIDENCE)
    reject(
        by_id["projection-derivation"]["subject"] == PROJECTION,
        "export-receipt-binding-mismatch",
        PROJECTION,
    )
    return set(ids)


def _check_approval_state(
    manifest: dict[str, Any],
    entries: dict[str, dict[str, Any]],
    documents: dict[str, Any],
) -> bool:
    policy_entry = manifest["policy"]
    if policy_entry is None:
        reject(POLICY not in entries, "export-unlisted-file", POLICY)
        return False
    reject(POLICY in entries, "export-file-missing", POLICY)
    if POLICY not in documents:
        return False  # withdrawn: the approval can no longer be re-derived
    policy = documents[POLICY]
    reject(isinstance(policy, dict), "export-policy-fields", POLICY)
    approval = check_approval(policy, POLICY)
    reject(
        policy_entry["id"] == policy["id"]
        and policy_entry["policy_digest"] == policy_digest(policy),
        "export-approval-policy-drift",
        POLICY,
    )
    reject(approval == manifest["approval"], "export-approval-policy-drift", MANIFEST)
    reject(
        (approval is not None) == (manifest["approval_state"] == "approved"),
        "export-approval-state",
        MANIFEST,
    )
    return approval is not None


def _tombstone(path: str) -> str:
    return f"{TOMBSTONES}/{path}.tombstone"


def _check_withdrawals(
    withdrawn: list[str], entries: dict[str, dict[str, Any]], documents: dict[str, Any]
) -> None:
    if not withdrawn:
        return
    corrections = documents.get(CORRECTIONS)
    records = corrections.get("records") if isinstance(corrections, dict) else None
    reject(isinstance(records, list), "export-correction-missing", CORRECTIONS)
    for relative in withdrawn:
        tombstone: Any = documents.get(_tombstone(relative) + ".json")
        reject(
            isinstance(tombstone, dict)
            and tombstone.get("path") == relative
            and tombstone.get("sha256") == entries[relative]["sha256"]
            and tombstone.get("bytes") == entries[relative]["bytes"],
            "export-tombstone-missing",
            relative,
        )
        reject(
            any(
                isinstance(r, dict)
                and r.get("id") == tombstone.get("correction_id")
                and r.get("artifact_path") == relative
                and r.get("old_digest") == entries[relative]["sha256"]
                for r in records or []
            ),
            "export-correction-missing",
            relative,
        )


def withdraw(bundle: Path, relative: str, reason: str, date: str) -> dict[str, Any]:
    """Retention exercise: delete one payload, keep a digest tombstone and a correction."""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) is None or not 0 < len(reason.strip()) <= 300:
        raise UsageError("withdraw-date-or-reason")
    manifest_bytes, manifest, _ = _manifest(bundle)
    entries = {e["path"]: e for e in manifest["files"]}
    reject(
        relative in entries
        and relative != CORRECTIONS
        and not relative.startswith(TOMBSTONES + "/"),
        "export-withdraw-path",
        relative,
    )
    entry = entries[relative]
    if entry["state"] == "withdrawn":
        # Resume an interrupted withdrawal: the manifest already records the tombstone.
        (bundle / relative).unlink(missing_ok=True)
        verify(bundle)
        return {"status": "already-withdrawn", "path": relative}
    verify(bundle)
    corrections: dict[str, Any] = {"records": []}
    if CORRECTIONS in entries:
        corrections = parse(read(bundle / CORRECTIONS, CORRECTIONS), CORRECTIONS)
    identifier = f"correction-{len(corrections['records']) + 1}"
    corrections["records"].append(
        {
            "id": identifier,
            "date": date,
            "artifact_path": relative,
            "old_digest": entry["sha256"],
            "old_manifest_sha256": sha256(manifest_bytes),
            "reason": reason,
            "corrected_record": None,
            "impact": "Payload removed from this export bundle; its digest is kept as a "
            "tombstone. Consumers that retrieved it must revalidate; the exporter records no "
            "dependent claims.",
        }
    )
    tombstone = {
        "path": relative,
        "sha256": entry["sha256"],
        "bytes": entry["bytes"],
        "withdrawn_on": date,
        "correction_id": identifier,
    }
    new = {
        _tombstone(relative) + ".json": canonical(tombstone),
        CORRECTIONS: canonical(corrections),
    }
    entry["state"] = "withdrawn"
    for name, data in new.items():
        entries[name] = {
            "path": name,
            "sha256": sha256(data),
            "bytes": len(data),
            "state": "present",
        }
    manifest["files"] = [entries[name] for name in sorted(entries)]
    updated = finish_manifest(manifest)
    for name, data in sorted(new.items()):
        write_atomic(bundle / name, data)
    write_atomic(bundle / MANIFEST, updated)
    write_atomic(bundle / ANCHOR, anchor(updated))
    (bundle / relative).unlink()
    return {"status": "withdrawn", "path": relative, "manifest_sha256": sha256(updated)}


def _emit(values: dict[str, Any]) -> None:
    print(
        " ".join(f"{k}={str(v).lower() if isinstance(v, bool) else v}" for k, v in values.items())
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="export-evidence",
        description="Export or verify the public projection bundle of a pilot-a1 round.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    build_parser = commands.add_parser("build", help="export a round directory")
    build_parser.add_argument("round_dir", type=Path)
    build_parser.add_argument("--output", type=Path, required=True)
    build_parser.add_argument("--policy", type=Path, help=f"default: {ROUND_POLICY} if present")
    build_parser.add_argument(
        "--verifier",
        type=Path,
        help="fzkml-verify binary for a receipt-v1 round (default: target/release/fzkml-verify)",
    )
    verify_parser = commands.add_parser("verify", help="verify a retrieved bundle")
    verify_parser.add_argument("bundle", type=Path)
    verify_parser.add_argument("--expected-manifest-sha256")
    verify_parser.add_argument(
        "--for-publication", action="store_true", help="also require an approval"
    )
    withdraw_parser = commands.add_parser("withdraw", help="retention: tombstone a payload")
    withdraw_parser.add_argument("bundle", type=Path)
    withdraw_parser.add_argument("path")
    withdraw_parser.add_argument("--reason", required=True)
    withdraw_parser.add_argument("--date", required=True)
    try:
        args = parser.parse_args(argv)
    except SystemExit as stop:
        return 2 if stop.code else 0
    try:
        if args.command == "build":
            _emit(build(args.round_dir, args.output, args.policy, args.verifier))
        elif args.command == "withdraw":
            _emit(withdraw(args.bundle, args.path, args.reason, args.date))
        else:
            report = verify(args.bundle, args.expected_manifest_sha256, args.for_publication)
            if report["withdrawn"]:
                first = report["withdrawn"][0]
                _emit({"verdict": "withdrawn", "code": "export-payload-withdrawn", "path": first})
                return 3
            _emit({k: v for k, v in report.items() if k != "withdrawn"})
    except ReceiptRejected as error:
        _emit(
            {
                "verdict": "rejected",
                "code": error.code,
                "path": error.path,
                "verifier_code": error.row["verifier"]["code"],
            }
        )
        return 3
    except Rejected as error:
        _emit({"verdict": "rejected", "code": error.code, "path": error.path})
        return 3
    except Invalid as error:
        _emit({"verdict": "rejected", "code": f"export-{error}", "path": "."})
        return 3
    except UsageError as error:
        print(f"error=usage reason={error}", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"error=io reason={type(error).__name__}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
