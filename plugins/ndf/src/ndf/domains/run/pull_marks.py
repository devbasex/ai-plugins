"""`ndf run` が出した PR に、リポジトリの設定 `workflow.pull_request` の担当者とラベルを付ける（#7045）。

担当者とラベルの無い PR をチェックが落とすリポジトリで、出した後に人が付け直さずに済むようにする。設定が無ければ何もしない。
どちらかを付けられなくても、理由を知らせて PR の工程は続ける。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Optional

from ndf.adapters import github
from ndf.core import json_pointer
from ndf.domains.backlog import issues_gh

# 設定の位置（宛て先のブランチの `.ndf/project.json`）
SETTING = "/workflow/pull_request"
# 設定のうち、PR の変更の種類ごとのラベル
BY_KIND = "/labels_by_kind"
# 担当者に書く「PR を出した人」（`ndf run` が使う GitHub の token の利用者）
AUTHOR = "@me"
# PR の変更の種類（`answer.schema.json` の `change_kind`）のうち、AI が選ばない PR に使うもの: 即時修正と版上げ
FIX, OTHER = "fix", "other"


def _name_list(setting: Mapping[str, Any], pointer: str) -> list[str]:
    """設定の名前の一覧。無ければ空。文字列をそのまま書いた誤りを、1 文字ずつのラベルにしない。"""
    value = json_pointer.value_of(setting, pointer, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"設定の {SETTING}{pointer} は文字列の一覧で書く")
    return value


def _labels(setting: Mapping[str, Any], kind: Optional[str], say: Callable[[str], None]) -> list[str]:
    """固定のラベルと、変更の種類 `kind` のラベル（重ねない）。"""
    if kind is None and json_pointer.has(setting, BY_KIND):
        say("変更の種類が分からないので、種類ごとのラベルを付けない")
    return list(dict.fromkeys([*_name_list(setting, "/labels"), *_name_list(setting, f"{BY_KIND}/{kind}")]))


def _put_assignees(hub: github.GitHub, pr: int, setting: Mapping[str, Any], say: Callable[[str], None]) -> None:
    wanted = [hub.viewer().login if name == AUTHOR else name for name in _name_list(setting, "/assignees")]
    if "" in wanted:
        say(f"PR #{pr} を出した人の名前を GitHub から読めないので、担当者にできない")
    wanted = [name for name in dict.fromkeys(wanted) if name]
    missing = issues_gh.add_assignees(hub, pr, wanted) if wanted else []
    if missing:
        say(f"PR #{pr} の担当者にできない: {', '.join(missing)}（GitHub が受け付けなかった。リポジトリに書き込める利用者かを確かめる）")


def put_on(
    hub: Callable[[], github.GitHub],
    pr: int,
    project: Callable[[], Mapping[str, Any]],
    kind: Optional[str],
    say: Callable[[str], None],
    verify: bool = False,
) -> None:
    """PR `pr` に、設定 `project()` の担当者とラベルを付ける。`verify` は検証ブランチ宛ての PR で、設定の `verify_branches` が真のときだけ付ける。"""

    def labels() -> None:
        found = _labels(setting, kind, say)
        if found:
            issues_gh.add_labels(hub(), pr, found)

    setting: Mapping[str, Any] = {}
    try:
        setting = json_pointer.value_of(project(), SETTING, {})
        if not setting or (verify and not json_pointer.value_of(setting, "/verify_branches", False)):
            return
    except Exception as exc:  # noqa: BLE001 ファイル: 設定を読めなくても、出した PR の作業は止めずに知らせる
        say(f"PR #{pr} に付ける担当者とラベルの設定を読めない: {exc}")
        return
    for what, call in (("担当者", lambda: _put_assignees(hub(), pr, setting, say)), ("ラベル", labels)):
        try:
            call()
        except Exception as exc:  # noqa: BLE001 外部コマンド: GitHub のどの失敗でも、出した PR の作業は止めずに知らせる
            say(f"PR #{pr} に{what}を付けられない: {exc}")
