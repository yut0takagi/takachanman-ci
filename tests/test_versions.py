"""versions.py（版の比べ方）を確かめる。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from versions import major, version_key  # noqa: E402


class VersionKeyTest(unittest.TestCase):
    def test_release_versions_become_number_tuples(self) -> None:
        self.assertEqual(version_key("1.2.3"), (1, 2, 3))
        self.assertEqual(version_key("v1.2.3"), (1, 2, 3))
        self.assertEqual(version_key("7.0.8.4"), (7, 0, 8, 4))

    def test_pre_post_and_build_versions_are_none(self) -> None:
        for version in ("2.0.0-rc.1", "1.0.0a1", "1.0.post1", "1.0.0+build", "", "latest"):
            with self.subTest(version=version):
                self.assertIsNone(version_key(version))

    def test_major(self) -> None:
        self.assertEqual(major("v2.3.4"), 2)
        self.assertEqual(major("0.17.0"), 0)


if __name__ == "__main__":
    unittest.main()
