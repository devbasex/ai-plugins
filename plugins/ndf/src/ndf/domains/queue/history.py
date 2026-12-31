"""`ndf supervisor` の計画の履歴: AI の判断と、計画が起動した子（棚卸し・確かめ・課題発見・版上げ・`ndf run`）の起動と終わりを、追記だけで残す（#6642）。

計画の状態（`judgments`・`events`）は直近の件数しか残らないので、後から数えるための記録を別に持つ。計画の保存先の `history/<UTC の日付>.jsonl` に
1 行 1 件で書き、設定のキー `queue.history_days` の日数を過ぎた日のファイルは、周を始める前に消す（`prune`）。

| 項目 | 中身 |
| --- | --- |
| `at`・`version`・`repo` | 時刻・行った NDF のバージョン（終わりの行は、起動した時のバージョン）・リポジトリのメインディレクトリ |
| `kind`・`event`・`name` | 処理の種類・`launch`（起動）か `end`（終わり）・Issue の番号（無ければ None） |
| `seconds` | 起動に掛かった秒（`launch`）か、判断・起動から終わりを読むまでの秒（`end`。起動の行が無ければ None） |
| `ok`・`reason`・`error` | 成否・起動した種類か判断の起点・失敗の理由 |
| `usage` | AI の使用量（`Spend.fields` の項目。AI を呼ばない行は None） |

判断と、確かめのサイクルが利用の記録を AI に突き合わせさせた 1 回（`verify_usage`。#6966）と、文書の巡回の 1 回（`doc_patrol`。#7224）と、健全さの見張りが AI に聞いた 1 回（`health`。#7275）と、判断の AI が動作を止めている不具合としてリファクタリングの前に置いた Issue と理由（`stopping_bug`。#7254）は `end` の 1 行だけを書く。`ndf run` と `ndf verify` の中の工程は書かない（`ndf run` の工程はその記録が持つ）。文は秘密を伏せた最初の 1 行だけを書き、
人の要望の文と Issue の本文は書かない。判断は 1 回の呼び出しで計画の順とレフェリーの捌きの両方を決めるので、捌いたものがあれば種類を `referee`、無ければ `judge` にする。
起動の耐久ステップが落ちて流し直されると、同じ起動の行が 2 つになることがある。
履歴を書けなくても計画は止めない。
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters import private_rows
from ndf.adapters.run_log import redact_output
from ndf.contracts import limits
from ndf.core import settings
from ndf.domains.run import upgrade
from ndf.domains.run.spend import PAID, TOKENS, USD, Spend

FOLDER = "history"
# 残す日数の設定のキーと、書いていないときの上限の設定
SETTING = "queue.history_days"
KEEP = "queue.history"
# 処理の種類のうち、計画の側に起動の種類の語が無いもの（ほかは起動の種類の語をそのまま使う）
JUDGE, RUN, RELEASE, USAGE, DOC_PATROL, STOPPING_BUG = "judge", "run", "release", "verify_usage", "doc_patrol", "stopping_bug"
# 判断のうち、上がってきたものをレフェリーとして捌いた 1 回（#7275）と、健全さの見張りが AI に聞いた 1 回
REFEREE, HEALTH = "referee", "health"
# 人だけが回答する承認の資料を書かせた 1 回（`ask_draft`。#7658）
ASK_DRAFT = "ask_draft"
# 計画に入れる前に、ほかの人が書いた Issue を AI に確かめさせた 1 回（`admission_world`。#7597）
ISSUE_CHECK = "issue_check"
# 依存の巡回が、新しいバージョンへ上げるかを AI に判断させた 1 回の確認（`dependency_patrol`。#7778）
DEPENDENCY = "dependency"
# 起動の行が無く、終わりの行で回数を数える処理
END_ONLY = (JUDGE, REFEREE, USAGE, DOC_PATROL, HEALTH, STOPPING_BUG, ASK_DRAFT, ISSUE_CHECK, DEPENDENCY)
LAUNCH, END = "launch", "end"
# 周の間に読んだ終わりを、履歴へ書くまで置くリポジトリの項目（計画の記録には残さない）
ENDED = "history_ended"
# 人の要望から来た判断の起点の、文の前に付く語
WISH = "人の要望: "
_TEXT_CHARS = 300


def keep_days() -> int:
    """履歴を残す日数。設定に書いていなければ上限の設定の値。"""
    got = settings.Settings(None, None, os.environ).resolve(SETTING)
    return int(limits.value(KEEP, "count") if got.scope == settings.DEFAULT else got.value)


def _history_files(folder: Path) -> list[Path]:
    """履歴のファイル（日付の順）。"""
    return sorted((folder / FOLDER).glob("????-??-??.jsonl"))


def prune(folder: Path, now: Optional[datetime] = None) -> list[Path]:
    """残す日数を過ぎた日のファイルを消し、消したファイルを返す。"""
    first = ((now or datetime.now(timezone.utc)) - timedelta(days=keep_days())).strftime("%Y-%m-%d")
    gone = [path for path in _history_files(folder) if path.stem < first]
    for path in gone:
        path.unlink(missing_ok=True)
    return gone


def _short(text: Optional[str]) -> Optional[str]:
    return None if text is None else redact_output(text).strip().split("\n")[0][:_TEXT_CHARS]


def judge_reason(reasons: Sequence[str]) -> str:
    """判断の起点の文。人の要望は、要望があったことだけを残す。"""
    return "・".join(r.split(WISH)[0] + WISH.rstrip(": ") if WISH in r else r for r in reasons)


class Row(NamedTuple):
    """履歴の 1 行のうち、呼び手が決める項目。`error` があれば失敗の行。"""

    kind: str
    event: str
    name: Optional[str] = None
    seconds: Optional[float] = None
    reason: Optional[str] = None
    error: Optional[str] = None
    usage: Optional[Mapping[str, Any]] = None


def write(folder: Path, repo: str, row: Row, version: Optional[str] = None) -> None:
    """履歴を 1 行足す。`version` を省けば、動いている NDF のバージョン。"""
    now = datetime.now(timezone.utc)
    line = {
        "at": now.isoformat(timespec="seconds"),
        "version": version or upgrade.OWN_VERSION,
        "repo": repo,
        **row._asdict(),
        "seconds": None if row.seconds is None else round(row.seconds, 1),
        "ok": row.error is None,
        "reason": _short(row.reason),
        "error": _short(row.error),
    }
    try:
        private_rows.write_row(folder / FOLDER / f"{now:%Y-%m-%d}.jsonl", line)
    except OSError as exc:  # ファイル: 履歴を書けなくても計画は止めない
        print(f"計画の履歴を書けない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)


def child_usage(body: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """子の結果 `body` の使用量。子が結果を出さずに終わって読めなければ、量を読めなかった呼び出し 1 回と数える。"""
    keys = (USD, PAID, TOKENS)
    return Spend(unread=1).fields() if body is None or any(k not in body for k in keys) else {k: body[k] for k in keys}


def note_end(entry: dict[str, Any], kind: str, name: Optional[str], error: Optional[str], usage: Optional[Mapping[str, Any]]) -> None:
    """周の読み取りが見つけた子の終わりを、`write_ended` が書くまでリポジトリの項目に置く。"""
    keep_ended(entry, Row(kind, END, name, error=error, usage=usage))


def keep_ended(entry: dict[str, Any], row: Row) -> None:
    """周の中で書く行 `row` を、`write_ended` が書くまでリポジトリの項目に置く（利用の記録の突き合わせ。#6966）。"""
    entry.setdefault(ENDED, []).append(row)


