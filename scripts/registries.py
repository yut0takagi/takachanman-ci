"""レジストリ（npm・PyPI・RubyGems・Go のモジュールプロキシ）から、版ごとの最初の公開時刻を読む。"""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import datetime

Get = Callable[[str], bytes]


class UnsupportedEcosystem(Exception):
    """公開日を読めないエコシステム（swift・github-actions など）。"""


def http_get(url: str) -> bytes:
    """失敗は例外のまま上げる（握りつぶさない）。"""
    request = urllib.request.Request(url, headers={"User-Agent": "takachanman-ci"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def fetch_releases(ecosystem: str, package: str, get: Get) -> dict[str, datetime]:
    """版（先頭の v なし）→ 最初に公開された時刻（UTC）。yank 済み・ファイルの無い版は入れない。"""
    if ecosystem == "npm":
        return _npm(package, get)
    if ecosystem == "pip":
        return _pip(package, get)
    if ecosystem == "rubygems":
        return _rubygems(package, get)
    if ecosystem == "go":
        return _go(package, get)
    raise UnsupportedEcosystem(ecosystem)


def _time(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _earliest(result: dict[str, datetime], version: str, when: datetime) -> None:
    if version not in result or when < result[version]:
        result[version] = when


def _npm(package: str, get: Get) -> dict[str, datetime]:
    # @scope/name の / だけをエスケープする
    data = json.loads(get("https://registry.npmjs.org/" + package.replace("/", "%2F")))
    times = {v: _time(t) for v, t in data.get("time", {}).items() if v not in ("created", "modified")}
    # 取り下げた（unpublish した）版は time に残るが versions には無い
    if "versions" in data:
        times = {v: t for v, t in times.items() if v in data["versions"]}
    return times


def _pip(package: str, get: Get) -> dict[str, datetime]:
    data = json.loads(get(f"https://pypi.org/pypi/{urllib.parse.quote(package)}/json"))
    result: dict[str, datetime] = {}
    for version, files in data.get("releases", {}).items():
        for file in files:
            if not file.get("yanked"):
                _earliest(result, version, _time(file["upload_time_iso_8601"]))
    return result


def _rubygems(package: str, get: Get) -> dict[str, datetime]:
    data = json.loads(get(f"https://rubygems.org/api/v1/versions/{urllib.parse.quote(package)}.json"))
    result: dict[str, datetime] = {}
    for entry in data:
        _earliest(result, entry["number"], _time(entry["created_at"]))
    return result


def _go(module: str, get: Get) -> dict[str, datetime]:
    # モジュールプロキシは大文字を「! + 小文字」で表す
    escaped = re.sub(r"[A-Z]", lambda m: "!" + m.group(0).lower(), module)
    base = f"https://proxy.golang.org/{escaped}/@v/"
    result: dict[str, datetime] = {}
    for line in get(base + "list").decode().split():
        info = json.loads(get(base + line + ".info"))
        result[line.removeprefix("v")] = _time(info["Time"])
    return result
