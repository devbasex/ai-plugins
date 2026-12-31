"""`ndf run` が起動する AI の Bash の前の hook（#6374）。テストのコマンドを `ndf test-slot run` に包み、検査の工程と同じスロットで待たせる。

`ndf run` は AI を最小構成（`--setting-sources ""`）で起動するので、プラグインの hook は読まれない。そこで `ndf run` は、この hook だけを
`--settings` で渡す（`settings`）。AI が頼み（`ndf test-slot run`）を忘れても、テストはスロットの下で流れる。

- 設定（`.ndf/project.json` の `test.suites`）で重いと判定したコマンド（`weight.classify`。フォルダーを挙げたテストを含み、`test_slots.scoped` が真なら軽い範囲のテストも）を包む
- 包まずに通した軽いテストは、待たなかった実行として記録に残す（`slots.record_light`。#7784）
- 静的解析（`kind: lint` の suite）は、設定の `lint_slots` があるときだけ包む。テストとは別の本数で数え、断らない（#6714）
- 重いコマンドの前に別のコマンド（`kill` など）が並んでいれば、包まずに断り、分けて打たせる。丸ごと包むと、前のコマンドまでスロットを待つ（#7737）
- 全体テストは、テストを CI に寄せる設定（`test.ci.only`）なら流さずに理由を返す（1 本が長いと、ほかの Issue がすべて待つ）
- スロットの仕組みが壊れている（設定を読めない・`ndf` を打てない・hook が落ちる）ときは包まずに通す（テストと `ndf run` を止めない）
"""

from __future__ import annotations

import json
import os
import shlex
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ndf.testing import declared, limits, scoped, slots, weight
from ndf.values import TOOL_INPUT

EVENT = "PreToolUse"
TOOL = "Bash"
# Claude Code の Bash の時間の上限の最大（ミリ秒）。スロットを待つ間に Bash の上限で止まらないよう、包んだコマンドはこの値で打つ
BASH_TIMEOUT_MS = 600000
WRAPPED = "test-slot run"
CI_ONLY_REASON = (
    "このプロジェクトは全体テストを CI だけで流す（設定の test.ci.only が true）。"
    "全体テストは 1 本が長く、同じマシンのほかの Issue のテストがすべて待つので、手元では流さない。"
    "触ったファイルのテストだけに範囲を絞って打つ"
)
SPLIT_REASON = (
    "重いテストか静的解析の前に、別のコマンド（{before}）が並んでいる。このまま流すと、前のコマンドまでテストのスロットの空きを待って動かない。"
    "前のコマンドと重いコマンドを、別の Bash の呼び出しに分けて打つ（cd・export・変数の代入は、重いコマンドと同じ呼び出しに残してよい）"
)


def settings(ndf_bin: Path) -> dict[str, Any]:
    """`claude --settings` へ渡す設定。Bash の前の hook だけを持ち、包むコマンドは `ndf_bin`（`bin/ndf`）で打つ。"""
    src = Path(__file__).resolve().parents[2]
    code = f"import sys; sys.path.insert(0, {str(src)!r}); from ndf.testing import bash_gate; sys.exit(bash_gate.main({str(ndf_bin)!r}))"
    command = f"{shlex.quote(sys.executable)} -I -c {shlex.quote(code)}"
    return {"hooks": {EVENT: [{"matcher": TOOL, "hooks": [{"type": "command", "command": command}]}]}}


def decide(payload: Mapping[str, Any], ndf_bin: str, environ: Mapping[str, str] | None = None) -> dict[str, Any] | None:
    """hook の出力（包む・断る）。何もしないなら None。"""
    env = os.environ if environ is None else environ
    tool_input = payload.get(TOOL_INPUT)
    if payload.get("tool_name") != TOOL or not isinstance(tool_input, dict):
        return None
    command = tool_input.get("command")
    if not isinstance(command, str) or WRAPPED in command or env.get(slots.HELD_ENV) or not os.access(ndf_bin, os.X_OK):
        return None
    cwd = Path(str(payload.get("cwd") or Path.cwd()))
    try:
        kind, before = _weigh(command, cwd)
    except limits.SlotConfigError:  # noqa: NDF401 利用者の入力: 誤った設定では包まずに流す（スロットが壊れていてもテストを止めない）
        return None
    if kind is None:
        slots.record_light(command, cwd)
        return None
    if kind == weight.WHOLE and scoped.ci_only(declared.test_section(cwd)):
        return _output({"permissionDecision": "deny", "permissionDecisionReason": CI_ONLY_REASON})
    if before:
        return _output({"permissionDecision": "deny", "permissionDecisionReason": SPLIT_REASON.format(before=shlex.join(before[0]))})
    return _output({"permissionDecision": "allow", "updatedInput": _wrapped_input(tool_input, command, ndf_bin)})


def _weigh(command: str, cwd: Path) -> tuple[str | None, list[list[str]]]:
    """`command` の重さの種類（スロットを待たせないなら None）と、重いコマンドの前に並ぶ別のコマンド。設定が誤っていれば `SlotConfigError`。"""
    limits.load_limits(cwd)  # 壊れた設定では `ndf test-slot run` がテストを流さないので、包まない
    suites, scope, scripts = declared.load_suites(cwd), limits.load_scoped(cwd), declared.composer_scripts(cwd)
    folders = declared.folder_check(cwd)

    def kind_of(text: str) -> str | None:
        return weight.classify(text, suites, scoped=scope, scripts=scripts, folders=folders) or limits.lint_kind(text, cwd)

    kind = kind_of(command)
    if kind is None or _is_declared(command, cwd):
        return kind, []
    return kind, weight.commands_before(command, lambda text: bool(kind_of(text)))


def _wrapped_input(tool_input: Mapping[str, Any], command: str, ndf_bin: str) -> dict[str, Any]:
    """`command` を `ndf test-slot run` に包み、時間の上限を延ばした Bash の入力。"""
    wrapped = f"{shlex.quote(ndf_bin)} {WRAPPED} -- {shlex.quote(command)}"
    timeout = tool_input.get("timeout")
    longest = max(timeout, BASH_TIMEOUT_MS) if isinstance(timeout, int) else BASH_TIMEOUT_MS
    return {**tool_input, "command": wrapped, "timeout": longest}


def _is_declared(command: str, cwd: Path) -> bool:
    """設定の suite の `command` そのものか。設定が 1 つのコマンドとして決めたものなので、分けさせない。"""
    suites = [*declared.load_suites(cwd), *declared.load_lint_suites(cwd)]
    return any(command.strip() == str(suite.get("command")).strip() for suite in suites)


def _output(fields: Mapping[str, Any]) -> dict[str, Any]:
    return {"hookSpecificOutput": {"hookEventName": EVENT, **fields}}


def main(ndf_bin: str) -> int:
    """標準入力の payload を読み、包む・断るときだけ標準出力へ JSON を出す。どんな失敗でも Bash を止めない（終了コード 0）。"""
    try:
        decided = decide(json.loads(sys.stdin.read()), ndf_bin)
    except Exception:  # noqa: BLE001, NDF401 外部コマンド: hook の失敗で AI の Bash とテストを止めない（スロットが壊れていても流す）
        return 0
    if decided is not None:
        print(json.dumps(decided, ensure_ascii=False))
    return 0
