"""add_ci.py の detect（リポジトリの中の道具を見分ける）を確かめる。"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from add_ci import DetectError, Target, detect  # noqa: E402


class DetectTestCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)

    def make(self, files: dict[str, str]) -> None:
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    def problems(self, **kwargs) -> list[str]:
        with self.assertRaises(DetectError) as ctx:
            detect(self.repo, **kwargs)
        return ctx.exception.problems


class NodeTest(DetectTestCase):
    def test_npm_root(self) -> None:
        self.make({"package.json": "{}", "package-lock.json": "{}"})
        self.assertEqual(detect(self.repo), [Target("node", "npm", ".", {})])

    def test_pnpm(self) -> None:
        self.make({"web/package.json": "{}", "web/pnpm-lock.yaml": ""})
        self.assertEqual(detect(self.repo), [Target("node", "pnpm", "web", {})])

    def test_package_json_without_lock_is_problem(self) -> None:
        self.make({"package.json": "{}"})
        problems = self.problems()
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith(".:"))
        self.assertIn("lock", problems[0])

    def test_yarn_only_is_problem(self) -> None:
        self.make({"package.json": "{}", "yarn.lock": ""})
        problems = self.problems()
        self.assertEqual(len(problems), 1)
        self.assertIn("yarn", problems[0])


class PythonTest(DetectTestCase):
    def test_uv(self) -> None:
        self.make({"pyproject.toml": "", "uv.lock": "", ".python-version": "3.12\n"})
        self.assertEqual(detect(self.repo), [Target("python", "uv", ".", {})])

    def test_pipenv(self) -> None:
        self.make({"Pipfile": "", "Pipfile.lock": "{}", ".python-version": "3.11\n"})
        self.assertEqual(detect(self.repo), [Target("python", "pipenv", ".", {})])

    def test_pipfile_without_lock_is_problem(self) -> None:
        self.make({"Pipfile": '[requires]\npython_version = "3.8"\n'})
        problems = self.problems()
        self.assertEqual(len(problems), 1)
        self.assertIn("Pipfile.lock", problems[0])

    def test_pip_requirements(self) -> None:
        self.make({"requirements.txt": "", ".python-version": "3.12\n"})
        self.assertEqual(detect(self.repo), [Target("python", "pip", ".", {})])

    def test_pyproject_only_is_problem(self) -> None:
        self.make({"pyproject.toml": '[project]\nrequires-python = ">=3.10"\n'})
        problems = self.problems()
        self.assertEqual(len(problems), 1)
        self.assertIn("pyproject.toml", problems[0])

    def test_python_version_from_python_version_file_is_left_to_workflow(self) -> None:
        self.make({"requirements.txt": "", ".python-version": "3.12\n", "runtime.txt": "python-3.9.18\n"})
        self.assertEqual(detect(self.repo)[0].options, {})

    def test_python_version_from_pipfile(self) -> None:
        self.make({"Pipfile": '[requires]\npython_version = "3.8"\n', "Pipfile.lock": "{}"})
        self.assertEqual(detect(self.repo), [Target("python", "pipenv", ".", {"python-version": "3.8"})])

    def test_python_version_from_pipfile_full_version(self) -> None:
        self.make({"Pipfile": '[requires]\npython_full_version = "3.9.7"\n', "Pipfile.lock": "{}"})
        self.assertEqual(detect(self.repo)[0].options, {"python-version": "3.9.7"})

    def test_python_version_from_requires_python(self) -> None:
        self.make({"pyproject.toml": '[project]\nrequires-python = ">=3.10"\n', "uv.lock": ""})
        self.assertEqual(detect(self.repo), [Target("python", "uv", ".", {"python-version": "3.10"})])

    def test_python_version_from_requires_python_with_upper_bound(self) -> None:
        self.make({"pyproject.toml": '[project]\nrequires-python = ">=3.11.4,<4"\n', "uv.lock": ""})
        self.assertEqual(detect(self.repo)[0].options, {"python-version": "3.11"})

    def test_requires_python_without_lower_bound_is_problem(self) -> None:
        self.make({"pyproject.toml": '[project]\nrequires-python = "<3.13"\n', "uv.lock": ""})
        problems = self.problems()
        self.assertEqual(len(problems), 1)
        self.assertIn("Python の版", problems[0])

    def test_python_version_from_runtime_txt(self) -> None:
        self.make({"requirements.txt": "", "runtime.txt": "python-3.9.18\n"})
        self.assertEqual(detect(self.repo), [Target("python", "pip", ".", {"python-version": "3.9"})])

    def test_python_version_unknown_is_problem(self) -> None:
        self.make({"requirements.txt": ""})
        problems = self.problems()
        self.assertEqual(len(problems), 1)
        self.assertTrue(problems[0].startswith(".:"))
        self.assertIn("Python の版", problems[0])


class RubyTest(DetectTestCase):
    def test_ruby_with_ruby_version_file(self) -> None:
        self.make({"Gemfile": 'ruby "3.1.2"\n', "Gemfile.lock": "", ".ruby-version": "3.3.0\n"})
        self.assertEqual(detect(self.repo), [Target("ruby", "ruby", ".", {})])

    def test_ruby_version_from_gemfile(self) -> None:
        self.make({"Gemfile": 'source "https://rubygems.org"\nruby "3.1.2"\n', "Gemfile.lock": ""})
        self.assertEqual(detect(self.repo), [Target("ruby", "ruby", ".", {"ruby-version": "3.1.2"})])

    def test_ruby_version_unknown_is_problem(self) -> None:
        self.make({"Gemfile": 'source "https://rubygems.org"\n', "Gemfile.lock": ""})
        problems = self.problems()
        self.assertEqual(len(problems), 1)
        self.assertIn("Ruby の版", problems[0])

    def test_gemfile_without_lock_is_problem(self) -> None:
        self.make({"Gemfile": 'ruby "3.1.2"\n'})
        problems = self.problems()
        self.assertEqual(len(problems), 1)
        self.assertIn("Gemfile.lock", problems[0])


class OtherToolsTest(DetectTestCase):
    def test_go(self) -> None:
        self.make({"go.mod": "module example.com/x\n\ngo 1.22\n"})
        self.assertEqual(detect(self.repo), [Target("go", "go", ".", {})])

    def test_swift(self) -> None:
        self.make({"Package.swift": ""})
        self.assertEqual(detect(self.repo), [Target("swift", "swift", ".", {})])

    def test_docker_in_subdir(self) -> None:
        self.make({"api/Dockerfile": "FROM busybox\n"})
        self.assertEqual(detect(self.repo), [Target("docker", "docker", "api", {"dockerfile": "Dockerfile"})])

    def test_terraform_dir(self) -> None:
        self.make({"infra/main.tf": "", "infra/variables.tf": ""})
        self.assertEqual(detect(self.repo), [Target("terraform", "terraform", "infra", {})])


class WalkTest(DetectTestCase):
    def test_skips_node_modules_and_venv(self) -> None:
        self.make({
            "package.json": "{}",
            "package-lock.json": "{}",
            "node_modules/left-pad/package.json": "{}",
            ".venv/lib/site/requirements.txt": "",
            "venv/Dockerfile": "",
        })
        self.assertEqual(detect(self.repo), [Target("node", "npm", ".", {})])

    def test_exclude(self) -> None:
        self.make({
            "package.json": "{}",
            "package-lock.json": "{}",
            "legacy/package.json": "{}",
            "legacy/old/requirements.txt": "",
        })
        self.assertEqual(detect(self.repo, exclude=["legacy"]), [Target("node", "npm", ".", {})])

    def test_sorted_by_directory_then_tool(self) -> None:
        self.make({
            "web/package.json": "{}",
            "web/package-lock.json": "{}",
            "api/Dockerfile": "",
            "api/uv.lock": "",
            "api/pyproject.toml": "",
            "api/.python-version": "3.12\n",
        })
        self.assertEqual(
            [(t.directory, t.tool) for t in detect(self.repo)],
            [("api", "docker"), ("api", "python"), ("web", "node")],
        )

    def test_many_dirs(self) -> None:
        versions = {1: "3.8.10", 2: "3.9.18", 3: "3.10.4", 4: "3.11.9"}
        files = {}
        for n, version in versions.items():
            files[f"gen_apps/app_{n}/requirements.txt"] = ""
            files[f"gen_apps/app_{n}/runtime.txt"] = f"python-{version}\n"
        self.make(files)
        self.assertEqual(
            detect(self.repo),
            [
                Target("python", "pip", "gen_apps/app_1", {"python-version": "3.8"}),
                Target("python", "pip", "gen_apps/app_2", {"python-version": "3.9"}),
                Target("python", "pip", "gen_apps/app_3", {"python-version": "3.10"}),
                Target("python", "pip", "gen_apps/app_4", {"python-version": "3.11"}),
            ],
        )

    def test_problems_are_collected_from_all_dirs(self) -> None:
        self.make({"a/package.json": "{}", "b/requirements.txt": "", "c/go.mod": ""})
        problems = self.problems()
        self.assertEqual([p.split(":")[0] for p in problems], ["a", "b"])

    def test_japanese_and_space_dir(self) -> None:
        self.make({"日本語 フォルダ/package.json": "{}", "日本語 フォルダ/package-lock.json": "{}"})
        self.assertEqual(detect(self.repo), [Target("node", "npm", "日本語 フォルダ", {})])


if __name__ == "__main__":
    unittest.main()
