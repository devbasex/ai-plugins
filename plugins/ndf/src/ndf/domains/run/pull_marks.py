"""`ndf run` が出した PR に、リポジトリの設定 `workflow.pull_request` のラベルを付ける（#7045）。

ラベルの無い PR をチェックが落とすリポジトリで、出した後に人が付け直さずに済むようにする。設定が無ければ何もしない。
付けられなくても、理由を知らせて PR の工程は続ける。担当者は PR を作るときに付く（`adapters/github_create.py`・`core/pull_setting.py`。#7114）。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Optional

from ndf.adapters import github
from ndf.core import json_pointer, pull_setting
from ndf.domains.backlog import issues_gh

# 設定のうち、PR の変更の種類ごとのラベル
BY_KIND = "/labels_by_kind"
# PR の変更の種類（`answer.schema.json` の `change_kind`）のうち、AI が選ばない PR に使うもの: 即時修正と版上げ
FIX, OTHER = "fix", "other"


def _labels(setting: Mapping[str, Any], kind: Optional[str], say: Callable[[str], None]) -> list[str]:
    """固定のラベルと、変更の種類 `kind` のラベル（重ねない）。"""
    if kind is None and json_pointer.has(setting, BY_KIND):
        say("変更の種類が分からないので、種類ごとのラベルを付けない")
    return list(dict.fromkeys([*pull_setting.setting_names(setting, "/labels"), *pull_setting.setting_names(setting, f"{BY_KIND}/{kind}")]))


def put_on(
    hub: Callable[[], github.GitHub],
    pr: int,
    project: pull_setting.Project,
    kind: Optional[str],
    say: Callable[[str], None],
    verify: bool = False,
) -> None:
    """PR `pr` に、設定 `project()` のラベルを付ける。`verify` は検証ブランチ宛ての PR で、設定の `verify_branches` が真のときだけ付ける。"""
    try:
        setting = pull_setting.pull_section(project, verify)
        found = _labels(setting, kind, say) if setting else []
        if found:
            issues_gh.add_labels(hub(), pr, found)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 設定を読めなくても GitHub が断っても、出した PR の作業は止めずに知らせる
        say(f"PR #{pr} にラベルを付けられない: {exc}")
