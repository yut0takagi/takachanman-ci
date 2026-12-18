"""alert_versions.py（警告を直す版を選び、7 日の決まりを確かめる）を確かめる。ネットワークには出ない。"""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from alert_versions import Alert, check_repo, in_range, main, pick, plan_repo, read_alerts  # noqa: E402

CUTOFF = date(2026, 12, 11)


def T(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def alert(patched, package="lodash"):
    return Alert("npm", package, "package-lock.json", patched)


def raw(package="lodash", ecosystem="npm", manifest="package-lock.json", patched="4.17.21", state="open", vulnerable=None):
    vulnerability = {"first_patched_version": {"identifier": patched} if patched else None}
    if vulnerable is not None:
        vulnerability["vulnerable_version_range"] = vulnerable
    return {
        "state": state,
        "dependency": {"package": {"ecosystem": ecosystem, "name": package}, "manifest_path": manifest},
        "security_vulnerability": vulnerability,
    }


def npm_get(packages: dict[str, dict[str, str]]):
    """名前 → {版: 公開時刻} を npm のレジストリの応答にして返す get。"""

    def get(url: str) -> bytes:
        name = url.removeprefix("https://registry.npmjs.org/").replace("%2F", "/")
        times = packages[name]
        return json.dumps({"versions": {v: {} for v in times}, "time": times}).encode()

    return get


def pypi_get(packages: dict[str, dict[str, str]]):
    """名前 → {版: 公開時刻} を PyPI の応答にして返す get。"""

    def get(url: str) -> bytes:
        name = url.removeprefix("https://pypi.org/pypi/").removesuffix("/json")
        releases = {v: [{"upload_time_iso_8601": t, "yanked": False}] for v, t in packages[name].items()}
        return json.dumps({"releases": releases}).encode()

    return get


def package_lock(deps: dict[str, str]) -> str:
    packages = {"": {"name": "root"}}
    packages.update({f"node_modules/{name}": {"version": version} for name, version in deps.items()})
    return json.dumps({"lockfileVersion": 3, "packages": packages})


RELEASES = {
    "4.17.20": T("2020-01-01T00:00:00Z"),
    "4.17.21": T("2021-02-20T00:00:00Z"),
    "4.17.23": T("2026-12-01T00:00:00Z"),
    "4.18.0": T("2026-12-15T00:00:00Z"),
    "4.18.0-beta.1": T("2026-11-01T00:00:00Z"),
    "5.0.0": T("2026-11-01T00:00:00Z"),
}


class PickTest(unittest.TestCase):
    def test_picks_latest_in_same_major_published_before_cutoff(self) -> None:
        p = pick([alert("4.17.21")], {"4.17.20"}, RELEASES, CUTOFF)
        self.assertEqual((p.target, p.reason, p.published), ("4.17.23", "same-major", date(2026, 12, 1)))

    def test_required_is_the_highest_patched_version(self) -> None:
        p = pick([alert("4.17.21"), alert("4.17.23")], {"4.17.20"}, RELEASES, CUTOFF)
        self.assertEqual(p.required, "4.17.23")

    def test_uses_patched_version_when_it_is_newer_than_cutoff(self) -> None:
        p = pick([alert("4.18.0")], {"4.17.20"}, RELEASES, CUTOFF)
        self.assertEqual((p.target, p.reason), ("4.18.0", "patched-too-new"))

    def test_marks_major_bump(self) -> None:
        p = pick([alert("5.0.0")], {"4.17.20"}, RELEASES, CUTOFF)
        self.assertEqual((p.target, p.reason), ("5.0.0", "major-bump"))

    def test_no_major_bump_when_installed_is_unknown(self) -> None:
        p = pick([alert("5.0.0")], set(), RELEASES, CUTOFF)
        self.assertEqual(p.reason, "same-major")

    def test_unknown_when_patched_version_is_not_in_registry(self) -> None:
        p = pick([alert("4.17.99")], {"4.17.20"}, RELEASES, CUTOFF)
        self.assertEqual((p.target, p.reason), (None, "unknown"))

    def test_never_picks_pre_release(self) -> None:
        p = pick([alert("4.17.21")], {"4.17.20"}, {**RELEASES, "4.17.24-rc.1": T("2026-11-30T00:00:00Z")}, CUTOFF)
        self.assertEqual(p.target, "4.17.23")

    def test_cutoff_is_compared_by_japan_date(self) -> None:
        releases = {
            "1.0.0": T("2020-01-01T00:00:00Z"),
            "1.0.1": T("2026-12-11T14:59:59Z"),  # 12-11 23:59:59 JST: 使える
            "1.0.2": T("2026-12-11T15:00:00Z"),  # 12-12 00:00:00 JST: 使えない
        }
        # 修正版は 1.0.0。1.0.1 を選ぶのは日本時間で比べ、締め日を含めているときだけ
        self.assertEqual(pick([alert("1.0.0")], {"0.9.0"}, releases, CUTOFF).target, "1.0.1")

    def test_pre_release_patched_version_is_used_as_is(self) -> None:
        releases = {"2.0.0-beta.3": T("2026-01-01T00:00:00Z")}
        self.assertEqual(pick([alert("2.0.0-beta.3")], {"1.0.0"}, releases, CUTOFF).target, "2.0.0-beta.3")

    def test_pre_release_patch_moves_to_stable_release_of_same_major(self) -> None:
        # 修正版がプレリリースでも、その後ろの安定版があればそれを選ぶ。メジャーはプレリリースの基準の版で見る
        releases = {
            "2.0.0": T("2020-01-01T00:00:00Z"),
            "3.0.0-rc.1": T("2026-01-01T00:00:00Z"),
            "3.0.0": T("2026-02-01T00:00:00Z"),
            "3.1.0": T("2026-03-01T00:00:00Z"),
        }
        p = pick([alert("3.0.0-rc.1")], {"2.0.0"}, releases, CUTOFF)
        self.assertEqual((p.target, p.reason), ("3.1.0", "major-bump"))

    def test_required_puts_pre_release_below_its_release(self) -> None:
        releases = {"1.5.0-rc.1": T("2026-01-01T00:00:00Z"), "1.5.2": T("2026-02-01T00:00:00Z")}
        p = pick([alert("1.5.0-rc.1"), alert("1.5.2")], {"1.4.0"}, releases, CUTOFF)
        self.assertEqual((p.required, p.target), ("1.5.2", "1.5.2"))


class InRangeTest(unittest.TestCase):
    def test_in_range(self) -> None:
        cases = [
            ("3.1.2", "< 3.1.4", True),
            ("3.1.4", "< 3.1.4", False),
            ("9.0.5", ">= 9.0.0, < 9.0.7", True),
            ("9.0.7", ">= 9.0.0, < 9.0.7", False),
            ("8.9.9", ">= 9.0.0, < 9.0.7", False),
            ("11.0.7", "<= 11.0.7", True),
            ("2.0.0", "> 1.0.0", True),
            ("1.0.0", "= 1.0.0", True),
            ("3.0.0-rc.1", "< 3.0.0", True),
            ("1.0.0", "", False),
            ("1.0.0", "~> 1.0", False),
        ]
        for version, spec, expected in cases:
            with self.subTest(version=version, spec=spec):
                self.assertEqual(in_range(version, spec), expected)


class ReadAlertsTest(unittest.TestCase):
    def test_accepts_paginated_arrays_and_skips_closed(self) -> None:
        text = json.dumps([raw(state="open")]) + "\n" + json.dumps([raw(state="fixed"), raw(package="Foo_Bar", ecosystem="pip", manifest="requirements.txt")])
        self.assertEqual(
            read_alerts(text),
            [Alert("npm", "lodash", "package-lock.json", "4.17.21"), Alert("pip", "foo-bar", "requirements.txt", "4.17.21")],
        )

    def test_alert_without_patch_has_none(self) -> None:
        self.assertIsNone(read_alerts(json.dumps(raw(patched=None)))[0].patched)

    def test_reads_vulnerable_range(self) -> None:
        self.assertEqual(read_alerts(json.dumps(raw(vulnerable=">= 9.0.0, < 9.0.7")))[0].vulnerable_range, ">= 9.0.0, < 9.0.7")

    def test_rejects_values_that_are_not_alerts(self) -> None:
        # gh api のエラー本文を渡したら、警告 0 件として通さずに止める
        with self.assertRaises(ValueError):
            read_alerts(json.dumps({"message": "Not Found", "status": "404"}))


class RepoTestCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)

    def write(self, files: dict[str, str]) -> None:
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

    def commit(self) -> None:
        git = ["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
        if not (self.repo / ".git").exists():
            subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        subprocess.run(git + ["add", "-A"], check=True)
        subprocess.run(git + ["commit", "-q", "--no-verify", "-m", "base"], check=True)


class PlanRepoTest(RepoTestCase):
    def test_rows_per_package_with_installed_versions(self) -> None:
        self.write({"package-lock.json": package_lock({"lodash": "4.17.20"})})
        alerts = [alert("4.17.21"), alert(None), Alert("swift", "github.com/a/b", "Package.resolved", "1.0.0")]
        get = npm_get({"lodash": {v: t.isoformat() for v, t in RELEASES.items()}})
        rows = plan_repo(alerts, self.repo, CUTOFF, get)
        self.assertEqual(
            {(r.package, r.installed, r.target, r.reason) for r in rows},
            {
                ("github.com/a/b", (), None, "unsupported"),
                ("lodash", ("4.17.20",), "4.17.23", "same-major"),
                ("lodash", ("4.17.20",), None, "no-patch"),
            },
        )

    def test_rows_per_installed_version_matching_alert_ranges(self) -> None:
        # 警告は入っている版ごとに分かれる。版ごとに、その版に当たる警告だけで上げる先を選ぶ
        lock = json.dumps({"lockfileVersion": 3, "packages": {
            "": {"name": "root"},
            "node_modules/minimatch": {"version": "3.1.2"},
            "node_modules/glob/node_modules/minimatch": {"version": "9.0.5"},
        }})
        self.write({"package-lock.json": lock})
        alerts = [
            Alert("npm", "minimatch", "package-lock.json", "3.1.4", "< 3.1.4"),
            Alert("npm", "minimatch", "package-lock.json", "9.0.7", ">= 9.0.0, < 9.0.7"),
            Alert("npm", "minimatch", "package-lock.json", "11.0.8", ">= 7.4.0, <= 11.0.7"),
        ]
        times = {v: "2026-01-01T00:00:00Z" for v in ("3.1.2", "3.1.4", "3.1.5", "9.0.5", "9.0.7", "11.0.8", "11.0.12")}
        rows = plan_repo(alerts, self.repo, CUTOFF, npm_get({"minimatch": times}))
        self.assertEqual(
            {(r.installed, r.required, r.target, r.reason) for r in rows},
            {(("3.1.2",), "3.1.4", "3.1.5", "same-major"), (("9.0.5",), "11.0.8", "11.0.12", "major-bump")},
        )

    def test_reads_lock_next_to_package_json_manifest(self) -> None:
        self.write({"web/package-lock.json": package_lock({"lodash": "4.17.20"})})
        get = npm_get({"lodash": {v: t.isoformat() for v, t in RELEASES.items()}})
        rows = plan_repo([Alert("npm", "lodash", "web/package.json", "5.0.0")], self.repo, CUTOFF, get)
        self.assertEqual((rows[0].installed, rows[0].reason), (("4.17.20",), "major-bump"))


class CheckRepoTest(RepoTestCase):
    TIMES = {
        "lodash": {"4.17.20": "2020-01-01T00:00:00Z", "4.17.23": "2026-12-01T00:00:00Z"},
        "minimist": {"1.2.9": "2026-12-15T00:00:00Z"},
        "left-pad": {"1.0.0": "2020-01-01T00:00:00Z"},
    }

    def setUp(self) -> None:
        super().setUp()
        self.write({"package-lock.json": package_lock({"lodash": "4.17.20"})})
        self.commit()

    def test_reports_versions_newer_than_cutoff(self) -> None:
        self.write({"package-lock.json": package_lock({"lodash": "4.17.23", "minimist": "1.2.9"})})
        got = check_repo(self.repo, "HEAD", [], CUTOFF, npm_get(self.TIMES))
        self.assertEqual([(v.package, v.version, v.reason) for v in got], [("minimist", "1.2.9", "too-new")])

    def test_allows_patched_version_newer_than_cutoff(self) -> None:
        self.write({"package-lock.json": package_lock({"lodash": "4.17.23", "minimist": "1.2.9"})})
        alerts = [Alert("npm", "minimist", "package-lock.json", "1.2.9")]
        self.assertEqual(check_repo(self.repo, "HEAD", alerts, CUTOFF, npm_get(self.TIMES)), [])

    def test_reports_unknown_and_unsupported(self) -> None:
        self.write({"frontend/pnpm-lock.yaml": "lockfileVersion: '9.0'\n"})
        self.commit()
        self.write(
            {
                "package-lock.json": package_lock({"lodash": "4.17.20", "left-pad": "9.9.9"}),
                "frontend/pnpm-lock.yaml": "lockfileVersion: '9.0'\n# changed\n",
            }
        )
        got = check_repo(self.repo, "HEAD", [], CUTOFF, npm_get(self.TIMES))
        self.assertEqual(
            sorted((v.path, v.package, v.reason) for v in got),
            [("frontend/pnpm-lock.yaml", "-", "unsupported"), ("package-lock.json", "left-pad", "unknown")],
        )


    def test_reads_paths_with_non_ascii_names(self) -> None:
        # git は日本語のパスを引用符付きで出す。読み飛ばすと違反を見逃して通る
        self.write({"日本語/package-lock.json": package_lock({"lodash": "4.17.20"})})
        self.commit()
        self.write(
            {
                "日本語/package-lock.json": package_lock({"minimist": "1.2.9"}),
                "新しい/package-lock.json": package_lock({"minimist": "1.2.9"}),
            }
        )
        got = check_repo(self.repo, "HEAD", [], CUTOFF, npm_get(self.TIMES))
        self.assertEqual(
            sorted((v.path, v.package, v.reason) for v in got),
            [("新しい/package-lock.json", "minimist", "too-new"), ("日本語/package-lock.json", "minimist", "too-new")],
        )

    def test_reads_new_lock_that_is_not_added(self) -> None:
        self.write({"web/package-lock.json": package_lock({"minimist": "1.2.9"})})
        got = check_repo(self.repo, "HEAD", [], CUTOFF, npm_get(self.TIMES))
        self.assertEqual([(v.path, v.package, v.reason) for v in got], [("web/package-lock.json", "minimist", "too-new")])

    def test_cutoff_boundary_is_end_of_japan_day(self) -> None:
        times = {
            "edge-in": {"1.0.0": "2026-12-11T14:59:59Z"},  # 12-11 23:59:59 JST: 使える
            "edge-out": {"1.0.0": "2026-12-11T15:00:00Z"},  # 12-12 00:00:00 JST: 使えない
        }
        self.write({"package-lock.json": package_lock({"edge-in": "1.0.0", "edge-out": "1.0.0"})})
        got = check_repo(self.repo, "HEAD", [], CUTOFF, npm_get(times))
        self.assertEqual([(v.package, v.reason) for v in got], [("edge-out", "too-new")])

    def test_reports_other_unsupported_locks(self) -> None:
        self.write({"poetry.lock": "# v1\n", "web/npm-shrinkwrap.json": "{}", "bun.lockb": "x"})
        got = check_repo(self.repo, "HEAD", [], CUTOFF, npm_get(self.TIMES))
        self.assertEqual(
            sorted((v.path, v.reason) for v in got),
            [("bun.lockb", "unsupported"), ("poetry.lock", "unsupported"), ("web/npm-shrinkwrap.json", "unsupported")],
        )

    def test_reads_requirements_in_requirements_folder(self) -> None:
        self.write({"requirements/base.txt": "flask==2.0.1\n"})
        self.commit()
        self.write({"requirements/base.txt": "flask==3.1.9\n"})
        get = pypi_get({"flask": {"2.0.1": "2021-05-21T00:00:00Z", "3.1.9": "2026-12-15T00:00:00Z"}})
        got = check_repo(self.repo, "HEAD", [], CUTOFF, get)
        self.assertEqual([(v.path, v.package, v.version, v.reason) for v in got],
                         [("requirements/base.txt", "flask", "3.1.9", "too-new")])

    def test_reports_new_unpinned_requirements(self) -> None:
        # == で固定していない行は版が決まらず、7 日の決まりを確かめられない
        self.write({"requirements.txt": "flask==2.0.1\nnumpy>=1.0\n"})
        self.commit()
        self.write({"requirements.txt": "flask==2.0.1\nnumpy>=1.0\nrequests>=2.0 ; python_version<'3.12'\nidna\n"})
        got = check_repo(self.repo, "HEAD", [], CUTOFF, pypi_get({}))
        self.assertEqual(
            sorted((v.path, v.package, v.version, v.reason) for v in got),
            [("requirements.txt", "idna", "-", "unpinned"), ("requirements.txt", "requests", ">=2.0", "unpinned")],
        )


class CliTest(RepoTestCase):
    TIMES = CheckRepoTest.TIMES

    def setUp(self) -> None:
        super().setUp()
        self.write({"package-lock.json": package_lock({"lodash": "4.17.20"})})
        self.commit()

    def run_main(self, argv: list[str]) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(argv, get=npm_get(self.TIMES))
        return code, out.getvalue()

    def check_args(self) -> list[str]:
        alerts = self.repo / "alerts.json"
        alerts.write_text("[]")
        return ["check", "--alerts", str(alerts), "--repo-dir", str(self.repo), "--base", "HEAD", "--cutoff", "2026-12-11"]

    def test_check_exit_codes(self) -> None:
        args = self.check_args()
        self.assertEqual(self.run_main(args)[0], 0)
        self.write({"package-lock.json": package_lock({"minimist": "1.2.9"})})
        code, out = self.run_main(args)
        self.assertEqual(code, 1)
        self.assertIn("minimist\t1.2.9\t2026-12-15\ttoo-new", out)

    def test_bad_cutoff_is_usage_error(self) -> None:
        args = self.check_args()
        args[-1] = "12/11"
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as cm:
            main(args)
        self.assertEqual(cm.exception.code, 2)

    def test_plan_prints_tsv(self) -> None:
        alerts = self.repo / "alerts.json"
        alerts.write_text(json.dumps([raw(package="lodash", patched="4.17.21")]))
        self.TIMES = {"lodash": {v: t.isoformat() for v, t in RELEASES.items()}}
        code, out = self.run_main(["plan", "--alerts", str(alerts), "--repo-dir", str(self.repo), "--cutoff", "2026-12-11"])
        self.assertEqual(code, 0)
        self.assertEqual(
            out.splitlines(),
            [
                "ecosystem\tmanifest\tpackage\tinstalled\trequired\ttarget\tpublished\treason",
                "npm\tpackage-lock.json\tlodash\t4.17.20\t4.17.21\t4.17.23\t2026-12-01\tsame-major",
            ],
        )


if __name__ == "__main__":
    unittest.main()
