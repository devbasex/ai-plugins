"""会話ログのオーナーの行から、`--resume` で会話を開くアカウントを決める（#7183）。

Claude Code は会話ログにオーナーの行（`"type":"session-owner"`）を書き、`--resume` のときに**最後の行**のアカウントと組織を
ログインと比べる。どちらかが違えば確認画面で止まる（2.1.358 で実測。途中でオーナーが替わった会話は、最後のオーナーだけが開ける）。
この行は公開の仕様ではないので、読めなければ「分からない」として返し、起動を止めない。

読んだ ID は比べるだけに使い、記録・画面・例外へ出さない。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, NamedTuple, Optional

from ndf.adapters import login_files, transcript

OWNER_TYPE = "session-owner"


class Person(NamedTuple):
    """アカウントと組織の ID。同じ人でも組織が違えば別のオーナーである。"""

    account: str
    org: str

    def __repr__(self) -> str:  # 記録・例外の文へ写っても ID を出さない
        return "Person(...)"


def _person(data: Any) -> Optional[Person]:
    """`accountUuid` と `organizationUuid` の組。どちらかが無い・空・文字でなければ None。"""
    if not isinstance(data, dict):
        return None
    account, org = data.get("accountUuid"), data.get("organizationUuid")
    return Person(account, org) if isinstance(account, str) and isinstance(org, str) and account and org else None


def last_owner(path: Path, size: int) -> Optional[Person]:
    """会話ログ `path` の末尾 `size` バイトにある、最後のオーナーの行の本人。行が無い・最後の行の形が読めなければ None。"""
    for line in reversed(transcript.read_tail(str(path), size).splitlines()):
        if OWNER_TYPE not in line:
            continue
        row = transcript.json_line(line)
        if row is transcript.BROKEN or (isinstance(row, dict) and row.get("type") == OWNER_TYPE):
            return _person(row)
    return None


def logged_in(folder: Path) -> Optional[Person]:
    """設定ファイル `<folder>/.claude.json` のログインの本人。分からなければ None。"""
    return _person(login_files.oauth_account(folder))


def openers(owner: Person, people: Mapping[Optional[str], Optional[Person]]) -> list[Optional[str]]:
    """`people`（起動先の名前 → 本人。None は既定のログイン）のうち、オーナー `owner` と同じ本人の起動先。"""
    return [name for name, person in people.items() if person == owner]
