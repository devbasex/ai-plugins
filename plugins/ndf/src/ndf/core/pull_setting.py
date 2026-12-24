"""リポジトリの設定 `workflow.pull_request`（`.ndf/project.json`）の読み方と、NDF が作る PR の担当者の決め方（#7045・#7114）。"""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping
from typing import Any

from ndf.adapters.github_create import ME, Assignees
from ndf.core import json_pointer

# 設定の位置（宛て先のブランチの `.ndf/project.json`）
SETTING = "/workflow/pull_request"
ASSIGNEES = "/assignees"
# 設定のファイルの中身を読む関数
Project = Callable[[], Mapping[str, Any]]


def pull_section(project: Project, verify: bool = False) -> Mapping[str, Any]:
    """PR に当てる設定。無ければ空。`verify`（検証ブランチ宛ての PR）には、設定の `verify_branches` が真のときだけ当てる。"""
    found: Mapping[str, Any] = json_pointer.value_of(project(), SETTING, {})
    return {} if verify and not json_pointer.value_of(found, "/verify_branches", False) else found


def setting_names(setting: Mapping[str, Any], pointer: str) -> list[str]:
    """設定の名前の一覧。無ければ空。文字列をそのまま書いた誤りを、1 文字ずつの名前にしない。"""
    value = json_pointer.value_of(setting, pointer, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"設定の {SETTING}{pointer} は文字列の一覧で書く")
    return value


def assignees(project: Project, verify: bool = False) -> Assignees:
    """NDF が作る PR の担当者を返す関数。設定は PR を作った後に読む。"""
    return lambda: _setting_assignees(project, verify)


def _setting_assignees(project: Project, verify: bool) -> list[str]:
    """当てる設定に `assignees` があればそのとおり（空なら付けない）、無いか読めなければ本人。"""
    try:
        setting = pull_section(project, verify)
        return setting_names(setting, ASSIGNEES) if json_pointer.has(setting, ASSIGNEES) else [ME]
    except Exception as exc:  # noqa: BLE001 ファイル: 設定を読めなくても、作った PR の作業は止めずに知らせる
        print(f"PR の担当者の設定を読めないので、本人を担当者にする: {exc}", file=sys.stderr, flush=True)
        return [ME]
