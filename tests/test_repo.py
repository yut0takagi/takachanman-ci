"""リポジトリ全体の決まりを確かめる。"""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"


class RepoTest(unittest.TestCase):
    def test_workflows_do_not_swallow_failures(self) -> None:
        # 失敗を緑に見せる書き方は使わない（README の「失敗を隠さない」）
        for path in sorted(WORKFLOWS.glob("*.yml")):
            text = path.read_text(encoding="utf-8")
            for banned in ("continue-on-error", "|| true"):
                with self.subTest(file=path.name, banned=banned):
                    self.assertNotIn(banned, text)


if __name__ == "__main__":
    unittest.main()
