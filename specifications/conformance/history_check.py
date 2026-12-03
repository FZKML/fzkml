"""Exercise PR #70's existing assess entry point at an explicitly pinned checkout."""

import argparse
import json
import subprocess
import sys
from dataclasses import asdict
from pathlib import Path

SOURCE = "859c3128538d2070067ff536b68bffa18b9be147"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    root = args.source.resolve()
    commit = subprocess.check_output(
        ["git", "-C", str(root), "rev-parse", "HEAD"], text=True
    ).strip()
    dirty = subprocess.check_output(
        ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"], text=True
    ).strip()
    if commit != SOURCE or dirty:
        raise ValueError("requires clean pinned PR70 source")
    sys.path.insert(0, str(root / "src"))
    from fzkml_protocol.experiments import certificate, genesis, successor
    from fzkml_protocol.histories import TrustedLedger, assess

    start = genesis()
    first = successor(start, (6, 5), "step1")
    second = successor(first, (5, 5), "step2")
    states = (start, first, second)
    certificates = (certificate(start, first), certificate(first, second))
    available = {c.root: c for c in certificates}
    ids = tuple(c.root for c in certificates)

    # An explicit ideal membership oracle, never a cryptographic proof verifier.
    def ideal(c):
        return available.get(c.root) == c

    result = assess(start, states, ids, available, ideal, TrustedLedger(start))
    assert result.connected and result.local_validity == "valid"
    assert result.global_consistency == "ledger-selected"
    assert second.release_ids == ("step1", "step2")
    print(
        json.dumps(
            {
                "source_commit": commit,
                "source_dirty": False,
                "execution_mode": "reference-only",
                "evidence_kind": "ideal-oracle-reference",
                "proof_verified": False,
                "assessment": asdict(result),
                "states": [asdict(s) for s in states],
                "state_roots": [s.root for s in states],
                "certificate_ids": ids,
                "limitations": [
                    "Ideal verifier membership only",
                    "In-memory trusted selection only",
                    "No durable authority, deployment privacy or liveness guarantee",
                ],
            },
            sort_keys=True,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