def write_ended(folder: Path, repo: str, entry: dict[str, Any]) -> None:
    """`note_end` が置いた終わりを履歴へ書き、項目を外す。秒とバージョンは、同じ子の最後の起動の行から出す（`END_ONLY` の種類は起動の行が無いので探さない。#7492）。"""
    for row in entry.pop(ENDED, []):
        begun = None if row.kind in END_ONLY else _last_launch(folder, repo, row.kind, row.name)
        if begun is None:
            write(folder, repo, row)
            continue
        seconds = (datetime.now(timezone.utc) - datetime.fromisoformat(begun["at"])).total_seconds()
        write(folder, repo, row._replace(seconds=seconds), begun["version"])


def _last_launch(folder: Path, repo: str, kind: str, name: Optional[str]) -> Optional[dict[str, Any]]:
    wanted = (repo, kind, name, LAUNCH, True)
    return next((r for r in _newest_first(folder) if (r["repo"], r["kind"], r["name"], r["event"], r["ok"]) == wanted), None)


def _newest_first(folder: Path) -> Iterator[dict[str, Any]]:
    for path in reversed(_history_files(folder)):
        yield from reversed(private_rows.whole_rows(path))


def read(folder: Path, since: datetime) -> list[dict[str, Any]]:
    """`since` から後の履歴（書いた順）。"""
    rows = [r for path in _history_files(folder) if path.stem >= f"{since:%Y-%m-%d}" for r in private_rows.whole_rows(path)]
    return [r for r in rows if datetime.fromisoformat(r["at"]) >= since]
