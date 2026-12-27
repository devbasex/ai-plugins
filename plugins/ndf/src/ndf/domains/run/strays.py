"""終わった `ndf run` の工程が残したプロセスを見つけて止め、止めた数を記録する（#7213）。

工程の子の組（`children`）を止めても、子が別の組・別のセッションで起動したもの（AI の Bash のコマンド・Playwright の `webServer` と
ブラウザーなど）は残る。どの子孫も工程の専用の一時領域（`scratch`）のパスを環境変数 `TMPDIR` などで引き継ぐので、それで見分ける。

- `stop_users`: 終わった工程の一時領域を環境変数か作業ディレクトリに持つプロセスを止める（一時領域を消す前に `children` が呼ぶ）
- `stop_forgotten`: 一時領域を消した後にも残るプロセスを、`ndf supervisor` の周で止める。記録の無い一時領域は終わった工程のものである

作業ディレクトリが作業場所にあるだけのプロセスは、人が開いたシェルかもしれないので止めない。
`ndf verify` の確かめも、`ndf run` と同じ記録の保存先に一時領域を持つので、同じ仕組みで止める（#7359）。
止めた数と Issue の番号は、記録の保存先の `stopped-processes.jsonl` へ 1 行ずつ足す。
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from collections import defaultdict
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import NamedTuple, Optional

import psutil

from ndf import process_group
from ndf.domains.relay import signals
from ndf.domains.run import scratch
from ndf.domains.run.record import shown_number

RECORD = "stopped-processes.jsonl"
# 終わった工程の一時領域を使うプロセスを見直す回数の上限（子を作り続けるものがあっても、工程の終わりを止めない。残りは supervisor の周で止める）
_ROUNDS = 5
# 環境変数が空に見えたプロセスを読み直す回数の上限と間隔の秒（もともと空のプロセスがあっても、工程の終わりを止めない）
_REREADS = 5
_REREAD_SECONDS = 0.01


class _Seen(NamedTuple):
    """動いているプロセス 1 つと、環境変数の一時領域のパス・作業ディレクトリ。`blank` は環境変数が空に見えたか。"""

    proc: psutil.Process
    blank: bool
    temps: list[Path]
    cwd: Path


def stop_users(made: scratch.Scratch) -> None:
    """終わった工程の一時領域 `made` を環境変数か作業ディレクトリに持つプロセスを止める。

    見つけてから止め終わるまでの間に、止める相手が新しい子を起動することがあるので、新しいものが無くなるまで見直す。"""
    stopped: set[psutil.Process] = set()
    for _ in range(_ROUNDS):
        found = [proc for proc in _users(made) if proc not in stopped]
        if not found:
            break
        process_group.stop_processes(found)
        stopped.update(found)
    _record_stopped(made.record.parent.parent, made.path.name, len(stopped))


def _users(made: scratch.Scratch) -> list[psutil.Process]:
    """一時領域 `made` を環境変数か作業ディレクトリに持つ、動いているプロセス。"""
    area = made.path.resolve()  # 作業ディレクトリはリンクを解いたパスで読める
    return [s.proc for s in _processes() if any(t.is_relative_to(made.path) for t in s.temps) or s.cwd.is_relative_to(area)]


def stop_forgotten(folder: Path, main: Path) -> None:
    """メインディレクトリ `main` の下で動き、環境変数の一時領域の記録が `folder` に無いプロセスを止める。

    一時領域の記録は、子を起動する前に書き、子を止めた後に消す。`main` の外で動くものは、ほかのリポジトリの実行かもしれないので止めない。"""
    root = main.resolve()
    found: defaultdict[str, list[psutil.Process]] = defaultdict(list)
    for seen in _processes():
        name = _finished_area(folder, seen.temps)
        if name is not None and seen.cwd.is_relative_to(root):
            found[name].append(seen.proc)
    for name, procs in found.items():
        process_group.stop_processes(procs)
        _record_stopped(folder, name, len(procs))


def _processes() -> list[_Seen]:
    """このプロセスのほかの、動いていて読めるプロセス。

    `exec` で入れ替わる途中のプロセスは環境変数が空に見えるので、空のものだけを上限まで読み直す（#7388）。"""
    found = _read(proc for proc in psutil.process_iter() if proc.pid != os.getpid())
    for _ in range(_REREADS):
        blank = [seen.proc for seen in found if seen.blank]
        if not blank:
            break
        time.sleep(_REREAD_SECONDS)
        found = [seen for seen in found if not seen.blank] + _read(blank)
    return found


def _read(procs: Iterable[psutil.Process]) -> list[_Seen]:
    """`procs` のうち、動いていて読めるもの。"""
    return [seen for proc in procs if (seen := _seen_or_none(proc)) is not None]


def _seen_or_none(proc: psutil.Process) -> Optional[_Seen]:
    """プロセス `proc` の一時領域のパスと作業ディレクトリ。終わったか権限が無くて読めなければ None（止める相手と確かめられない）。"""
    try:
        environ = proc.environ()
        temps = [Path(environ[name]) for name in scratch.NAMES if name in environ]
        return _Seen(proc, not environ, temps, Path(proc.cwd()))
    except (psutil.Error, OSError):  # noqa: NDF401 外部コマンド: 終わった・権限の無いプロセスは止めない
        return None


def _finished_area(folder: Path, temps: Sequence[Path]) -> Optional[str]:
    """環境変数のパス `temps` が指す、終わった工程の一時領域の名前。一時領域を指さないか、どれかの記録が `folder` に残れば None。

    工程の中で動かした `ndf run`（NDF のテストなど）の一時領域は外の工程の一時領域の中にあるので、パスの途中の名前もすべて見る。
    このプロセス自身がその工程の中で動いていれば、その一時領域は終わっていない。"""
    own = Path(tempfile.gettempdir()).parts
    names = [part for path in temps for part in path.parts if scratch.NAME_RE.match(part) and part not in own]
    return None if not names or any(scratch.has_record(folder, name) for name in names) else names[0]


def _record_stopped(folder: Path, name: str, count: int) -> None:
    """名前 `name` の一時領域を使うプロセスを止めた数 `count` と Issue の番号を、記録の保存先 `folder` に残す。0 なら何もしない。"""
    match = scratch.NAME_RE.match(name)
    if not count or match is None:
        return
    number = int(match[1])
    signals.append_jsonl(folder / RECORD, {"issue": number, "scratch": name, "stopped": count})
    print(f"{shown_number(folder, number)} の終わった工程が残したプロセスを {count} 個止めた", file=sys.stderr, flush=True)
