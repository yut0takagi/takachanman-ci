#!/usr/bin/env python3
"""共通の CI で始まる新しいリポジトリを作る。

リポジトリを作り、ci.yml と dependabot.yml を入れて push し、Dependabot alerts をオンにして、
既定のブランチを守るルールセット（PR 必須・CI 必須）を付ける。gh で GitHub にログインしてから使う。
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal

from add_ci import TOOLS, Target, render_ci, render_dependabot, required_checks

COMMIT_MESSAGE = "chore: 共通の CI を入れる"
# 新しいリポジトリの既定のブランチ（gh repo create --add-readme が作る）
DEFAULT_BRANCH = "main"


@dataclass(frozen=True)
class Step:
    """実行する手順 1 つ。"""

    description: str
    args: list[str]
    stdin: str | None = None
    cwd: str | None = None


def parse_tools(specs: list[str], python_version: str | None) -> list[Target]:
    """--tool の値（node・node:web・python:api の形）を Target にする。"""
    targets = []
    for spec in specs:
        tool, _, directory = spec.partition(":")
        if tool not in TOOLS:
            raise ValueError(f"{tool} は分からない道具。使えるのは {'・'.join(TOOLS)}")
        directory = PurePosixPath(directory or ".").as_posix()
        if tool == "node":
            targets.append(Target("node", "npm", directory, {}))
        elif tool == "python":
            if not python_version:
                raise ValueError("python には --python-version が要る（新しいリポジトリには版を書いたファイルが無いため）")
            targets.append(Target("python", "uv", directory, {"python-version": python_version}))
        elif tool == "docker":
            targets.append(Target("docker", "docker", directory, {"dockerfile": "Dockerfile"}))
        else:
            targets.append(Target(tool, tool, directory, {}))
    return targets


def _write_file(path: str, text: str, cwd: str) -> Step:
    # パスは引数で渡し、中身は標準入力で渡す（シェルの文字列に値を埋め込まない）
    return Step(
        f"{path} を書く",
        ["sh", "-c", 'mkdir -p "$(dirname "$1")" && cat > "$1"', "sh", path],
        stdin=text,
        cwd=cwd,
    )


def _ruleset(checks: list[str]) -> str:
    body = {
        "name": "protect-main",
        "target": "branch",
        "enforcement": "active",
        "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
        "rules": [
            {"type": "deletion"},
            {"type": "non_fast_forward"},
            {
                "type": "pull_request",
                "parameters": {
                    "required_approving_review_count": 0,
                    "dismiss_stale_reviews_on_push": False,
                    "require_code_owner_review": False,
                    "require_last_push_approval": False,
                    "required_review_thread_resolution": False,
                    "allowed_merge_methods": ["merge", "squash", "rebase"],
                },
            },
            {
                "type": "required_status_checks",
                "parameters": {
                    "strict_required_status_checks_policy": False,
                    "do_not_enforce_on_create": False,
                    "required_status_checks": [{"context": check} for check in checks],
                },
            },
        ],
    }
    return json.dumps(body, ensure_ascii=False, indent=2) + "\n"


def build_plan(
    owner: str,
    name: str,
    visibility: Literal["public", "private"],
    targets: list[Target],
    workdir: str = "<一時フォルダ>",
) -> list[Step]:
    """新しいリポジトリを作る手順を、実行する順に返す。matrix のジョブがあると ValueError。"""
    repo = f"{owner}/{name}"
    clone = f"{workdir}/{name}"
    checks = required_checks(targets)
    return [
        Step("リポジトリを作る", ["gh", "repo", "create", repo, f"--{visibility}", "--add-readme"]),
        Step("一時フォルダに clone する", ["gh", "repo", "clone", repo, clone]),
        _write_file(".github/workflows/ci.yml", render_ci(targets, DEFAULT_BRANCH), clone),
        _write_file(".github/dependabot.yml", render_dependabot(targets), clone),
        Step("書いたファイルを commit する", ["git", "add", ".github"], cwd=clone),
        Step("書いたファイルを commit する", ["git", "commit", "-m", COMMIT_MESSAGE], cwd=clone),
        Step("push する", ["git", "push", "origin", "HEAD"], cwd=clone),
        Step("Dependabot alerts をオンにする", ["gh", "api", "-X", "PUT", f"repos/{repo}/vulnerability-alerts"]),
        Step(
            "既定のブランチを守るルールセットを付ける（PR 必須・CI 必須）",
            ["gh", "api", "-X", "POST", f"repos/{repo}/rulesets", "--input", "-"],
            stdin=_ruleset(checks),
        ),
    ]


def run_step(step: Step) -> None:
    subprocess.run(step.args, input=step.stdin, text=True, cwd=step.cwd, check=True)


def _print_plan(plan: list[Step]) -> None:
    for number, step in enumerate(plan, start=1):
        print(f"{number}. {step.description}")
        print(f"   $ {shlex.join(step.args)}")
        if step.cwd:
            print(f"   （{step.cwd} で）")
        if step.stdin:
            print("   標準入力:")
            for line in step.stdin.splitlines():
                print(f"     {line}")


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="共通の CI で始まる新しいリポジトリを作る")
    parser.add_argument("name", help="リポジトリの名前")
    visibility = parser.add_mutually_exclusive_group(required=True)
    visibility.add_argument("--public", dest="visibility", action="store_const", const="public")
    visibility.add_argument("--private", dest="visibility", action="store_const", const="private")
    parser.add_argument("--tool", action="append", required=True, metavar="TOOL[:DIR]",
                        help="使う道具とフォルダ（node・node:web・python:api など。何度でも）")
    parser.add_argument("--python-version", help="python を使うときの版（例 3.12）")
    parser.add_argument("--owner", default="yut0takagi", help="リポジトリの持ち主")
    parser.add_argument("--dry-run", action="store_true", help="実行せずに手順を出す")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None, runner: Callable[[Step], object] | None = None) -> int:
    args = _parse_args(argv)
    runner = runner or run_step
    try:
        targets = parse_tools(args.tool, args.python_version)
        build_plan(args.owner, args.name, args.visibility, targets)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2

    if args.dry_run:
        _print_plan(build_plan(args.owner, args.name, args.visibility, targets))
        return 0

    with tempfile.TemporaryDirectory(prefix="new_repo-") as workdir:
        plan = build_plan(args.owner, args.name, args.visibility, targets, workdir=workdir)
        for number, step in enumerate(plan, start=1):
            print(f"{number}/{len(plan)} {step.description}: {shlex.join(step.args)}", file=sys.stderr)
            try:
                runner(step)
            except Exception as error:  # noqa: BLE001 — どの手順で止まったかを出して終える
                print(f"手順 {number}（{step.description}）で失敗した: {error}", file=sys.stderr)
                print("ここより前の手順は済んでいる。GitHub の状態を確かめてから続きを手で行う", file=sys.stderr)
                return 1
    print(f"できた: https://github.com/{args.owner}/{args.name}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
