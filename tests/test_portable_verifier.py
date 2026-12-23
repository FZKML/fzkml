"""The portability check reports what it is there to refuse."""

import unittest

from check_portable_verifier import problems

CLEAN = "fzkml-verifier v0.1.0 (/src)\nsha2 v0.10.8\nrand v0.8.5\n"


class PortableVerifierTests(unittest.TestCase):
    def test_clean_graph_has_no_findings(self) -> None:
        self.assertEqual(problems(CLEAN, 'sha2 v0.10.8\nserde feature "alloc"\n'), [])

    def test_host_dependency_is_reported(self) -> None:
        for name in ("getrandom", "libsqlite3-sys", "cc", "hpke"):
            self.assertEqual(problems(f"{CLEAN}{name} v1.0.0\n", ""), [f"host dependency: {name}"])

    def test_std_feature_is_reported_once(self) -> None:
        features = 'ark-std feature "std"\nark-std feature "std" (*)\n'
        self.assertEqual(problems(CLEAN, features), ["std enabled in: ark-std"])


if __name__ == "__main__":
    unittest.main()
