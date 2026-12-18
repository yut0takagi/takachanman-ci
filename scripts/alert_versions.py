#!/usr/bin/env python3
"""Dependabot の警告を直す版を選び（plan）、上げたあとの lock に 7 日の決まりを破る版が無いかを確かめる（check）。

上げる版の決まり: 警告の修正版以上で、締め日（作業日の 7 日前）までに公開されたもの。修正版と同じメジャーの中で最新を選ぶ。
修正版そのものが締め日より新しいときは修正版を使う。公開日は日本時間の日付で比べる。標準ライブラリだけで動く。
警告は入っている版ごとに分かれるので、plan は入っている版ごとに、その版に当たる警告だけで上げる先を選ぶ。

  gh api --paginate "repos/OWNER/REPO/dependabot/alerts?state=open&per_page=100" > alerts.json
  python3 scripts/alert_versions.py plan --alerts alerts.json --repo-dir . --cutoff 2026-12-11
  python3 scripts/alert_versions.py check --alerts alerts.json --repo-dir . --base <上げる前の commit> --cutoff 2026-12-11
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import urllib.error
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

sys.path.insert(0, str(Path(__file__).resolve().parent))

from locks import (  # noqa: E402
    UnsupportedLock,
    ecosystem_of,
    is_unsupported_lock,
    normalize_name,
    parse_lock,
    unpinned_requirements,
)
from registries import Get, UnsupportedEcosystem, fetch_releases, http_get  # noqa: E402
from versions import version_key  # noqa: E402

JST = timezone(timedelta(hours=9))
_RELEASE_PREFIX = re.compile(r"v?(\d+(?:\.\d+)*)")
_COMPARATOR = re.compile(r"\s*(>=|<=|>|<|=)\s*(\S+)\s*")
# manifest が lock でないとき（package.json・Pipfile など）に、同じフォルダで探す lock
LOCKS_FOR = {"npm": ("package-lock.json",), "pip": ("uv.lock", "Pipfile.lock"), "rubygems": ("Gemfile.lock",), "go": ("go.mod",)}


@dataclass(frozen=True)
class Alert:
    ecosystem: str
    package: str
    manifest: str
    patched: str | None
    vulnerable_range: str = ""  # 警告が当たる版の範囲（">= 9.0.0, < 9.0.7" の形）


@dataclass(frozen=True)
class Pick:
    ecosystem: str
    manifest: str
    package: str
    installed: tuple[str, ...]
    required: str | None
    target: str | None
    published: date | None
    reason: str  # same-major・patched-too-new・major-bump・no-patch・unknown・unsupported


@dataclass(frozen=True)
class Violation:
    path: str
    ecosystem: str
    package: str
    version: str
    published: date | None
    reason: str  # too-new・unknown・unsupported・unpinned


def jst_date(when: datetime) -> date:
    return when.astimezone(JST).date()


def _release(version: str) -> tuple[int, ...] | None:
    """版の頭の数字の部分。3.0.0-rc.1 なら (3, 0, 0)。数字で始まらなければ None。"""
    match = _RELEASE_PREFIX.match(version)
    return tuple(int(part) for part in match.group(1).split(".")) if match else None


def _rank(version: str):
    """比べるための鍵。プレリリースは同じ数字の安定版のすぐ下に置く。末尾の 0 は無視する（1.0 と 1.0.0 は同じ）。"""
    release = _release(version)
    if release is None:
        return None
    while len(release) > 1 and release[-1] == 0:
        release = release[:-1]
    return (release, version_key(version) is not None)


def _sort_key(version: str):
    rank = _rank(version)
    return (rank is None, rank or ((), False), version)


def in_range(version: str, spec: str) -> bool:
    """版が警告の範囲（">= 9.0.0, < 9.0.7" の形）に入るか。読めない範囲や版は False。"""
    have = _rank(version)
    parts = [part for part in spec.split(",") if part.strip()]
    if have is None or not parts:
        return False
    for part in parts:
        match = _COMPARATOR.fullmatch(part)
        other = _rank(match.group(2)) if match else None
        if other is None:
            return False
        operator = match.group(1)
        ok = {">=": have >= other, "<=": have <= other, ">": have > other, "<": have < other, "=": have == other}[operator]
        if not ok:
            return False
    return True


def read_alerts(text: str) -> list[Alert]:
    """JSON の値が並んだテキスト（gh api --paginate の出力）を読む。配列はほどき、open 以外は捨てる。"""
    decoder = json.JSONDecoder()
    values = []
    index = 0
    while index < len(text):
        if text[index].isspace():
            index += 1
            continue
        value, index = decoder.raw_decode(text, index)
        values.extend(value if isinstance(value, list) else [value])
    alerts = []
    for value in values:
        # gh api のエラー本文（{"message": "Not Found"} など）を「警告 0 件」として通さない
        if not isinstance(value, dict) or "dependency" not in value or "state" not in value:
            raise ValueError("Dependabot の警告ではない値がある: " + json.dumps(value, ensure_ascii=False)[:200])
        if value["state"] != "open":
            continue
        dependency = value["dependency"]
        ecosystem = dependency["package"]["ecosystem"]
        vulnerability = value.get("security_vulnerability") or {}
        patched = vulnerability.get("first_patched_version")
        alerts.append(
            Alert(
                ecosystem,
                normalize_name(ecosystem, dependency["package"]["name"]),
                dependency["manifest_path"],
                patched["identifier"] if patched else None,
                vulnerability.get("vulnerable_version_range") or "",
            )
        )
    return alerts


def pick(alerts: list[Alert], installed: set[str], releases: dict[str, datetime], cutoff: date) -> Pick:
    """同じ依存の警告をまとめて、上げる先の版を選ぶ。"""
    first = alerts[0]
    base = dict(ecosystem=first.ecosystem, manifest=first.manifest, package=first.package,
                installed=tuple(sorted(installed, key=_sort_key)))
    patched = [a.patched for a in alerts if a.patched]
    if not patched:
        return Pick(**base, required=None, target=None, published=None, reason="no-patch")
    required = max(patched, key=_sort_key)
    # 修正版がプレリリースでも、同じ数字の安定版とその後ろは直っている。メジャーも数字の部分で見る
    floor = _rank(required)
    required_major = _release(required)[0] if floor else None

    candidates = []
    if floor is not None:
        for version, when in releases.items():
            if version_key(version) is None:
                continue
            if _release(version)[0] == required_major and _rank(version) >= floor and jst_date(when) <= cutoff:
                candidates.append(version)
    if candidates:
        target, reason = max(candidates, key=_sort_key), "same-major"
    elif required in releases:
        target = required
        reason = "patched-too-new" if jst_date(releases[required]) > cutoff else "same-major"
    else:
        return Pick(**base, required=required, target=None, published=None, reason="unknown")

    if floor is not None:
        vulnerable = [v for v in installed if _rank(v) is not None and _rank(v) < floor]
        if vulnerable and all(_release(v)[0] < required_major for v in vulnerable):
            reason = "major-bump"
    return Pick(**base, required=required, target=target, published=jst_date(releases[target]), reason=reason)


def _releases(ecosystem: str, package: str, get: Get, cache: dict) -> dict[str, datetime] | None:
    """公開日の一覧。読めないエコシステムは None、レジストリに無い依存は空。同じ依存は 1 回だけ引く。"""
    key = (ecosystem, package)
    if key not in cache:
        try:
            cache[key] = fetch_releases(ecosystem, package, get)
        except UnsupportedEcosystem:
            cache[key] = None
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
            cache[key] = {}
    return cache[key]


def _installed(repo_dir: Path, ecosystem: str, manifest: str) -> dict[str, set[str]]:
    path = PurePosixPath(manifest)
    names = [path.name] if ecosystem_of(manifest) == ecosystem else list(LOCKS_FOR.get(ecosystem, ()))
    for name in names:
        lock = path.parent / name
        file = repo_dir / lock
        if file.is_file():
            try:
                return parse_lock(str(lock), file.read_text(encoding="utf-8"))
            except UnsupportedLock:
                return {}
    return {}


def _split_by_installed(alerts: list[Alert], installed: set[str]) -> list[tuple[set[str], list[Alert]]]:
    """入っている版ごとに当たる警告を集める。当たる警告が同じ版は 1 行にまとめる。
    どの版にも当たらない警告（範囲が無い・読めない）は、入っている版すべてと 1 行にする。"""
    rows: dict[tuple[int, ...], set[str]] = {}
    for version in installed:
        hits = tuple(i for i, a in enumerate(alerts) if in_range(version, a.vulnerable_range))
        if hits:
            rows.setdefault(hits, set()).add(version)
    used = {i for hits in rows for i in hits}
    result = [(versions, [alerts[i] for i in hits]) for hits, versions in rows.items()]
    rest = [a for i, a in enumerate(alerts) if i not in used]
    if rest:
        result.append((set(installed), rest))
    return sorted(result, key=lambda row: sorted(_sort_key(v) for v in row[0]))


def plan_repo(alerts: list[Alert], repo_dir: Path, cutoff: date, get: Get) -> list[Pick]:
    """(ecosystem, manifest, package) ごとに、入っている版ごとに上げる先を選ぶ。修正版の無い警告は別の行にする。"""
    groups: dict[tuple, list[Alert]] = {}
    for a in alerts:
        groups.setdefault((a.manifest, a.ecosystem, a.package, a.patched is None), []).append(a)
    cache: dict = {}
    picks = []
    for (manifest, ecosystem, package, no_patch), group in sorted(groups.items()):
        installed = _installed(repo_dir, ecosystem, manifest).get(package, set())
        if no_patch:
            picks.append(pick(group, installed, {}, cutoff))
            continue
        releases = _releases(ecosystem, package, get, cache)
        if releases is None:
            picks.append(Pick(ecosystem, manifest, package, tuple(sorted(installed, key=_sort_key)),
                              max((a.patched for a in group), key=_sort_key), None, None, "unsupported"))
            continue
        for versions, members in _split_by_installed(group, installed):
            picks.append(pick(members, versions, releases, cutoff))
    return picks


def _git(repo_dir: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo_dir), *args], capture_output=True, encoding="utf-8")


def _changed_paths(repo_dir: Path, base_ref: str) -> list[str]:
    """base_ref から変わったファイルと、まだ add していないファイル。
    -z で \\0 区切りにする（日本語や引用符を含むパスを git が引用符付きで出すのを避ける）。"""
    paths: set[str] = set()
    for args in (("diff", "--name-only", "-z", base_ref), ("ls-files", "--others", "--exclude-standard", "-z")):
        result = _git(repo_dir, *args)
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip())
        paths.update(result.stdout.split("\0"))
    return sorted(paths - {""})


def check_repo(repo_dir: Path, base_ref: str, alerts: list[Alert], cutoff: date, get: Get) -> list[Violation]:
    """base_ref から変わった lock のうち、新しく入った版が締め日より新しい（修正版を除く）か、確かめられないものを返す。
    requirements の == で固定していない行が増えたら unpinned、読めない lock が変わったら unsupported にする。"""
    changed = _changed_paths(repo_dir, base_ref)
    allowed = {(a.ecosystem, a.package, a.patched) for a in alerts if a.patched}
    cache: dict = {}
    violations = []
    for path in changed:
        file = repo_dir / path
        if not file.is_file():
            continue
        if is_unsupported_lock(path):
            violations.append(Violation(path, "-", "-", "-", None, "unsupported"))
            continue
        ecosystem = ecosystem_of(path)
        if ecosystem is None:
            continue
        text = file.read_text(encoding="utf-8")
        shown = _git(repo_dir, "show", f"{base_ref}:{path}")
        base_text = shown.stdout if shown.returncode == 0 else ""
        head = parse_lock(path, text)
        base = parse_lock(path, base_text) if base_text else {}
        for package, spec in sorted(unpinned_requirements(path, text) - unpinned_requirements(path, base_text)):
            violations.append(Violation(path, ecosystem, package, spec or "-", None, "unpinned"))
        for package in sorted(head):
            for version in sorted(head[package] - base.get(package, set()), key=_sort_key):
                releases = _releases(ecosystem, package, get, cache) or {}
                if version_key(version) is None or version not in releases:
                    violations.append(Violation(path, ecosystem, package, version, None, "unknown"))
                    continue
                published = jst_date(releases[version])
                if published > cutoff and (ecosystem, package, version) not in allowed:
                    violations.append(Violation(path, ecosystem, package, version, published, "too-new"))
    return violations


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="警告を直す版を選び、7 日の決まりを確かめる")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (("plan", "警告ごとに上げる先の版を TSV で出す"), ("check", "上げたあとの lock を確かめる")):
        sub = commands.add_parser(name, help=help_text)
        sub.add_argument("--alerts", type=Path, required=True, help="gh api で読んだ警告（JSON）")
        sub.add_argument("--repo-dir", type=Path, required=True, help="リポジトリの作業コピー")
        sub.add_argument("--cutoff", type=date.fromisoformat, required=True, help="締め日（作業日の 7 日前、YYYY-MM-DD）")
        if name == "check":
            sub.add_argument("--base", required=True, help="依存を上げる前の commit")
    return parser


def _cell(value) -> str:
    if value is None or value == ():
        return "-"
    if isinstance(value, tuple):
        return ",".join(value)
    return str(value)


def main(argv: Sequence[str] | None = None, get: Get = http_get) -> int:
    args = _parser().parse_args(argv)
    alerts = read_alerts(args.alerts.read_text(encoding="utf-8"))
    if args.command == "plan":
        print("ecosystem\tmanifest\tpackage\tinstalled\trequired\ttarget\tpublished\treason")
        for p in plan_repo(alerts, args.repo_dir, args.cutoff, get):
            print("\t".join(_cell(v) for v in (p.ecosystem, p.manifest, p.package, p.installed,
                                                p.required, p.target, p.published, p.reason)))
        return 0
    violations = check_repo(args.repo_dir, args.base, alerts, args.cutoff, get)
    if violations:
        print("path\tecosystem\tpackage\tversion\tpublished\treason")
        for v in violations:
            print("\t".join(_cell(x) for x in (v.path, v.ecosystem, v.package, v.version, v.published, v.reason)))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
