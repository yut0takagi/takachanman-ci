"""add_ci.py の書き出し（ci.yml・dependabot.yml・必須の検査の名前）を確かめる。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from add_ci import Target, render_ci, render_dependabot, required_checks  # noqa: E402

USES = "uses: yut0takagi/takachanman-ci/.github/workflows/{}.yml@v1"


def jobs_section(text: str) -> str:
    return "\n" + text.split("\njobs:\n", 1)[1]


class RenderCiTest(unittest.TestCase):
    def test_single_job_name_and_uses(self) -> None:
        text = render_ci([Target("node", "npm", ".", {})], "main")
        self.assertIn("\n  node:\n", jobs_section(text))
        self.assertIn(USES.format("node"), text)
        self.assertNotIn("working-directory", text)
        self.assertNotIn("with:", text)

    def test_triggers_permissions_and_concurrency(self) -> None:
        text = render_ci([Target("go", "go", ".", {})], "main")
        self.assertIn("on:\n  pull_request:\n  push:\n    branches: [\"main\"]\n  workflow_dispatch:\n", text)
        self.assertIn("permissions:\n  contents: read\n", text)
        # PR は同じ PR の前の検査を止める。push は commit ごとに別のグループにし、待っている検査も取り消さない
        self.assertIn("  group: ci-${{ github.event_name == 'pull_request' && github.ref || github.sha }}\n", text)
        self.assertIn("cancel-in-progress: ${{ github.event_name == 'pull_request' }}", text)

    def test_options_are_passed_quoted(self) -> None:
        text = render_ci([Target("python", "pip", "api", {"python-version": "3.9"})], "main")
        self.assertIn('    with:\n      working-directory: "api"\n      python-version: "3.9"\n', text)

    def test_two_dirs_get_slug_names(self) -> None:
        text = render_ci([Target("node", "npm", "api", {}), Target("node", "npm", "web", {})], "main")
        jobs = jobs_section(text)
        self.assertIn("\n  node-api:\n", jobs)
        self.assertIn("\n  node-web:\n", jobs)
        self.assertNotIn("\n  node:\n", jobs)

    def test_slug_is_lowercase_ascii(self) -> None:
        text = render_ci([Target("node", "npm", "apps/My_Web", {}), Target("node", "npm", "api", {})], "main")
        self.assertIn("\n  node-apps-my-web:\n", jobs_section(text))

    def test_japanese_dir_gets_numbered_name_and_quoted_path(self) -> None:
        text = render_ci([Target("node", "npm", "web", {}), Target("node", "npm", "日本語 フォルダ", {})], "main")
        jobs = jobs_section(text)
        self.assertIn("\n  node-web:\n", jobs)
        self.assertIn("\n  node-2:\n", jobs)
        self.assertIn('working-directory: "日本語 フォルダ"', text)

    def test_duplicate_slugs_get_numbers(self) -> None:
        text = render_ci([Target("node", "npm", "a-b", {}), Target("node", "npm", "a/b", {})], "main")
        jobs = jobs_section(text)
        self.assertIn("\n  node-a-b:\n", jobs)
        self.assertIn("\n  node-2:\n", jobs)

    def test_numbered_name_skips_used_names(self) -> None:
        # フォルダ「2」の slug と、連番の 2 がぶつからない
        jobs = jobs_section(render_ci([Target("node", "npm", "2", {}), Target("node", "npm", "日本語", {})], "main"))
        self.assertIn("\n  node-2:\n", jobs)
        self.assertIn("\n  node-3:\n", jobs)
        jobs = jobs_section(render_ci([Target("node", "npm", "日本語", {}), Target("node", "npm", "1", {})], "main"))
        self.assertIn("\n  node-1:\n", jobs)
        self.assertIn("\n  node-2:\n", jobs)

    def test_four_dirs_become_matrix(self) -> None:
        targets = [
            Target("python", "pip", f"gen_apps/app_{n}", {"python-version": v})
            for n, v in ((1, "3.8"), (2, "3.9"), (3, "3.10"), (4, "3.11"))
        ]
        text = render_ci(targets, "main")
        jobs = jobs_section(text)
        self.assertEqual(jobs.count(USES.format("python")), 1)
        self.assertIn("\n  python:\n", jobs)
        self.assertIn("      fail-fast: false\n", jobs)
        self.assertEqual(jobs.count("          - directory: "), 4)
        for n, v in ((1, "3.8"), (2, "3.9"), (3, "3.10"), (4, "3.11")):
            self.assertIn(f'          - directory: "gen_apps/app_{n}"\n            python-version: "{v}"\n', jobs)
        self.assertIn("      working-directory: ${{ matrix.directory }}\n", jobs)
        self.assertIn("      python-version: ${{ matrix.python-version }}\n", jobs)

    def test_jobs_are_ordered_by_tool(self) -> None:
        text = render_ci([Target("docker", "docker", ".", {"dockerfile": "Dockerfile"}), Target("node", "npm", ".", {})], "main")
        jobs = jobs_section(text)
        self.assertLess(jobs.index("\n  node:\n"), jobs.index("\n  docker:\n"))

    def test_default_branch_with_slash(self) -> None:
        text = render_ci([Target("node", "npm", ".", {})], "feature/factory")
        self.assertIn('    branches: ["feature/factory"]\n', text)


class RenderDependabotTest(unittest.TestCase):
    def test_dependabot_ecosystems(self) -> None:
        text = render_dependabot([
            Target("node", "pnpm", "web", {}),
            Target("python", "pipenv", "api", {}),
            Target("ruby", "ruby", ".", {}),
            Target("docker", "docker", "api", {"dockerfile": "Dockerfile"}),
        ])
        for ecosystem in ("npm", "pip", "bundler", "github-actions"):
            self.assertIn(f'  - package-ecosystem: "{ecosystem}"\n', text)
        self.assertNotIn("docker", text)
        self.assertIn("version: 2\n", text)
        self.assertEqual(text.count("      interval: monthly\n"), 4)
        self.assertEqual(text.count("      default-days: 7\n"), 4)
        self.assertIn('      npm:\n        patterns: ["*"]\n', text)

    def test_one_entry_per_ecosystem(self) -> None:
        text = render_dependabot([
            Target("node", "npm", ".", {}),
            Target("node", "pnpm", "web", {}),
            Target("python", "uv", "api", {}),
            Target("python", "pip", "tools", {}),
        ])
        self.assertEqual(text.count('package-ecosystem: "npm"'), 1)
        self.assertIn('    directories:\n      - "/"\n      - "/web"\n', text)
        self.assertIn('package-ecosystem: "uv"', text)
        self.assertIn('package-ecosystem: "pip"', text)

    def test_github_actions_always(self) -> None:
        text = render_dependabot([Target("docker", "docker", ".", {"dockerfile": "Dockerfile"})])
        self.assertIn('  - package-ecosystem: "github-actions"\n    directories:\n      - "/"\n', text)

    def test_dependabot_directories_quoted(self) -> None:
        text = render_dependabot([Target("node", "npm", "日本語 フォルダ", {})])
        self.assertIn('      - "/日本語 フォルダ"\n', text)


class RequiredChecksTest(unittest.TestCase):
    def test_required_checks(self) -> None:
        targets = [Target("node", "npm", "web", {}), Target("node", "npm", "api", {}), Target("go", "go", ".", {})]
        # 道具の順（node が go より前）、同じ道具の中は渡された順
        self.assertEqual(required_checks(targets), ["node-web / check", "node-api / check", "go / check"])

    def test_matrix_has_no_fixed_check_names(self) -> None:
        targets = [Target("python", "pip", f"app_{n}", {"python-version": "3.12"}) for n in range(4)]
        with self.assertRaises(ValueError):
            required_checks(targets)


if __name__ == "__main__":
    unittest.main()
