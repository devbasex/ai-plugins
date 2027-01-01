"""計画の見張り: 中継の下の窓口の会話が止まるたびに、Stop の起床の hook が `ndf supervisor --wait` を張る（#6162）。

窓口（`relay.queue_window`）は `ndf supervisor` のコマンドが書く。hook はその記録の会話の ID と自分の会話を比べるだけで、記録が無い・
別の会話ならすぐに抜け、`--wait` を起動せず、GitHub も DB も読まない。計画が止まれば `--wait` が知らせて窓口を外すので、次の Stop から
見張りは付かない。

見張りを付けるのは、自分の会話が窓口で、AI が自分で張った背景の待ちが無く、同じ会話の見張りがまだ居ないときだけ。`--wait` は窓口の
記録の `after`（前に会話へ渡した結果の最後の番号）から待ち、戻ったら結果を起床の文として標準エラーへ書いて 2 を返す。渡した結果の
最後の番号と伝えたものを記録へ書き、次の見張りはその続きから待つ（取りこぼさず重ねない）。急がない知らせは `--wait` がためるので、
その間は会話を起床させない。起床の文には、報告に使う値だけを載せる（#8003）。結果に出来事（承認ゲート・レフェリーの対処の頼み・
人の作業・新しいバージョン）があれば、オーガナイザーの目録から使うコマンドを出来事ごとに 1 行で添える（#6510。`organizer`）。

キャッシュの寿命の起床（`rewake._handle_stop`）は別のスレッドで同時に動かし、先に起床させるほうの文を書く。待つ間に窓口が外れた・
移った・起動が変わった（会話が終わった）ら、`--wait` を止めて起床させない。
"""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, NamedTuple, Optional, TextIO

from ndf import cli, identity
from ndf.contracts import limits, result
from ndf.domains.hooks import organizer, tables
from ndf.domains.relay import queue_window, signals

# 待つ間に `--wait` の終わりと窓口を確かめる間隔の方針
LIMIT = "queue.watch"
# 同じ会話の見張りが居ることを示すロックのファイル（握っている間は別の見張りを始めない。プロセスが終われば解ける）
LOCK_PREFIX = "queue-watch-"
# AI が自分で張った待ちのコマンド
# 旧い名前 `queue` は改名の移行の間だけ受ける（`cli.ALIASES`。#6327）
_OWN_WAIT = re.compile(r"\b(?:supervisor|queue)\s+--wait\b")
# 起床の文（`result` に `--wait` の結果 JSON を埋める）
WAKE_TEXT = (
    "【ndf-queue】計画の見張りの hook が張った ndf supervisor --wait が戻った。要約を利用者へ短く報告する。"
    "質問の件数が要約に無ければ、承認待ちは前の報告から変わっていないので繰り返さない。"
    "次の待ちは hook が張るので、自分では張らない。\n{result}"
)


# 起床の文に載せる `metrics` の項目。件数は要約にあり、判断の使用量と次のコマンドは報告に使わない（#8003）
_HANDED_METRICS = ("woke_by", "last_seq")


class Watch(NamedTuple):
    """見張りを付ける窓口の会話。"""

    folder: Path
    session: str
    cwd: str
    after: int
    relay_dir: Path
    launch: str


def queue_folder() -> Path:
    """計画の保存先。`places.resolve` と同じ場所を、計画の記録の口（DBOS）を読み込まずに求める（窓口でない会話の Stop を軽く抜ける）。"""
    return queue_window.folder_of(identity.load().state_dir)


def watch_of(relay_dir: Path, launch: str, session: str, tasks: Any) -> Optional[Watch]:
    """自分の会話が窓口なら `Watch`。窓口の記録を読むだけで決める。"""
    folder = queue_folder()
    found = queue_window.read_window(folder)
    if found is None or found["session"] != session or _own_wait(tasks):
        return None
    return Watch(folder, session, found["cwd"], found["after"], relay_dir, launch)


def _own_wait(tasks: Any) -> bool:
    """AI が自分で張った背景の `ndf supervisor --wait` が生きているか（移行の間に待ちを 2 本張らない）。"""
    commands = [t.get("command") for t in tasks if isinstance(t, dict)] if isinstance(tasks, list) else []
    return any(isinstance(c, str) and _OWN_WAIT.search(c) for c in commands)


