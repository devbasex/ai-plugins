"""GitHub の Issue と PR を作る口（#7114）。NDF が作る Issue と PR は、すべてここを通って担当者が付く。

作った後に担当者を足す。付けられなくても作ったものはそのまま返し、付けられなかったことを標準エラーへ出す。
既にある Issue には、`assign_me` を呼んだときだけ本人を足す（#7115）。
REST で直に作る処理をほかに書くと、`tests/adapters/test_github_create.py` が落ちる。
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ndf.adapters.github import GitHub, text_of

# 担当者に書く「作った人」（使っている GitHub の token の利用者）
ME = "@me"
# 付ける担当者の名前を返す関数。作ったときだけ呼ぶ（設定を読む手間と知らせを、作らないときに出さない）
Assignees = Callable[[], Sequence[str]]


def create_issue(hub: GitHub, title: str, body: str, labels: Sequence[str] = ()) -> dict[str, Any]:
    """Issue を作って本人を担当者に付け、REST の行を返す。"""
    payload = {"title": title, "body": body} | ({"labels": list(labels)} if labels else {})
    made = dict(hub.rest("POST", f"/repos/{hub.repo}/issues", payload))
    _put_assignees(hub, int(made["number"]), lambda: [ME])
    return made


def create_pull(hub: GitHub, head: str, base: str, title: str, body: str, assignees: Assignees) -> dict[str, Any]:
    """PR を作って `assignees` を担当者に付け、REST の行を返す。設定に従う担当者は `core/pull_setting.assignees` が決める。"""
    made = dict(hub.rest("POST", f"/repos/{hub.repo}/pulls", {"head": head, "base": base, "title": title, "body": body}))
    _put_assignees(hub, int(made["number"]), assignees)
    return made


def assign_me(hub: GitHub, number: int) -> None:
    """既にある Issue に本人を担当者として足す（#7115）。付けられなくても止めず、理由を標準エラーへ出す。"""
    _put_assignees(hub, number, lambda: [ME])


def assigned(raw: Mapping[str, Any]) -> list[dict[str, Any]]:
    """REST の Issue の行 `raw` の担当者（`id`・`login`）。"""
    return [{"id": a["id"], "login": text_of(a["login"])} for a in raw["assignees"]]


def _put_assignees(hub: GitHub, number: int, assignees: Assignees) -> None:
    where = f"{hub.repo}#{number}"
    try:
        wanted = list(dict.fromkeys(hub.viewer().login if name == ME else name for name in assignees()))
        if "" in wanted:
            _tell(f"{where} を作った人の名前を GitHub から読めないので、担当者にできない")
        missing = _add(hub, number, [name for name in wanted if name])
        if missing:
            _tell(
                f"{where} の担当者にできない: {', '.join(missing)}（GitHub が受け付けなかった。リポジトリに書き込める利用者かを確かめる）"
            )
    except Exception as exc:  # noqa: BLE001 外部コマンド: GitHub のどの失敗でも、Issue と PR を失わず、流すのも止めずに知らせる
        _tell(f"{where} に担当者を付けられない: {exc}")


def _add(hub: GitHub, number: int, logins: list[str]) -> list[str]:
    """担当者を足し、付かなかった名前を返す（GitHub は、担当者にできない利用者を失敗にせずに無視する）。"""
    if not logins:
        return []
    raw = hub.rest("POST", f"/repos/{hub.repo}/issues/{number}/assignees", {"assignees": logins})
    now = {text_of(a["login"]).lower() for a in raw["assignees"]}
    return [name for name in logins if name.lower() not in now]


def _tell(text: str) -> None:
    print(text, file=sys.stderr, flush=True)
