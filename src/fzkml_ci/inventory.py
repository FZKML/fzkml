"""Lock-derived transitive SPDX inventory; unresolved rights remain visible."""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from pathlib import Path
from typing import Any

from .research import write
from .validate import ROOT, require

# SPDX requires the text of every LicenseRef a document uses. generate() also runs on the
# locks and *dependencies.json of a release archive alone, so the text is kept here.
EXTRACTED_LICENSES = {
    "LicenseRef-SQLite-Public-Domain": (
        "The author disclaims copyright to this source code.  In place of\n"
        "a legal notice, here is a blessing:\n\n"
        "   May you do good and not evil.\n"
        "   May you find forgiveness for yourself and forgive others.\n"
        "   May you share freely, never taking more than you give."
    )
}


# Workspace packages; each inherits the repository license.
LOCAL_PACKAGES = {
    "fzkml-assurance",
    "fzkml-ci",
    "fzkml-core",
    "fzkml-models",
    "fzkml-python",
    "fzkml-run",
    "fzkml-verifier",
}


def generate(root: Path = ROOT) -> dict[str, Any]:
    lock = tomllib.loads((root / "uv.lock").read_text())
    rust = tomllib.loads((root / "Cargo.lock").read_text())
    # (ecosystem, name, version) -> (declared, selected in the reviewed inventory)
    licenses: dict[tuple[str, str, str], tuple[str, str]] = {}
    # Consume reviewed provenance inventories, including the CI foundation inventory when present.
    for path in sorted((root / "compliance").glob("*dependencies.json")):
        document = json.loads(path.read_text())
        for dep in document.get("dependencies", []):
            name = dep["name"].lower().replace("_", "-")
            if path.name == "rust-dependencies.json":
                # Cargo's older "A/B" form means "A OR B".
                declared = re.sub(r"\s*/\s*", " OR ", dep["declared_license"])
                licenses["cargo", name, dep["version"]] = (declared, dep["selected_license"])
            else:
                declared = dep.get("license", dep.get("license_expression", "NOASSERTION"))
                licenses["pypi", name, dep["version"]] = (declared, "NOASSERTION")
    packages = []
    findings = []
    all_packages = [("pypi", p) for p in lock["package"]]
    all_packages += [("cargo", p) for p in rust["package"]]
    tools = (root / "tools-requirements.txt").read_text()
    for name, version in re.findall(r"^([A-Za-z0-9_-]+)==([^\s]+)", tools, re.MULTILINE):
        all_packages.append(("pypi", {"name": name, "version": version}))
    seen = set()
    for ecosystem, package in all_packages:
        name, version = package["name"], package["version"]
        identity = (ecosystem, name, version)
        if identity in seen:
            continue
        seen.add(identity)
        identifier = f"SPDXRef-{ecosystem}-{name}"
        license_id, selected = (
            ("Apache-2.0", "NOASSERTION")
            if name in LOCAL_PACKAGES
            else licenses.get(
                (ecosystem, name.lower().replace("_", "-"), version), ("NOASSERTION", "NOASSERTION")
            )
        )
        if license_id == "NOASSERTION":
            findings.append(
                {
                    "package": identifier,
                    "status": "unresolved-license",
                    "action": "Review upstream terms and retain required notices.",
                }
            )
        location = package.get("sdist", {}).get("url", "NOASSERTION")
        entry = {
            "name": name,
            "SPDXID": identifier,
            "versionInfo": version,
            "downloadLocation": location,
            "filesAnalyzed": False,
            "licenseConcluded": selected,
            "licenseDeclared": license_id,
            "copyrightText": "NOASSERTION",
            "externalRefs": [
                {
                    "referenceCategory": "PACKAGE-MANAGER",
                    "referenceType": "purl",
                    "referenceLocator": f"pkg:{ecosystem}/{name}@{version}",
                }
            ],
        }
        packages.append(entry)
    digests = {
        name: hashlib.sha256((root / name).read_bytes()).hexdigest()
        for name in ["uv.lock", "Cargo.lock", "tools-requirements.txt"]
    }
    document_id = hashlib.sha256(json.dumps(digests, sort_keys=True).encode()).hexdigest()
    sbom = {
        "spdxVersion": "SPDX-2.3",
        "dataLicense": "CC0-1.0",
        "SPDXID": "SPDXRef-DOCUMENT",
        "name": "fzkml-locked-dependencies",
        "documentNamespace": f"https://github.com/FZKML/fzkml/sbom/{document_id}",
        "creationInfo": {"creators": ["Tool: fzkml-ci-0.1.0"], "created": "2026-11-24T00:00:00Z"},
        "packages": packages,
        "relationships": [
            {
                "spdxElementId": "SPDXRef-DOCUMENT",
                "relationshipType": "DESCRIBES",
                "relatedSpdxElement": package["SPDXID"],
            }
            for package in packages
        ],
    }
    references = {
        reference
        for package in packages
        for reference in re.findall(r"LicenseRef-[A-Za-z0-9.-]+", package["licenseConcluded"])
    }
    require(references <= EXTRACTED_LICENSES.keys(), "inventory-license-reference")
    sbom["hasExtractedLicensingInfos"] = [
        {"licenseId": reference, "extractedText": EXTRACTED_LICENSES[reference]}
        for reference in sorted(references)
    ]
    require(len(packages) <= 1000, "inventory-package-limit")
    return {
        "version": 1,
        "lock_digests": digests,
        "sbom": sbom,
        "findings": findings,
        "limitations": [
            "Includes all lock packages, including platform-conditional dependencies.",
            "No compatibility/rights conclusion; datasets and model terms are separate.",
            "licenseConcluded of a crate is the selection in compliance/rust-dependencies.json.",
            "Hosted runner tools and stdlib are external infrastructure.",
        ],
    }


if __name__ == "__main__":
    document = generate()
    write(ROOT / "compliance" / "dependency-inventory.json", document)
    write(ROOT / "dist" / "dependencies.spdx.json", document["sbom"])
