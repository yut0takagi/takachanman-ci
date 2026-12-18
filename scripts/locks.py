"""lock と依存ファイルから、入っている依存の版を読む。標準ライブラリだけで動く。"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import PurePosixPath


class UnsupportedLock(Exception):
    """読めない lock（pnpm-lock.yaml・yarn.lock・Package.resolved など）。"""


# 版を読めない lock。check はこれらが変わったら手で確かめる行を出す（go.sum は go.mod と一緒に変わるので含めない）
_UNSUPPORTED = {
    "pnpm-lock.yaml", "yarn.lock", "Package.resolved", "npm-shrinkwrap.json",
    "poetry.lock", "pdm.lock", "bun.lock", "bun.lockb",
}
# requirements.txt・requirements-dev.txt・dev-requirements.txt と、requirements/ の下の .txt
_REQUIREMENTS = re.compile(r".*requirements.*\.txt")
_PINNED = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*==\s*([^\s;#]+)")
_UNPINNED = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*([^;#]*)")
_GEM_SPEC = re.compile(r" {4}(\S+) \(([^)]+)\)")
_GO_REQUIRE = re.compile(r"(\S+)\s+v(\S+)")


def ecosystem_of(path: str) -> str | None:
    """ファイル名から Dependabot のエコシステム名を返す。読めないファイルは None。"""
    pure = PurePosixPath(path)
    name = pure.name
    if name == "package-lock.json":
        return "npm"
    if name in ("uv.lock", "Pipfile.lock") or _REQUIREMENTS.fullmatch(name):
        return "pip"
    if pure.suffix == ".txt" and pure.parent.name == "requirements":
        return "pip"
    if name == "Gemfile.lock":
        return "rubygems"
    if name == "go.mod":
        return "go"
    return None


def is_unsupported_lock(path: str) -> bool:
    return PurePosixPath(path).name in _UNSUPPORTED


def normalize_name(ecosystem: str, name: str) -> str:
    """pip は PEP 503 の形（小文字、`-_.` の続きを `-` 1 つ）にする。ほかはそのまま。"""
    if ecosystem == "pip":
        return re.sub(r"[-_.]+", "-", name).lower()
    return name


def parse_lock(path: str, text: str) -> dict[str, set[str]]:
    """依存名（normalize 済み）→ 入っている版の集合。読めない lock は UnsupportedLock。"""
    name = PurePosixPath(path).name
    if name in _UNSUPPORTED:
        raise UnsupportedLock(path)
    ecosystem = ecosystem_of(path)
    if name == "package-lock.json":
        return _package_lock(json.loads(text))
    if name == "uv.lock":
        packages = tomllib.loads(text).get("package", [])
        return _collect((normalize_name("pip", p["name"]), p["version"]) for p in packages if "version" in p)
    if name == "Pipfile.lock":
        data = json.loads(text)
        return _collect(
            (normalize_name("pip", dep), spec["version"].removeprefix("=="))
            for section in ("default", "develop")
            for dep, spec in data.get(section, {}).items()
            if "version" in spec
        )
    if ecosystem == "pip":
        return _requirements(text)
    if name == "Gemfile.lock":
        return _gemfile_lock(text)
    if name == "go.mod":
        return _go_mod(text)
    raise UnsupportedLock(path)


def _collect(pairs) -> dict[str, set[str]]:
    result: dict[str, set[str]] = {}
    for dep, version in pairs:
        result.setdefault(dep, set()).add(version)
    return result


def _package_lock(data: dict) -> dict[str, set[str]]:
    if "packages" in data:
        pairs = []
        for key, entry in data["packages"].items():
            # node_modules/ を含まない鍵はルートと workspace のフォルダ（手元のパッケージ）
            if "node_modules/" not in key or entry.get("link") or "version" not in entry:
                continue
            # 別名で入れた依存は name に本当の名前がある（Dependabot は本当の名前で警告する）
            pairs.append((entry.get("name") or key.rsplit("node_modules/", 1)[-1], entry["version"]))
        return _collect(pairs)

    # lockfileVersion 1: dependencies を入れ子までたどる
    pairs = []
    stack = [data.get("dependencies", {})]
    while stack:
        for dep, entry in stack.pop().items():
            if "version" in entry:
                pairs.append((dep, entry["version"]))
            stack.append(entry.get("dependencies", {}))
    return _collect(pairs)


def _requirements(text: str) -> dict[str, set[str]]:
    pairs = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(("#", "-")):
            continue
        match = _PINNED.match(line)
        if match:
            pairs.append((normalize_name("pip", match.group(1)), match.group(2)))
    return _collect(pairs)


def unpinned_requirements(path: str, text: str) -> set[tuple[str, str]]:
    """requirements の行のうち == で固定していないもの。(normalize した名前, 版の指定) の集合。
    requirements でないファイルは空。版が決まらないので、7 日の決まりを確かめられない。"""
    if ecosystem_of(path) != "pip" or PurePosixPath(path).name in ("uv.lock", "Pipfile.lock"):
        return set()
    result = set()
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith(("#", "-")) or _PINNED.match(line):
            continue
        match = _UNPINNED.match(line)
        if match:
            result.add((normalize_name("pip", match.group(1)), re.sub(r"\s+", "", match.group(2))))
    return result


def _gemfile_lock(text: str) -> dict[str, set[str]]:
    # GEM・GIT・PATH の各節の specs: の下で、空白 4 つで始まる行が依存（6 つの行はその依存の依存）
    pairs = []
    in_specs = False
    for line in text.splitlines():
        if line.strip() == "specs:":
            in_specs = True
            continue
        if not line.startswith("    "):
            in_specs = False
        match = _GEM_SPEC.fullmatch(line) if in_specs else None
        if match:
            # 1.15.4-x86_64-linux のような、版の後ろの platform を外す
            pairs.append((match.group(1), match.group(2).split("-", 1)[0]))
    return _collect(pairs)


def _go_mod(text: str) -> dict[str, set[str]]:
    pairs = []
    in_block = False
    for raw in text.splitlines():
        line = raw.split("//", 1)[0].strip()
        if line.startswith("require ("):
            in_block = True
            continue
        if in_block and line == ")":
            in_block = False
            continue
        if line.startswith("require "):
            line = line.removeprefix("require ").strip()
        elif not in_block:
            continue
        match = _GO_REQUIRE.fullmatch(line)
        if match:
            pairs.append((match.group(1), match.group(2)))
    return _collect(pairs)
