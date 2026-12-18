"""版の比べ方。リリースの版（数字とドットだけ）を数の組にし、プレリリースなどは比べる対象から外す。"""

from __future__ import annotations

import re

_RELEASE = re.compile(r"v?(\d+(?:\.\d+)*)")


def version_key(version: str) -> tuple[int, ...] | None:
    """`1.2.3`・`v1.2.3` を (1, 2, 3) にする。プレリリース・post・build の印があるものは None。"""
    match = _RELEASE.fullmatch(version)
    if match is None:
        return None
    return tuple(int(part) for part in match.group(1).split("."))


def major(version: str) -> int:
    """メジャー番号。リリースの版でなければ ValueError。"""
    key = version_key(version)
    if key is None:
        raise ValueError(f"リリースの版ではない: {version}")
    return key[0]
