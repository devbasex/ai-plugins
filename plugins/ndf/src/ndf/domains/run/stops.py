"""`ndf run` の止まりの記録: 停止理由を、文とは別に種類の値で Issue ごとに残す（#5875）。

`--detach` では、ログインが無くてどの Issue も始めずに止まると Issue の記録（`record`）がまだ無く、tmux のサーバーも閉じるので、
理由を後から読む所が残らない。そこで記録の保存先の `stops/<Issue の番号>.json` に、種類（`kind`）・理由の文（`detail`）・
種類ごとの値を残し、`ndf run --status` が別のプロセスから読む。呼び手は文でなく種類で次にすることを決める。

| 種類 | 意味 | 添える値 |
| --- | --- | --- |
| `login_missing` | claude がログインしていない・見ている設定のディレクトリが違う | `config_dir` |
| `usage_limit` | アカウントが利用上限に当たり、替え先が無い | `resets_at`（分からなければ null） |
| `input_wait` | 工程が端末の入力を待っている | `attach` |
| `relaunch_limit` | `--detach` の繰り返しが、起動し直しの回数の上限に達して諦めた | `limit`・`exit_code` |
| `check_missing` | CI の実行がすべて終わっても、必須のチェックが現れない | `checks` |
| `ndf_fault` | NDF のコードの誤り（`CODE_ERRORS` の例外）で工程が落ちた | `error`・`where` |
| `foreign_child` | 前の回の子の記録がほかのマシンのもので、止めたかを確かめられないので始めなかった（#6184） | `host` |
| `no_change` | AI が差分を作らずに終わった。作るものが残っていないかを `ndf supervisor` が判断する前で、人の対処が必要な失敗と違う（#6392） | なし |
| `emergency_stop` | 工程の境目を待たずに、プロセスごと止めた（緊急停止。#6425）。もう一度実行すると、止めた工程の頭からやり直す | `step`・`by` |
| `process_ended` | `ndf run` のプロセスが、工程の途中で例外かシグナルを受けて終わった。記録は `running` のまま残り、`--status` は `lost` の行に理由を出す（#6983） | `cause` |
| `outage` | Issue の管理先か AI の API に接続できず、待って続ける所の外で止まった（#7642）。人の対処は不要で、`ndf supervisor` が、接続が戻ったら続きから流す | `place`（`tracker` か `ai`） |
| `issue_approval` | Issue の題と本文に承認の無い内容があるか、管理先を読めないので、AI へ渡さず、マージもせずに止まった（#7595）。取り入れたコメントを書いた人がメンバーの一覧から外れたとき、取り入れた文のある Issue の変更が守りのファイルに触れているときも同じ（#7683）。本人が回答した後にもう一度実行すると、止まった工程から続く | `step`（着手の前なら `claim`）・`is_content`（題と本文のために止まったか。真なら、題と本文が流してよい内容に戻っても続く。#7597） |

`relaunch_limit` は tmux の中のシェルの繰り返し（`detach.LOOP`）が同じ形で書く。同じ番号で `ndf run` を始め直すと消す。
"""

from __future__ import annotations

import traceback
from pathlib import Path
from typing import Any, Optional, Sequence

from ndf.adapters import claude
from ndf.core.json_files import read_json, write_json
from ndf.domains.run import record

FOLDER = "stops"
# 利用上限は、AI の起動の失敗（`claude.Failure`）と同じ値
USAGE_LIMIT = claude.Failure.USAGE_LIMIT.value
LOGIN_MISSING, INPUT_WAIT, RELAUNCH_LIMIT, CHECK_MISSING = "login_missing", "input_wait", "relaunch_limit", "check_missing"
NDF_FAULT, FOREIGN_CHILD, NO_CHANGE_KIND, EMERGENCY = "ndf_fault", "foreign_child", "no_change", "emergency_stop"
ENDED = "process_ended"
OUTAGE = "outage"
ISSUE_APPROVAL = "issue_approval"
# `ISSUE_APPROVAL` の記録の、題と本文のために止まったかの項目
OF_CONTENT = "is_content"
KINDS = (
    *(LOGIN_MISSING, USAGE_LIMIT, INPUT_WAIT, RELAUNCH_LIMIT, CHECK_MISSING, NDF_FAULT, FOREIGN_CHILD, NO_CHANGE_KIND, EMERGENCY, ENDED),
    OUTAGE,
    ISSUE_APPROVAL,
)
# AI が差分を作らずに終わった止まりの理由。原因は Issue ごとに違う（本文が足りない・もう直っているなど）ので、`ndf supervisor` は同じ失敗として数えない（#6292）
NO_CHANGE = "AI が何も変えなかった"
# コードの誤りでだけ起きる例外の型。外の失敗（`OSError`・`ValueError`・GitHub・git の例外など）と、これらを継いだ別の型は入れない（#6075）
CODE_ERRORS = (TypeError, AttributeError, NameError, UnboundLocalError, KeyError, IndexError, AssertionError, NotImplementedError)


