#!/usr/bin/env python3
"""既存のリポジトリに、共通の CI（ci.yml）と dependabot.yml を入れる。

リポジトリの中のフォルダごとに道具（node・python・ruby・go・swift・docker・terraform）を見分け、
takachanman-ci の再利用ワークフローを呼ぶ ci.yml を書く。標準ライブラリだけで動く（Python 3.11 以上）。
"""

from __future__ import annotations

import argparse
import functools
import json
import os
import re
import subprocess
import sys
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath

# 呼び出す共通リポジトリと、その版
CI_REPO = "yut0takagi/takachanman-ci"
CI_REF = "v1"
# ci.yml のジョブを並べる順
TOOLS = ("node", "python", "ruby", "go", "swift", "docker", "terraform")
# 同じ道具のフォルダがこの数以上なら、ジョブを並べずに matrix の 1 ジョブにする
MATRIX_FROM = 4

# 見ないフォルダ（依存の置き場や build の出力）
SKIP_DIRS = frozenset({
    ".git", "node_modules", ".venv", "venv", "vendor", "dist", "build", "__pycache__", ".terraform",
})


@dataclass(frozen=True)
class Target:
    """CI で検査する 1 つのフォルダと、その道具。"""

    tool: str  # node・python・ruby・go・swift・docker・terraform
    manager: str  # node なら npm・pnpm、python なら uv・pipenv・pip、ほかは tool と同じ
    directory: str  # リポジトリからの相対パス（POSIX、ルートは "."）
    options: dict[str, str] = field(default_factory=dict)  # ワークフローの引数


class DetectError(Exception):
    """道具や版が決まらないフォルダがあった。推測で埋めずに、フォルダと理由を返す。"""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("\n".join(problems))
        self.problems = problems


# 見分け方は、Target か、決まらない理由（str）か、その道具が無い（None）を返す
Finder = Callable[[Path, str, set[str]], "Target | str | None"]


def _node(path: Path, rel: str, files: set[str]) -> Target | str | None:
    if "package.json" not in files:
        return None
    if "package-lock.json" in files:
        return Target("node", "npm", rel, {})
    if "pnpm-lock.yaml" in files:
        return Target("node", "pnpm", rel, {})
    if "yarn.lock" in files:
        return "yarn には対応していない（npm か pnpm の lock を置く）"
    return "package.json はあるが lock が無い（package-lock.json か pnpm-lock.yaml を置く）"


_PYTHON_MARKERS = frozenset({"uv.lock", "Pipfile", "Pipfile.lock", "requirements.txt", "pyproject.toml"})


