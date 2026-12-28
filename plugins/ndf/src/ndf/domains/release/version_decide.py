"""バージョンの計算（純粋な関数）。

バージョンの形は Semantic Versioning 2.0.0（`semver` で読む）で、開発版は基底のバージョンに接尾辞 `-dev.<n>` を付けた形である。

| チャネル | 次のバージョン |
| --- | --- |
| 本番（`production`） | 今のバージョンの基底を、上げる幅（`major`・`minor`・`patch`）で上げたバージョン。今のバージョンが開発版なら、その基底をそのまま出す |
| 開発版（`dev`） | 本番の次のバージョンに `-dev.<n>`。今のバージョンが同じ基底の開発版なら `n` を 1 つ進め、ほかは 1 から始める |

出し済みのバージョン（本番ブランチのバージョンとタグのバージョンのうち大きい方）より大きくない次のバージョンは、出し済みのバージョンを同じ幅で上げたバージョンへ
繰り上げる（`clear_of`。既にある版数で組まない。#2554）。

設定の `release.version_form` が `datetime` なら、上げる幅を使わず、版上げの起点のコミットの時刻（日本時間）を
`YYYY.MM.DD-HHMM` の形にしたバージョンを出す（`datetime_version`。#6422）。この形も `parse` で読み、日付と時刻の順に並ぶ。

リリースブランチ・タグの名前は、設定の書式から `names_decide` が作る。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from typing import NamedTuple, Optional

import semver

# 上げる幅（`semver.Version.next_version` の part の名前の先頭 3 つ）
LEVELS = semver.Version.NAMES[:3]
# チャネル
PRODUCTION, DEV = "production", "dev"
CHANNELS = (PRODUCTION, DEV)
# 開発版の接尾辞の名前（`-dev.<n>`）
DEV_LABEL = "dev"
# タグの名前の末尾のバージョン（前に付く部分はタグの書式によって変わるので見ない）
_VERSION_TAIL = re.compile(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?$")
# バージョンの形（設定の `release.version_form`。無ければ `SEMVER`）
SEMVER, DATETIME = "semver", "datetime"
# 日付と時刻のバージョン（`YYYY.MM.DD-HHMM`。日本時間）
DATETIME_FORM = r"\d{4}\.\d{2}\.\d{2}-\d{4}"
_DATETIME = re.compile(rf"^{DATETIME_FORM}$")
_JST = timezone(timedelta(hours=9))


class VersionError(ValueError):
    """バージョンとして読めない・上げる幅やチャネルが知らない値。"""


class Planned(NamedTuple):
    """1 つのバージョンの単位の版上げの計画。`since` は範囲の起点（その単位の変化を数えた差分の古い側の端のコミット）。"""

    plugin: str
    current: str
    next: str
    since: str


def parse(text: str) -> semver.Version:
    """バージョンを読む。読めなければ `VersionError`。日付と時刻の形は、比べられるよう (年, 月×100+日, 時分) の版数にする。"""
    if is_datetime(text):
        day, clock = text.strip().split("-")
        year, month, date = (int(part) for part in day.split("."))
        return semver.Version(year, month * 100 + date, int(clock))
    try:
        return semver.Version.parse(text.strip())
    except (ValueError, TypeError) as exc:
        raise VersionError(f"バージョンとして読めない: {text!r}（{exc}）") from None


def is_datetime(text: str) -> bool:
    """日付と時刻の形（`YYYY.MM.DD-HHMM`）のバージョンか。"""
    return _DATETIME.match(text.strip()) is not None


def is_version(text: str) -> bool:
    """Semantic Versioning か日付と時刻の形のバージョンか。"""
    return is_datetime(text) or semver.Version.is_valid(text)


def normal(text: str) -> str:
    """読めることを確かめた、正規の形のバージョン。読めなければ `VersionError`。"""
    return text.strip() if is_datetime(text) else str(parse(text))


def datetime_version(committed: str) -> str:
    """コミットの時刻（ISO 8601。`git show --format=%cI`）を日本時間にした、日付と時刻のバージョン。"""
    return datetime.fromisoformat(committed.strip()).astimezone(_JST).strftime("%Y.%m.%d-%H%M")


def base_of(text: str) -> str:
    """接尾辞を除いた基底のバージョン（`1.2.3-dev.4` → `1.2.3`）。日付と時刻の形はそのまま。"""
    if is_datetime(text):
        return text.strip()
    v = parse(text)
    return str(semver.Version(v.major, v.minor, v.patch))


def is_dev(text: str) -> bool:
    """接尾辞のあるバージョン（開発版）か。日付と時刻の形は開発版でない。"""
    return not is_datetime(text) and parse(text).prerelease is not None


def is_stable(text: str) -> bool:
    """stable のバージョン（接尾辞の無い `X.Y.Z`）か。dev の `X.Y.Z-dev.N` も、日付と時刻の形も stable でない（#7451）。"""
    return re.fullmatch(r"\d+\.\d+\.\d+", text) is not None and semver.Version.is_valid(text)


