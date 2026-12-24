"""Require that fzkml-verifier stays portable: no_std + alloc, no host dependency.

Checks the crate as an operating system would link it (default features, i.e. without
`hosted`): it type-checks for x86_64-unknown-none, and its feature-resolved dependency
graph for that target has no crate that needs an operating system, a C compiler or a
random source, and no `std` feature. The checks' inner steps are private in that build, so
a caller cannot supply its own proof check. A clean graph is one piece of portability evidence;
it says nothing about the code a final image links (docs/PORTABLE-VERIFIER.md).
"""

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TARGET = "x86_64-unknown-none"
FORBIDDEN = {
    "cc",
    "getrandom",
    "hpke",
    "libc",
    "libsqlite3-sys",
    "pkg-config",
    "pyo3",
    "rusqlite",
    "vcpkg",
}


def cargo(*arguments: str) -> str:
    environment = {
        **os.environ,
        # The default SIMD backend needs SSE, which this target does not have.
        "RUSTFLAGS": '--cfg curve25519_dalek_backend="serial"',
    }
    result = subprocess.run(
        ["cargo", *arguments], cwd=ROOT, env=environment, stdout=subprocess.PIPE, text=True
    )
    if result.returncode != 0:
        raise SystemExit("portable-verifier: cargo " + " ".join(arguments) + " failed")
    return result.stdout


def problems(packages: str, features: str) -> list[str]:
    """Findings in `cargo tree` output: all edges, then normal edges with features."""
    names = {line.split()[0] for line in packages.splitlines() if line.strip()}
    found = [f"host dependency: {name}" for name in sorted(names & FORBIDDEN)]
    enabled = set(re.findall(r'^(\S+) feature "std"', features, re.MULTILINE))
    return found + [f"std enabled in: {name}" for name in sorted(enabled)]


def main() -> int:
    tree = ("tree", "--locked", "-p", "fzkml-verifier", "--target", TARGET, "--prefix", "none")
    found = problems(cargo(*tree, "-e", "normal,build"), cargo(*tree, "-e", "normal,features"))
    for problem in found:
        print("portable-verifier: " + problem, file=sys.stderr)
    if found:
        return 1
    cargo("check", "--locked", "-p", "fzkml-verifier", "--lib", "--target", TARGET)
    # A documentation test: without `hosted`, `primitives` is private.
    cargo("test", "--quiet", "--locked", "-p", "fzkml-verifier", "--doc")
    print(f"portable-verifier: ok ({TARGET})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