def _read_toml(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def _lower_bound(spec: str) -> str | None:
    """requires-python の下限を「メジャー.マイナー」で返す（>=3.10 → 3.10）。下限が書かれていなければ None。"""
    for clause in spec.split(","):
        m = re.fullmatch(r"\s*(>=|~=|==)\s*(\d+)\.(\d+)[\d.*]*\s*", clause)
        if m:
            return f"{m.group(2)}.{m.group(3)}"
    return None


def _python_version(path: Path, files: set[str]) -> str | None:
    if "Pipfile" in files:
        requires = _read_toml(path / "Pipfile").get("requires", {})
        for key in ("python_version", "python_full_version"):
            if isinstance(requires.get(key), str) and requires[key].strip():
                return requires[key].strip()
    if "pyproject.toml" in files:
        spec = _read_toml(path / "pyproject.toml").get("project", {}).get("requires-python")
        if isinstance(spec, str) and (version := _lower_bound(spec)):
            return version
    if "runtime.txt" in files:
        m = re.match(r"\s*python-(\d+)\.(\d+)", (path / "runtime.txt").read_text(encoding="utf-8"))
        if m:
            return f"{m.group(1)}.{m.group(2)}"
    return None


def _python(path: Path, rel: str, files: set[str], fallback_version: str | None = None) -> Target | str | None:
    if not files & _PYTHON_MARKERS:
        return None
    # python.yml と同じ順で見分ける
    if "uv.lock" in files:
        manager = "uv"
    elif "Pipfile.lock" in files:
        manager = "pipenv"
    elif "Pipfile" in files:
        return "Pipfile はあるが Pipfile.lock が無い（pipenv lock で作って置く）"
    elif "requirements.txt" in files:
        manager = "pip"
    else:
        return "pyproject.toml はあるが、uv.lock も requirements.txt も無い（lock どおりに入れられない）"
    if ".python-version" in files:
        # ワークフローが .python-version を読む
        return Target("python", manager, rel, {})
    version = _python_version(path, files) or fallback_version
    if version is None:
        return "Python の版が決まらない（.python-version を置くか、--python-version を渡す）"
    return Target("python", manager, rel, {"python-version": version})


def _ruby(path: Path, rel: str, files: set[str]) -> Target | str | None:
    if "Gemfile" not in files and "Gemfile.lock" not in files:
        return None
    if "Gemfile.lock" not in files:
        return "Gemfile はあるが Gemfile.lock が無い（bundle lock で作って置く）"
    if ".ruby-version" in files or ".tool-versions" in files:
        # setup-ruby がこのファイルを読む
        return Target("ruby", "ruby", rel, {})
    if "Gemfile" in files:
        text = (path / "Gemfile").read_text(encoding="utf-8")
        m = re.search(r"""^\s*ruby\s+["'](\d+\.\d+(?:\.\d+)?)["']""", text, re.M)
        if m:
            return Target("ruby", "ruby", rel, {"ruby-version": m.group(1)})
    return "Ruby の版が決まらない（.ruby-version を置くか、Gemfile に ruby \"x.y.z\" を書く）"


def _simple(tool: str, marker: str, options: dict[str, str] | None = None) -> Finder:
    def find(path: Path, rel: str, files: set[str]) -> Target | None:
        return Target(tool, tool, rel, dict(options or {})) if marker in files else None

    return find


def _terraform(path: Path, rel: str, files: set[str]) -> Target | None:
    if any(name.endswith(".tf") for name in files):
        return Target("terraform", "terraform", rel, {})
    return None


def _finders(python_version: str | None) -> tuple[Finder, ...]:
    return (
        _node,
        functools.partial(_python, fallback_version=python_version),
        _ruby,
        _simple("go", "go.mod"),
        _simple("swift", "Package.swift"),
        _simple("docker", "Dockerfile", {"dockerfile": "Dockerfile"}),
        _terraform,
    )


def detect(repo_dir: Path, exclude: Sequence[str] = (), python_version: str | None = None) -> list[Target]:
    """リポジトリの中の道具をフォルダごとに見分ける。結果はフォルダ、次に tool の順。

    道具や版が決まらないフォルダが 1 つでもあれば、ほかを返さずに DetectError を投げる。
    python_version を渡すと、ファイルから版が決まらない Python のフォルダにその版を使う。
    """
    repo_dir = Path(repo_dir)
    finders = _finders(python_version)
    excluded = {PurePosixPath(e).as_posix() for e in exclude}
    targets: list[Target] = []
    problems: list[str] = []
    for current, dirnames, filenames in os.walk(repo_dir):
        path = Path(current)
        rel = path.relative_to(repo_dir).as_posix()
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in SKIP_DIRS and (d if rel == "." else f"{rel}/{d}") not in excluded
        )
        files = set(filenames)
        for finder in finders:
            found = finder(path, rel, files)
            if isinstance(found, Target):
                targets.append(found)
            elif isinstance(found, str):
                problems.append(f"{rel}: {found}")
    if problems:
        raise DetectError(sorted(problems))
    return sorted(targets, key=lambda t: (t.directory, t.tool))


# ---- 書き出し ----


def _q(value: str) -> str:
    """YAML のダブルクオートの文字列にする（/・スペース・日本語を含んでも 1 つの値になる）。"""
    return json.dumps(value, ensure_ascii=False)


@dataclass(frozen=True)
class _Job:
    name: str
    tool: str
    targets: tuple[Target, ...]

    @property
    def matrix(self) -> bool:
        return len(self.targets) >= MATRIX_FROM