def _dev_number(v: semver.Version) -> int:
    """開発版の番号（`dev.<n>` の n）。開発版でなければ 0。"""
    label, _, number = (v.prerelease if v.prerelease is not None else "").partition(".")
    return int(number) if label == DEV_LABEL and number.isdigit() else 0


def production_next(current: str, level: str) -> str:
    """本番の次のバージョン。今のバージョンが開発版なら、その基底（開発版が先に上げた幅を使う）。"""
    if level not in LEVELS:
        raise VersionError(f"上げる幅は {', '.join(LEVELS)} のどれか（渡された値: {level!r}）")
    v = parse(current)
    if v.prerelease is not None:
        return base_of(current)
    return str(v.next_version(level))


def dev_next(current: str, level: str) -> str:
    """開発版の次のバージョン。今のバージョンが開発版なら基底を保って番号を 1 つ進め、本番のバージョンなら上げた基底の `dev.1`。"""
    v = parse(current)
    if v.prerelease is not None:
        return f"{base_of(current)}-{DEV_LABEL}.{_dev_number(v) + 1}"
    return f"{production_next(current, level)}-{DEV_LABEL}.1"


def next_version(current: str, level: str, channel: str, committed: Optional[str] = None) -> str:
    """チャネルに合わせた次のバージョン。`committed`（日付と時刻の形の設定での、版上げの起点のコミットの時刻）を渡せば、幅にも
    チャネルにもよらず、その時刻のバージョンにする（#6422）。"""
    if committed is not None:
        return datetime_version(committed)
    if channel == PRODUCTION:
        return production_next(current, level)
    if channel == DEV:
        return dev_next(current, level)
    raise VersionError(f"チャネルは {', '.join(CHANNELS)} のどれか（渡された値: {channel!r}）")


def highest(versions: Iterable[str]) -> Optional[str]:
    """バージョンのうち、基底が最も大きいものの基底（無ければ None）。"""
    bases = [base_of(v) for v in versions]
    return max(bases, key=parse) if bases else None


def clear_of(planned: str, shipped: Optional[str], level: str, channel: str) -> str:
    """次のバージョン `planned` を、出し済みのバージョン `shipped` より大きくする（#2554）。

    `planned` の基底が `shipped` より大きければそのまま。大きくなければ、`shipped` を上げる幅で上げたバージョン（開発版の
    チャネルなら、それに `-dev.1`）へ繰り上げる。`shipped` が None（まだ出していない）ならそのまま。日付と時刻の形は幅で
    繰り上げられないので、大きくなければ `VersionError`。
    """
    if shipped is None or parse(base_of(planned)) > parse(base_of(shipped)):
        return planned
    if is_datetime(planned):
        raise VersionError(f"次のバージョン {planned} が出し済みの {shipped} より新しくない（版上げの起点に新しいコミットが必要）")
    raised = production_next(base_of(shipped), level)
    return raised if channel == PRODUCTION else f"{raised}-{DEV_LABEL}.1"


def level_between(before: str, after: str) -> Optional[str]:
    """タグかバージョン `before` から `after` へ上がった幅。どちらかを読めないか日付と時刻の形か、上がっていなければ None。"""
    found = [_VERSION_TAIL.search(name) for name in (before, after)]
    # 日付の形などのタグを除く（`2026.12.23-1130` は Semantic Versioning としても正しいので、日付と時刻の形かも見る。#7098）
    names = [got[0] for got in found if got is not None and semver.Version.is_valid(got[0]) and not is_datetime(got[0])]
    if len(names) != len(found):
        return None
    old, new = map(parse, names)
    return next((level for level in LEVELS if getattr(new, level) != getattr(old, level)), None) if new > old else None
