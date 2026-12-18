"""new_repo.py（共通の CI で始まる新しいリポジトリを作る）を確かめる。コマンドは実行しない。"""

import contextlib
import io
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from add_ci import Target  # noqa: E402
from new_repo import build_plan, main, parse_tools  # noqa: E402


def command_index(plan, *prefix: str) -> int:
    for index, step in enumerate(plan):
        if tuple(step.args[: len(prefix)]) == prefix:
            return index
    raise AssertionError(f"{prefix} の手順が無い")


class ParseToolsTest(unittest.TestCase):
    def test_parse_tools(self) -> None:
        self.assertEqual(
            parse_tools(["node:web", "python:api"], "3.12"),
            [Target("node", "npm", "web", {}), Target("python", "uv", "api", {"python-version": "3.12"})],
        )

    def test_root_and_other_tools(self) -> None:
        self.assertEqual(
            parse_tools(["go", "docker:api"], None),
            [Target("go", "go", ".", {}), Target("docker", "docker", "api", {"dockerfile": "Dockerfile"})],
        )

    def test_python_requires_version(self) -> None:
        with self.assertRaises(ValueError):
            parse_tools(["python"], None)

    def test_unknown_tool(self) -> None:
        with self.assertRaises(ValueError):
            parse_tools(["yarn"], None)


class BuildPlanTest(unittest.TestCase):
    def setUp(self) -> None:
        self.targets = [Target("node", "npm", ".", {})]
        self.plan = build_plan("yut0takagi", "demo", "public", self.targets, workdir="/work")

    def test_plan_order(self) -> None:
        create = command_index(self.plan, "gh", "repo", "create")
        clone = command_index(self.plan, "gh", "repo", "clone")
        commit = command_index(self.plan, "git", "commit")
        push = command_index(self.plan, "git", "push")
        alerts = command_index(self.plan, "gh", "api", "-X", "PUT")
        ruleset = command_index(self.plan, "gh", "api", "-X", "POST")
        self.assertEqual(sorted([create, clone, commit, push, alerts, ruleset]), [create, clone, commit, push, alerts, ruleset])
        self.assertEqual(self.plan[alerts].args[-1], "repos/yut0takagi/demo/vulnerability-alerts")
        self.assertEqual(self.plan[ruleset].args[4:], ["repos/yut0takagi/demo/rulesets", "--input", "-"])

    def test_plan_visibility_flag(self) -> None:
        create = self.plan[command_index(self.plan, "gh", "repo", "create")]
        self.assertEqual(create.args, ["gh", "repo", "create", "yut0takagi/demo", "--public", "--add-readme"])
        private = build_plan("yut0takagi", "demo", "private", self.targets, workdir="/work")
        self.assertIn("--private", private[command_index(private, "gh", "repo", "create")].args)

    def test_files_are_written_into_the_clone(self) -> None:
        stdins = [step.stdin for step in self.plan if step.cwd == "/work/demo" and step.stdin]
        self.assertTrue(any("node.yml@v1" in text for text in stdins))
        self.assertTrue(any('package-ecosystem: "npm"' in text for text in stdins))
        commit = self.plan[command_index(self.plan, "git", "commit")]
        self.assertEqual(commit.args, ["git", "commit", "-m", "chore: 共通の CI を入れる"])

    def test_ruleset_contexts(self) -> None:
        plan = build_plan("yut0takagi", "demo", "private", [Target("node", "npm", "web", {}), Target("go", "go", "api", {})], workdir="/work")
        body = json.loads(plan[command_index(plan, "gh", "api", "-X", "POST")].stdin)
        self.assertEqual(body["name"], "protect-main")
        self.assertEqual(body["conditions"]["ref_name"]["include"], ["~DEFAULT_BRANCH"])
        rules = {rule["type"]: rule.get("parameters") for rule in body["rules"]}
        self.assertEqual(set(rules), {"deletion", "non_fast_forward", "pull_request", "required_status_checks"})
        self.assertEqual(rules["pull_request"]["required_approving_review_count"], 0)
        self.assertEqual(
            rules["required_status_checks"]["required_status_checks"],
            [{"context": "node / check"}, {"context": "go / check"}],
        )


class CliTest(unittest.TestCase):
    def run_cli(self, *args: str, runner=None) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = main(list(args), runner=runner)
            except SystemExit as exit_:
                code = exit_.code
        return code, out.getvalue(), err.getvalue()

    def test_dry_run_runs_nothing(self) -> None:
        calls = []
        code, out, _ = self.run_cli("demo", "--public", "--tool", "node", "--dry-run", runner=calls.append)
        self.assertEqual(code, 0)
        self.assertEqual(calls, [])
        self.assertIn("gh repo create yut0takagi/demo --public --add-readme", out)
        self.assertIn('"protect-main"', out)

    def test_runs_every_step_in_order(self) -> None:
        calls = []
        code, _, err = self.run_cli("demo", "--private", "--tool", "node", runner=calls.append)
        self.assertEqual(code, 0, err)
        self.assertEqual(calls[0].args[:3], ["gh", "repo", "create"])
        self.assertEqual(calls[-1].args[:4], ["gh", "api", "-X", "POST"])

    def test_stops_at_failed_step(self) -> None:
        calls = []

        def runner(step):
            calls.append(step)
            if step.args[:2] == ["gh", "api"]:
                raise RuntimeError("403")

        code, _, err = self.run_cli("demo", "--private", "--tool", "node", runner=runner)
        self.assertEqual(code, 1)
        self.assertEqual(calls[-1].args[:4], ["gh", "api", "-X", "PUT"])
        self.assertIn("403", err)

    def test_visibility_is_required(self) -> None:
        code, _, _ = self.run_cli("demo", "--tool", "node", "--dry-run")
        self.assertEqual(code, 2)

    def test_python_without_version_exits_2(self) -> None:
        code, _, err = self.run_cli("demo", "--public", "--tool", "python", "--dry-run")
        self.assertEqual(code, 2)
        self.assertIn("--python-version", err)

    def test_matrix_is_refused(self) -> None:
        code, _, err = self.run_cli("demo", "--public", *[f"--tool=node:app{n}" for n in range(4)], "--dry-run")
        self.assertEqual(code, 2)
        self.assertIn("matrix", err)


if __name__ == "__main__":
    unittest.main()