def _slug(directory: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", directory.lower()).strip("-")


def _jobs(targets: Sequence[Target]) -> list[_Job]:
    """道具ごとにジョブにまとめる。道具は TOOLS の順、同じ道具の中は渡された順。"""
    jobs: list[_Job] = []
    for tool in TOOLS:
        group = tuple(t for t in targets if t.tool == tool)
        if not group:
            continue
        if len(group) == 1 or len(group) >= MATRIX_FROM:
            jobs.append(_Job(tool, tool, group))
            continue
        used: set[str] = set()
        for position, target in enumerate(group, start=1):
            # 英小文字・数字・ハイフンにならないフォルダ名（日本語など）や、重なる名前は連番にする
            suffix = _slug(target.directory)
            if not suffix or suffix in used:
                number = position
                while str(number) in used:
                    number += 1
                suffix = str(number)
            used.add(suffix)
            jobs.append(_Job(f"{tool}-{suffix}", tool, (target,)))
    return jobs


def _job_lines(job: _Job) -> list[str]:
    uses = f"    uses: {CI_REPO}/.github/workflows/{job.tool}.yml@{CI_REF}"
    if not job.matrix:
        target = job.targets[0]
        with_lines = []
        if target.directory != ".":
            with_lines.append(f"      working-directory: {_q(target.directory)}")
        with_lines += [f"      {key}: {_q(value)}" for key, value in target.options.items()]
        return [f"  {job.name}:", uses] + (["    with:", *with_lines] if with_lines else [])
    keys = sorted({key for t in job.targets for key in t.options})
    lines = [f"  {job.name}:", "    strategy:", "      fail-fast: false", "      matrix:", "        include:"]
    for target in job.targets:
        lines.append(f"          - directory: {_q(target.directory)}")
        lines += [f"            {key}: {_q(target.options[key])}" for key in keys if key in target.options]
    lines += [uses, "    with:", "      working-directory: ${{ matrix.directory }}"]
    lines += [f"      {key}: ${{{{ matrix.{key} }}}}" for key in keys]
    return lines


def render_ci(targets: list[Target], default_branch: str) -> str:
    """共通の再利用ワークフローを呼ぶ .github/workflows/ci.yml を書く。"""
    lines = [
        f"# 共通の CI（{CI_REPO}）を呼ぶ。takachanman-ci の scripts/add_ci.py が書いた",
        "name: ci",
        "",
        "on:",
        "  pull_request:",
        "  push:",
        f"    branches: [{_q(default_branch)}]",
        "  workflow_dispatch:",
        "",
        "permissions:",
        "  contents: read",
        "",
        "# 同じ PR に push し直したら、前の検査を止める。既定のブランチへの push は commit ごとに別のグループにして、",
        "# 続けて push しても間の commit の検査が取り消されないようにする",
        "concurrency:",
        "  group: ci-${{ github.event_name == 'pull_request' && github.ref || github.sha }}",
        "  cancel-in-progress: ${{ github.event_name == 'pull_request' }}",
        "",
        "jobs:",
    ]
    for index, job in enumerate(_jobs(targets)):
        if index:
            lines.append("")
        lines += _job_lines(job)
    return "\n".join(lines) + "\n"


# 道具（と入れ方）から Dependabot のエコシステムへ。docker は入れない
_ECOSYSTEMS = {
    ("node", "npm"): "npm",
    ("node", "pnpm"): "npm",
    ("python", "uv"): "uv",
    ("python", "pipenv"): "pip",
    ("python", "pip"): "pip",
    ("ruby", "ruby"): "bundler",
    ("go", "go"): "gomod",
    ("swift", "swift"): "swift",
    ("terraform", "terraform"): "terraform",
}
_ECOSYSTEM_ORDER = ("npm", "uv", "pip", "bundler", "gomod", "swift", "terraform", "github-actions")


def render_dependabot(targets: list[Target]) -> str:
    """.github/dependabot.yml を書く。月 1 回、エコシステムごとに 1 本の PR にまとめ、公開から 7 日待つ。"""
    directories: dict[str, list[str]] = {"github-actions": ["/"]}
    for target in targets:
        ecosystem = _ECOSYSTEMS.get((target.tool, target.manager))
        if ecosystem is None:
            continue
        path = "/" if target.directory == "." else f"/{target.directory}"
        found = directories.setdefault(ecosystem, [])
        if path not in found:
            found.append(path)
    lines = [
        "# 依存の更新。月 1 回、エコシステムごとに 1 本の PR にまとめ、公開から 7 日たった版だけを出す。",
        "# takachanman-ci の scripts/add_ci.py が書いた",
        "version: 2",
        "updates:",
    ]
    for ecosystem in _ECOSYSTEM_ORDER:
        if ecosystem not in directories:
            continue
        lines += [f"  - package-ecosystem: {_q(ecosystem)}", "    directories:"]
        lines += [f"      - {_q(path)}" for path in directories[ecosystem]]
        lines += [
            "    schedule:",
            "      interval: monthly",
            "    cooldown:",
            "      default-days: 7",
            "    groups:",
            f"      {ecosystem}:",
            '        patterns: ["*"]',
        ]
    return "\n".join(lines) + "\n"


def required_checks(targets: list[Target]) -> list[str]:
    """ルールセットの必須の検査に入れる名前。matrix のジョブがあると名前が決まらないので ValueError。"""
    checks = []
    for job in _jobs(targets):
        if job.matrix:
            raise ValueError(f"{job.name} は matrix のジョブなので、必須の検査の名前が決まらない")
        checks.append(f"{job.name} / check")
    return checks


# ---- CLI ----

CI_PATH = PurePosixPath(".github/workflows/ci.yml")
DEPENDABOT_PATH = PurePosixPath(".github/dependabot.yml")


def _default_branch(repo_dir: Path) -> str | None:
    result = subprocess.run(
        ["git", "-C", str(repo_dir), "symbolic-ref", "--short", "refs/remotes/origin/HEAD"],
        capture_output=True, text=True,
    )
    name = result.stdout.strip()
    if result.returncode != 0 or not name.startswith("origin/"):
        return None
    return name.removeprefix("origin/")


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="リポジトリに共通の CI（ci.yml）と dependabot.yml を入れる")
    parser.add_argument("repo_dir", type=Path, help="リポジトリの作業コピー")
    parser.add_argument("--default-branch", help="既定のブランチ。無ければ origin/HEAD から読む")
    parser.add_argument("--exclude", action="append", default=[], metavar="DIR", help="見ないフォルダ（何度でも）")
    parser.add_argument("--python-version", help="ファイルから版が決まらない Python のフォルダに使う版")
    parser.add_argument("--node-version", help="すべての Node のフォルダに渡す版")
    parser.add_argument("--only", choices=["dependabot"], help="dependabot.yml だけを書く")
    parser.add_argument("--dry-run", action="store_true", help="書かずに標準出力へ出す")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    repo_dir: Path = args.repo_dir
    only_dependabot = args.only == "dependabot"

    # 既存のファイルは上書きしない
    existing = [repo_dir / ".github/dependabot.yml", repo_dir / ".github/dependabot.yaml"]
    if not only_dependabot:
        existing.append(repo_dir / CI_PATH)
    for path in existing:
        if path.exists():
            print(f"{path.relative_to(repo_dir).as_posix()} がすでにある。何も書かずに終わる", file=sys.stderr)
            return 2

    try:
        targets = detect(repo_dir, args.exclude, python_version=args.python_version)
    except DetectError as error:
        print("道具や版が決まらないフォルダがある。直すか、--exclude・--python-version を渡す:", file=sys.stderr)
        for problem in error.problems:
            print(problem, file=sys.stderr)
        return 1
    if not targets and not only_dependabot:
        print("道具が見つからない。CI を入れるフォルダが無い", file=sys.stderr)
        return 1
    if args.node_version:
        targets = [
            replace(t, options={**t.options, "node-version": args.node_version}) if t.tool == "node" else t
            for t in targets
        ]

    files: dict[PurePosixPath, str] = {}
    if not only_dependabot:
        branch = args.default_branch or _default_branch(repo_dir)
        if not branch:
            print("既定のブランチが分からない。--default-branch で渡す", file=sys.stderr)
            return 2
        files[CI_PATH] = render_ci(targets, branch)
    files[DEPENDABOT_PATH] = render_dependabot(targets)

    for rel, text in files.items():
        if args.dry_run:
            print(f"# ==> {rel}")
            print(text, end="")
        else:
            path = repo_dir / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            print(f"書いた: {rel}", file=sys.stderr)

    # 見分けた道具・フォルダ・版（tool, manager, directory, options）
    for t in targets:
        options = ",".join(f"{k}={v}" for k, v in t.options.items()) or "-"
        print(f"{t.tool}\t{t.manager}\t{t.directory}\t{options}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
