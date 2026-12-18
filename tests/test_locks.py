"""locks.py（lock から入っている版を読む）を確かめる。"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from locks import UnsupportedLock, ecosystem_of, is_unsupported_lock, normalize_name, parse_lock  # noqa: E402


class ParseLockTest(unittest.TestCase):
    def test_package_lock_v3_reads_nested_and_scoped_packages(self) -> None:
        lock = {
            "packages": {
                "": {"name": "root"},
                "node_modules/lodash": {"version": "4.17.20"},
                "node_modules/@babel/core": {"version": "7.1.0"},
                "node_modules/a/node_modules/lodash": {"version": "4.17.21"},
                "node_modules/linked": {"link": True, "resolved": "packages/linked"},
            }
        }
        self.assertEqual(
            parse_lock("package-lock.json", json.dumps(lock)),
            {"lodash": {"4.17.20", "4.17.21"}, "@babel/core": {"7.1.0"}},
        )

    def test_package_lock_uses_real_name_of_alias_and_skips_workspace_folders(self) -> None:
        # 別名（"string-width-cjs": "npm:string-width@^4"）は name に本当の名前がある。
        # node_modules/ を含まない鍵は workspace のフォルダ（手元のパッケージ）
        lock = {
            "packages": {
                "": {"name": "root"},
                "node_modules/string-width-cjs": {"name": "string-width", "version": "4.2.3"},
                "apps/web": {"name": "@x/web", "version": "0.1.0"},
                "apps/web/node_modules/lodash": {"version": "4.17.21"},
                "node_modules/@x/web": {"resolved": "apps/web", "link": True},
            }
        }
        self.assertEqual(
            parse_lock("package-lock.json", json.dumps(lock)),
            {"string-width": {"4.2.3"}, "lodash": {"4.17.21"}},
        )

    def test_package_lock_v1_reads_nested_dependencies(self) -> None:
        lock = {"dependencies": {"a": {"version": "1.0.0", "dependencies": {"b": {"version": "2.0.0"}}}}}
        self.assertEqual(parse_lock("sub/package-lock.json", json.dumps(lock)), {"a": {"1.0.0"}, "b": {"2.0.0"}})

    def test_uv_lock_normalizes_names(self) -> None:
        text = '[[package]]\nname = "Requests"\nversion = "2.31.0"\n'
        self.assertEqual(parse_lock("uv.lock", text), {"requests": {"2.31.0"}})

    def test_pipfile_lock_reads_default_and_develop(self) -> None:
        lock = {"default": {"Django": {"version": "==4.2.1"}}, "develop": {"pytest": {"version": "==8.0.0"}}}
        self.assertEqual(parse_lock("Pipfile.lock", json.dumps(lock)), {"django": {"4.2.1"}, "pytest": {"8.0.0"}})

    def test_requirements_reads_only_pinned_lines(self) -> None:
        text = "Flask==2.0.1\n# memo\nnumpy>=1.0\n-r other.txt\nrequests[socks]==2.25.0 ; python_version<'3.12'\n"
        self.assertEqual(parse_lock("requirements-dev.txt", text), {"flask": {"2.0.1"}, "requests": {"2.25.0"}})

    def test_gemfile_lock_reads_specs_and_drops_platform(self) -> None:
        text = (
            "GEM\n  remote: https://rubygems.org/\n  specs:\n"
            "    nokogiri (1.15.4-x86_64-linux)\n    rails (7.0.8)\n      actionpack (= 7.0.8)\n"
            "\nPLATFORMS\n  ruby\n"
        )
        self.assertEqual(parse_lock("Gemfile.lock", text), {"nokogiri": {"1.15.4"}, "rails": {"7.0.8"}})

    def test_go_mod_reads_require_blocks_and_lines(self) -> None:
        text = (
            "module x\n\nrequire (\n\tgolang.org/x/net v0.17.0\n"
            "\tgithub.com/BurntSushi/toml v1.3.2 // indirect\n)\nrequire example.com/a v1.0.0\n"
        )
        self.assertEqual(
            parse_lock("go.mod", text),
            {"golang.org/x/net": {"0.17.0"}, "github.com/BurntSushi/toml": {"1.3.2"}, "example.com/a": {"1.0.0"}},
        )

    def test_unsupported_locks_raise(self) -> None:
        for path in ("frontend/pnpm-lock.yaml", "yarn.lock", "Package.resolved", "npm-shrinkwrap.json",
                     "poetry.lock", "pdm.lock", "bun.lock", "bun.lockb"):
            with self.subTest(path=path), self.assertRaises(UnsupportedLock):
                parse_lock(path, "")


class EcosystemTest(unittest.TestCase):
    def test_ecosystem_of(self) -> None:
        self.assertEqual(ecosystem_of("package-lock.json"), "npm")
        self.assertEqual(ecosystem_of("gen_apps/x/requirements.txt"), "pip")
        self.assertEqual(ecosystem_of("requirements-dev.txt"), "pip")
        self.assertEqual(ecosystem_of("uv.lock"), "pip")
        self.assertEqual(ecosystem_of("Pipfile.lock"), "pip")
        self.assertEqual(ecosystem_of("Gemfile.lock"), "rubygems")
        self.assertEqual(ecosystem_of("go.mod"), "go")
        self.assertIsNone(ecosystem_of("package.json"))
        self.assertIsNone(ecosystem_of("pnpm-lock.yaml"))

    def test_ecosystem_of_reads_other_requirements_names(self) -> None:
        self.assertEqual(ecosystem_of("dev-requirements.txt"), "pip")
        self.assertEqual(ecosystem_of("api/requirements/base.txt"), "pip")
        self.assertIsNone(ecosystem_of("docs/notes.txt"))

    def test_is_unsupported_lock(self) -> None:
        for path in ("web/npm-shrinkwrap.json", "poetry.lock", "pdm.lock", "bun.lock", "bun.lockb", "yarn.lock"):
            with self.subTest(path=path):
                self.assertTrue(is_unsupported_lock(path))
        for path in ("package-lock.json", "go.sum", "package.json", "Pipfile"):
            with self.subTest(path=path):
                self.assertFalse(is_unsupported_lock(path))

    def test_normalize_name(self) -> None:
        self.assertEqual(normalize_name("pip", "Foo_Bar.baz"), "foo-bar-baz")
        self.assertEqual(normalize_name("pip", "a__-b"), "a-b")
        self.assertEqual(normalize_name("npm", "@Scope/Name"), "@Scope/Name")


if __name__ == "__main__":
    unittest.main()
