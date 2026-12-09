"""Public synthetic sibling-certificate structure retained from PRs #125 and #156."""

from __future__ import annotations

from typing import Any


def require(condition: object, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def context() -> dict[str, Any]:
    return {
        "sid": "synthetic:m4",
        "round": 1,
        "parent": "parent0",
        "relation": "integer-sum-v1",
        "key": "fixture-key",
        "accepted_root": "fixture-roster-root",
        "model": "synthetic-model",
        "optimizer_state": "empty",
        "parameters": "fixture-v1",
        "payload_type": "weighted-numerator",
        "release_id": "release1",
        "roster": [[f"c{i}", 1] for i in range(4)],
    }


def certificate() -> dict[str, Any]:
    bound = context()
    leaves = [
        {
            "kind": "leaf",
            "id": f"c{i}",
            "weight": 1,
            "value": i + 1,
            "context": dict(bound),
            "available": True,
        }
        for i in range(4)
    ]
    branches = [
        {
            "kind": "branch",
            "children": leaves[i : i + 2],
            "sum": sum(j + 1 for j in range(i, i + 2)),
            "weight": 2,
        }
        for i in (0, 2)
    ]
    return {"kind": "branch", "children": branches, "sum": 10, "weight": 4}


def check_certificate_structure(tree: dict[str, Any], expected: dict[str, Any]) -> dict[str, Any]:
    """Check transparent fixture semantics; never label this a recursive proof."""
    expected_weights = dict(expected["roster"])
    seen: set[str] = set()
    order: list[str] = []

    def walk(node: dict[str, Any], depth: int) -> tuple[int, int, int]:
        require(depth <= 4, "certificate-depth-bound")
        if node.get("kind") == "leaf":
            require(
                node["id"] in expected_weights and node["id"] not in seen,
                "duplicate-or-unknown-leaf",
            )
            seen.add(node["id"])
            order.append(node["id"])
            require(node["context"] == expected, "disconnected-state-or-wrong-key")
            require(node["available"] is True, "missing-data-availability")
            require(
                type(node["weight"]) is int
                and 1 <= node["weight"] <= 4
                and type(node["value"]) is int
                and abs(node["value"]) <= 80
                and node["weight"] == expected_weights[node["id"]],
                "leaf-domain-or-weight-policy",
            )
            return node["weight"] * node["value"], node["weight"], depth
        require(
            node.get("kind") == "branch" and 1 <= len(node["children"]) <= 4,
            "certificate-node-shape",
        )
        values = [walk(child, depth + 1) for child in node["children"]]
        total, weight = sum(v[0] for v in values), sum(v[1] for v in values)
        require(node["sum"] == total and node["weight"] == weight, "wrong-sum-or-weight")
        return total, weight, max(v[2] for v in values)

    total, weight, depth = walk(tree, 0)
    require(order == [row[0] for row in expected["roster"]], "wrong-ordered-roster")
    return {
        "sum": total,
        "weight": weight,
        "depth": depth,
        "leaves": len(order),
        "proof_backend": "not-integrated",
        "zero_knowledge": "not-established",
    }
