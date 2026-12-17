#!/usr/bin/env python3
"""既存のリポジトリに、共通の CI（ci.yml）と dependabot.yml を入れる。

リポジトリの中のフォルダごとに道具（node・python・ruby・go・swift・docker・terraform）を見分け、
takachanman-ci の再利用ワークフローを呼ぶ ci.yml を書く。標準ライブラリだけで動く（Python 3.11 以上）。
"""

from __future__ import annotations

import os
import re
import tomllib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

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


def _python(path: Path, rel: str, files: set[str]) -> Target | str | None:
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
    version = _python_version(path, files)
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


FINDERS: tuple[Finder, ...] = (
    _node,
    _python,
    _ruby,
    _simple("go", "go.mod"),
    _simple("swift", "Package.swift"),
    _simple("docker", "Dockerfile", {"dockerfile": "Dockerfile"}),
    _terraform,
)


def detect(repo_dir: Path, exclude: Sequence[str] = ()) -> list[Target]:
    """リポジトリの中の道具をフォルダごとに見分ける。結果はフォルダ、次に tool の順。

    道具や版が決まらないフォルダが 1 つでもあれば、ほかを返さずに DetectError を投げる。
    """
    repo_dir = Path(repo_dir)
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
        for finder in FINDERS:
            found = finder(path, rel, files)
            if isinstance(found, Target):
                targets.append(found)
            elif isinstance(found, str):
                problems.append(f"{rel}: {found}")
    if problems:
        raise DetectError(sorted(problems))
    return sorted(targets, key=lambda t: (t.directory, t.tool))
