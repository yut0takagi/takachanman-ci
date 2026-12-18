"""registries.py（レジストリから版の公開日を読む）を確かめる。ネットワークには出ず、偽の get を使う。"""

import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from registries import UnsupportedEcosystem, fetch_releases  # noqa: E402


def fake(pages: dict):
    """URL → 応答の辞書を引く get。値が bytes でなければ JSON にする。無い URL は KeyError。"""

    def get(url: str) -> bytes:
        body = pages[url]
        return body if isinstance(body, bytes) else json.dumps(body).encode()

    return get


def utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=timezone.utc)


class FetchReleasesTest(unittest.TestCase):
    def test_npm_scoped_package_and_skips_created_modified(self) -> None:
        body = {
            "time": {
                "created": "2020-01-01T00:00:00.000Z",
                "modified": "2026-01-01T00:00:00.000Z",
                "1.0.0": "2026-01-01T00:00:00.000Z",
            }
        }
        got = fetch_releases("npm", "@scope/name", fake({"https://registry.npmjs.org/@scope%2Fname": body}))
        self.assertEqual(got, {"1.0.0": utc(2026, 1, 1)})

    def test_npm_skips_unpublished_versions(self) -> None:
        # 取り下げた版は time に残るが versions には無い
        body = {
            "versions": {"1.0.0": {}},
            "time": {"1.0.0": "2026-01-01T00:00:00.000Z", "1.0.1": "2026-01-02T00:00:00.000Z"},
        }
        got = fetch_releases("npm", "left-pad", fake({"https://registry.npmjs.org/left-pad": body}))
        self.assertEqual(set(got), {"1.0.0"})

    def test_pip_uses_earliest_file_and_skips_yanked_and_empty(self) -> None:
        body = {
            "releases": {
                "2.0.0": [
                    {"upload_time_iso_8601": "2026-02-01T00:00:00Z", "yanked": False},
                    {"upload_time_iso_8601": "2026-01-31T00:00:00Z", "yanked": False},
                ],
                "2.0.1": [{"upload_time_iso_8601": "2026-03-01T00:00:00Z", "yanked": True}],
                "3.0.0": [],
            }
        }
        got = fetch_releases("pip", "requests", fake({"https://pypi.org/pypi/requests/json": body}))
        self.assertEqual(got, {"2.0.0": utc(2026, 1, 31)})

    def test_rubygems_uses_earliest_platform(self) -> None:
        body = [
            {"number": "1.15.4", "platform": "ruby", "created_at": "2026-02-01T00:00:00.000Z"},
            {"number": "1.15.4", "platform": "x86_64-linux", "created_at": "2026-01-31T00:00:00.000Z"},
        ]
        got = fetch_releases("rubygems", "nokogiri", fake({"https://rubygems.org/api/v1/versions/nokogiri.json": body}))
        self.assertEqual(got, {"1.15.4": utc(2026, 1, 31)})

    def test_go_escapes_uppercase_and_strips_v(self) -> None:
        base = "https://proxy.golang.org/github.com/!burnt!sushi/toml/@v/"
        pages = {
            base + "list": b"v1.3.2\nv1.4.0\n",
            base + "v1.3.2.info": {"Version": "v1.3.2", "Time": "2026-01-01T00:00:00Z"},
            base + "v1.4.0.info": {"Version": "v1.4.0", "Time": "2026-02-01T00:00:00Z"},
        }
        got = fetch_releases("go", "github.com/BurntSushi/toml", fake(pages))
        self.assertEqual(got, {"1.3.2": utc(2026, 1, 1), "1.4.0": utc(2026, 2, 1)})

    def test_unsupported_ecosystem(self) -> None:
        with self.assertRaises(UnsupportedEcosystem):
            fetch_releases("swift", "x", fake({}))


if __name__ == "__main__":
    unittest.main()