def login_note(config_dir: Path) -> dict[str, Any]:
    return {"kind": LOGIN_MISSING, "config_dir": str(config_dir)}


def limit_note(resets_at: Optional[str]) -> dict[str, Any]:
    return {"kind": USAGE_LIMIT, "resets_at": resets_at}


def input_note(attach: str) -> dict[str, Any]:
    return {"kind": INPUT_WAIT, "attach": attach}


def missing_note(checks: Sequence[str]) -> dict[str, Any]:
    return {"kind": CHECK_MISSING, "checks": list(checks)}


def foreign_child_note(host: str) -> dict[str, Any]:
    return {"kind": FOREIGN_CHILD, "host": host}


def no_change_note() -> dict[str, Any]:
    return {"kind": NO_CHANGE_KIND}


def emergency_note(step: Optional[str], by: dict[str, Any]) -> dict[str, Any]:
    return {"kind": EMERGENCY, "step": step, "by": by}


def ended_note(cause: str) -> dict[str, Any]:
    return {"kind": ENDED, "cause": cause}


def outage_note(place: str) -> dict[str, Any]:
    return {"kind": OUTAGE, "place": place}


def approval_note(step: str, is_content: bool = False) -> dict[str, Any]:
    """`is_content` は、題と本文のために止まったか（コメントか守りのファイルの承認を待つ止まりと分ける。#7597）。"""
    return {"kind": ISSUE_APPROVAL, "step": step, OF_CONTENT: is_content}


def fault_note(exc: BaseException) -> Optional[dict[str, Any]]:
    """`exc` が NDF のコードの誤り（`CODE_ERRORS`）なら、例外の型と、例外に最も近い NDF の関数。ほかの失敗なら None（#6075）。"""
    if type(exc) not in CODE_ERRORS:
        return None
    near = _nearest(exc)
    return None if near is None else {"kind": NDF_FAULT, "error": type(exc).__name__, "where": near[0]}


def _nearest(exc: BaseException) -> Optional[tuple[str, int]]:
    """`exc` に最も近い NDF の関数（モジュールつきの名前）と行。NDF の関数を通っていなければ None。"""
    frames = [(str(f.f_globals.get("__name__")), f.f_code.co_name, line) for f, line in traceback.walk_tb(exc.__traceback__)]
    return next(((f"{module}.{name}", line) for module, name, line in reversed(frames) if module.startswith("ndf.")), None)


def raised_at(exc: BaseException) -> Optional[str]:
    """`exc` の元の例外（`raise … from` をたどった先）の型と、それに最も近い NDF の関数と行。どの型の例外でも返す（#7647）。

    例外の文は、パス・個人の情報・秘密の値を含みうるので入れない。NDF の関数を通っていなければ None。"""
    found, at = None, exc
    seen: set[int] = set()
    while at is not None and id(at) not in seen:  # 上げ直した例外は、原因が輪になることがある
        seen.add(id(at))
        near = _nearest(at)
        if near is not None:
            found = f"{type(at).__name__} {near[0]}:{near[1]}"
        at = at.__cause__
    return found


def _path(folder: Path, number: int) -> Path:
    return folder / FOLDER / f"{number}.json"


def write(folder: Path, numbers: Sequence[int], note: dict[str, Any], detail: str) -> None:
    """Issue `numbers` の止まりの記録を、種類と値 `note` と理由の文 `detail` で書く。"""
    for number in dict.fromkeys(numbers):
        write_json(_path(folder, number), {"issue": number, **note, "detail": detail, "at": record.now()})


def unset(folder: Path, numbers: Sequence[int]) -> None:
    """Issue `numbers` の止まりの記録を消す（同じ番号で始め直した）。"""
    for number in numbers:
        _path(folder, number).unlink(missing_ok=True)


def read(folder: Path, numbers: Sequence[int] = ()) -> dict[int, dict[str, Any]]:
    """止まりの記録を Issue の番号ごとに読む。`numbers` を渡せばその Issue だけ。書きかけ・壊れたものは読まない。"""
    out: dict[int, dict[str, Any]] = {}
    for path in sorted((folder / FOLDER).glob("*.json")):
        got = read_json(path) if path.stem.isdigit() else None
        if isinstance(got, dict) and got.get("kind") in KINDS and (not numbers or int(path.stem) in numbers):
            out[int(path.stem)] = got
    return out