@contextmanager
def watching(w: Watch) -> Iterator[bool]:
    """同じ会話の見張りのロックを握る。別の見張りが握っていれば偽を渡す。"""
    with signals.held(w.relay_dir / f"{LOCK_PREFIX}{w.session}.lock", 0) as got:
        yield got


def _same_launch(w: Watch) -> bool:
    return signals.current_launch(w.relay_dir) == w.launch


def still_window(w: Watch) -> bool:
    """今も窓口で、会話の起動が変わっていないか。"""
    found = queue_window.read_window(w.folder)
    return found is not None and found["session"] == w.session and _same_launch(w)


def queue_wait_argv(w: Watch) -> list[str]:
    return [str(tables.PLUGIN_ROOT / "bin" / result.ENTRY), cli.tool_of("ndf.domains.queue.cli"), "--wait", "--after", str(w.after)]


def _open_wait(argv: list[str], cwd: str) -> subprocess.Popen[str]:
    return subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, text=True)


def race(w: Watch, cache: Callable[[TextIO], int], stderr: TextIO) -> int:
    """`--wait` とキャッシュの寿命の起床を同時に待ち、先に起床させるほうの文を書いて 2。どちらも起床させなければ 0。

    同じ会話の見張りが居れば張らず、キャッシュの起床だけを動かす。"""
    with watching(w) as got:
        if not got:
            return cache(stderr)
        return _race(w, cache, stderr, limits.seconds(LIMIT))


def _race(w: Watch, cache: Callable[[TextIO], int], stderr: TextIO, interval: float) -> int:
    buffer, box = io.StringIO(), {}
    thread = threading.Thread(target=lambda: box.update(code=_cache_quietly(cache, buffer)), daemon=True)
    thread.start()
    proc = _open_wait(queue_wait_argv(w), w.cwd)
    try:
        out = _wait_out(proc, interval)
        while out is None:
            if box.get("code") == 2:
                stderr.write(buffer.getvalue())
                return 2
            if not still_window(w):
                return 0
            out = _wait_out(proc, interval)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    return _hand_result(w, out, stderr)


def _wait_out(proc: subprocess.Popen[str], interval: float) -> Optional[str]:
    """`--wait` が `interval` 秒の内に終われば標準出力。終わらなければ None。"""
    try:
        return proc.communicate(timeout=interval)[0]
    except subprocess.TimeoutExpired:  # noqa: NDF401 外部コマンド: まだ待っている
        return None


def _cache_quietly(cache: Callable[[TextIO], int], buffer: TextIO) -> int:
    try:
        return cache(buffer)
    except Exception:  # noqa: BLE001, NDF401 外部コマンド: キャッシュの起床の失敗で見張りを止めない（rewake.run と同じく 0）
        return 0


def _hand_result(w: Watch, out: str, stderr: TextIO) -> int:
    """`--wait` の結果を会話へ渡す。読めない結果では起床させない（起床のたびに失敗して会話を回し続けない）。

    計画が止まった知らせは、`--wait` が窓口を外した後でも渡す。"""
    try:
        got = json.loads(out)
    except ValueError:  # noqa: NDF401 外部コマンド: 読めない結果は渡さず、次の Stop で張り直す
        return 0
    metrics = got.get("metrics") if isinstance(got, Mapping) else None
    last = metrics.get("last_seq") if isinstance(metrics, Mapping) else None
    if not isinstance(last, int) or not _same_launch(w):
        return 0
    queue_window.move_after(w.folder, w.session, last, metrics[queue_window.TOLD] if queue_window.TOLD in metrics else None)
    hints = organizer.hint_lines(got, organizer.catalog_rows(Path(w.cwd), os.environ))
    handed = {k: v for k, v in got.items() if k != "next"} | {"metrics": {k: metrics[k] for k in _HANDED_METRICS if k in metrics}}
    stderr.write(WAKE_TEXT.format(result=json.dumps(handed, ensure_ascii=False)) + "\n" + (hints + "\n" if hints else ""))
    return 2
