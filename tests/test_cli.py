"""add_ci.py の CLI（書き込み・既定のブランチ・終了コード）を確かめる。"""

import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from add_ci import main  # noqa: E402

CI = Path(".github/workflows/ci.yml")
DEPENDABOT = Path(".github/dependabot.yml")


class CliTestCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        self.git("init", "-q")

    def git(self, *args: str) -> None:
        subprocess.run(["git", "-C", str(self.repo), *args], check=True)

    def make(self, files: dict[str, str]) -> None:
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def run_cli(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main([str(self.repo), *args])
        return code, out.getvalue(), err.getvalue()

    def node_repo(self) -> None:
        self.make({"package.json": "{}", "package-lock.json": "{}"})


class WriteTest(CliTestCase):
    def test_writes_both_files(self) -> None:
        self.node_repo()
        code, _, err = self.run_cli("--default-branch", "main")
        self.assertEqual(code, 0, err)
        ci = (self.repo / CI).read_text(encoding="utf-8")
        self.assertIn("yut0takagi/takachanman-ci/.github/workflows/node.yml@v1", ci)
        self.assertIn('package-ecosystem: "npm"', (self.repo / DEPENDABOT).read_text(encoding="utf-8"))
        # 見分けた道具・フォルダ・版を 1 行ずつ出す
        self.assertIn("node\tnpm\t.\t-", err)

    def test_refuses_existing_ci_yml(self) -> None:
        self.node_repo()
        self.make({str(CI): "既存\n"})
        code, _, err = self.run_cli("--default-branch", "main")
        self.assertEqual(code, 2)
        self.assertIn("ci.yml", err)
        self.assertEqual((self.repo / CI).read_text(encoding="utf-8"), "既存\n")
        self.assertFalse((self.repo / DEPENDABOT).exists())

    def test_refuses_existing_dependabot_yaml(self) -> None:
        self.node_repo()
        self.make({".github/dependabot.yaml": "既存\n"})
        code, _, _ = self.run_cli("--default-branch", "main")
        self.assertEqual(code, 2)
        self.assertFalse((self.repo / CI).exists())

    def test_only_dependabot(self) -> None:
        self.node_repo()
        self.make({str(CI): "既存\n"})
        code, _, err = self.run_cli("--only", "dependabot")
        self.assertEqual(code, 0, err)
        self.assertEqual((self.repo / CI).read_text(encoding="utf-8"), "既存\n")
        self.assertIn('package-ecosystem: "npm"', (self.repo / DEPENDABOT).read_text(encoding="utf-8"))

    def test_only_dependabot_refuses_existing(self) -> None:
        self.node_repo()
        self.make({str(DEPENDABOT): "既存\n"})
        code, _, _ = self.run_cli("--only", "dependabot")
        self.assertEqual(code, 2)
        self.assertEqual((self.repo / DEPENDABOT).read_text(encoding="utf-8"), "既存\n")

    def test_dry_run_writes_nothing(self) -> None:
        self.node_repo()
        code, out, _ = self.run_cli("--default-branch", "main", "--dry-run")
        self.assertEqual(code, 0)
        self.assertFalse((self.repo / ".github").exists())
        self.assertIn(f"# ==> {CI.as_posix()}\n", out)
        self.assertIn(f"# ==> {DEPENDABOT.as_posix()}\n", out)
        self.assertIn("node.yml@v1", out)

    def test_no_tools_exits_1(self) -> None:
        self.make({"README.md": "x"})
        code, _, err = self.run_cli("--default-branch", "main")
        self.assertEqual(code, 1)
        self.assertIn("道具が見つからない", err)
        self.assertFalse((self.repo / ".github").exists())


class DefaultBranchTest(CliTestCase):
    def test_default_branch_from_origin_head(self) -> None:
        self.node_repo()
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
        code, _, err = self.run_cli()
        self.assertEqual(code, 0, err)
        self.assertIn('branches: ["develop"]', (self.repo / CI).read_text(encoding="utf-8"))

    def test_default_branch_unknown_exits_2(self) -> None:
        self.node_repo()
        code, _, err = self.run_cli()
        self.assertEqual(code, 2)
        self.assertIn("--default-branch", err)
        self.assertFalse((self.repo / ".github").exists())


class OptionsTest(CliTestCase):
    def test_detect_error_exits_1_and_lists_problems(self) -> None:
        self.make({"web/package.json": "{}", "api/requirements.txt": ""})
        code, _, err = self.run_cli("--default-branch", "main")
        self.assertEqual(code, 1)
        lines = [line for line in err.splitlines() if line.startswith(("api:", "web:"))]
        self.assertEqual([line.split(":")[0] for line in lines], ["api", "web"])
        self.assertFalse((self.repo / ".github").exists())

    def test_python_version_flag_fills_problem(self) -> None:
        self.make({"api/requirements.txt": "", "tools/requirements.txt": "", "tools/.python-version": "3.12\n"})
        code, _, err = self.run_cli("--default-branch", "main", "--python-version", "3.11")
        self.assertEqual(code, 0, err)
        ci = (self.repo / CI).read_text(encoding="utf-8")
        self.assertIn('working-directory: "api"\n      python-version: "3.11"\n', ci)
        # .python-version のあるフォルダには入れない
        self.assertIn('working-directory: "tools"\n\n', ci + "\n")

    def test_node_version_flag_goes_to_all_node_targets(self) -> None:
        self.make({
            "web/package.json": "{}", "web/package-lock.json": "{}",
            "app/package.json": "{}", "app/package-lock.json": "{}",
        })
        code, _, err = self.run_cli("--default-branch", "main", "--node-version", "20")
        self.assertEqual(code, 0, err)
        self.assertEqual((self.repo / CI).read_text(encoding="utf-8").count('node-version: "20"'), 2)

    def test_exclude(self) -> None:
        self.make({"package.json": "{}", "package-lock.json": "{}", "old/package.json": "{}"})
        code, _, err = self.run_cli("--default-branch", "main", "--exclude", "old")
        self.assertEqual(code, 0, err)


if __name__ == "__main__":
    unittest.main()
