"""リポジトリ全体の決まりを確かめる。"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
# 各リポジトリから呼ぶ再利用ワークフロー（道具ごとに 1 つ）
REUSABLE = ("node", "python", "ruby", "go", "swift", "docker", "terraform")


class RepoTest(unittest.TestCase):
    def test_workflows_do_not_swallow_failures(self) -> None:
        # 失敗を緑に見せる書き方は使わない（README の「失敗を隠さない」）
        for path in sorted(WORKFLOWS.glob("*.yml")):
            text = path.read_text(encoding="utf-8")
            for banned in ("continue-on-error", "|| true"):
                with self.subTest(file=path.name, banned=banned):
                    self.assertNotIn(banned, text)

    def test_workflows_exist(self) -> None:
        # 呼び出し側の検査名は「<呼び出し側のジョブ名> / check」になるので、ジョブ名は check にそろえる
        for name in REUSABLE:
            with self.subTest(workflow=name):
                path = WORKFLOWS / f"{name}.yml"
                self.assertTrue(path.is_file(), f"{path.name} が無い")
                text = path.read_text(encoding="utf-8")
                self.assertRegex(text, re.compile(r"^on:\n  workflow_call:", re.M))
                self.assertRegex(text, re.compile(r"^jobs:\n  check:", re.M))

    def test_tools_installed_by_workflows_are_pinned(self) -> None:
        # 上流の新しい版で 67 リポジトリの CI が一斉に赤くならないよう、ワークフローが入れる道具の版を固定する
        python = (WORKFLOWS / "python.yml").read_text(encoding="utf-8")
        node = (WORKFLOWS / "node.yml").read_text(encoding="utf-8")
        self.assertRegex(python, r'PIPENV_VERSION: "\d+\.\d+\.\d+"')
        self.assertRegex(python, r'PYTEST_VERSION: "\d+\.\d+\.\d+"')
        # 固定した版は上限にする。古い Python では、その Python で入る範囲の最新が入る
        # （pytest 9.2.0 は Python 3.10 以上、pipenv 2026.12.6 は 3.11 以上なので、== だと 3.9・3.10 で入らない）
        self.assertIn('"pipenv<=$PIPENV_VERSION"', python)
        self.assertIn('"pytest<=$PYTEST_VERSION"', python)
        self.assertNotIn('"pipenv==$PIPENV_VERSION"', python)
        self.assertNotIn('"pytest==$PYTEST_VERSION"', python)
        self.assertRegex(python, r'setup-uv@v[\d.]+\n(?:\s+if: .*\n)?\s+with:\n\s+version: "\d+\.\d+\.\d+"')
        self.assertNotIn("version=latest", node)


if __name__ == "__main__":
    unittest.main()
