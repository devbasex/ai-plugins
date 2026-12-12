"""記録のコメントを PR へ公開する群（`cli.py` から分けた。#4850）。

指摘をインラインのスレッドにして閉じた指摘を resolve し、直さずに残した指摘を起票してから、記録を今の PR 番号へコメントする（#3939）。
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Callable, ContextManager, NamedTuple, Optional, Protocol

from ndf.core import places, tracker
from ndf.domains import tickets
from ndf.domains.crossreview import drive_mvv, journal, leftover, leftover_decide, report_decide, store, threads

log = logging.getLogger(__name__)

# Redmine の設定を読めないときの注意。PR のコメントに載るので、設定の値（URL など）を入れない。詳しい理由は手元のログに出す
REDMINE_UNREADABLE = "直さずに残した指摘を起票していない（Redmine の設定を読めない）"


class ReportHub(Protocol):
    """記録の公開が使う、PR へ書く口と読む口（`ReportHub`）。"""

    @property
    def comment(self) -> Callable[[int, str, Optional[str]], str]: ...

    @property
    def threads(self) -> Callable[[int], threads.Port]: ...

    @property
    def clean(self) -> Callable[[Sequence[str]], Sequence[str]]: ...

    @property
    def publishing(self) -> Callable[[int], ContextManager[Any]]: ...

    @property
    def leftovers(self) -> Optional[Callable[[int], leftover.Port]]: ...

    @property
    def repo(self) -> str: ...


class ReportFailed(Exception):
    """記録のコメントを書けなかった。"""


class Filer(NamedTuple):
    """直さずに残した指摘の起票の前提。起票先は `locate` が返すメインディレクトリの `.ndf/project.json` で決める（`locate` は
    起票の候補があるときだけ呼ぶ）。`repo_arg` は `--repo`、`manual` は利用者が打った公開（上限を超えた一覧も読み直し、Issue が無かった指摘も照らし直す）。"""

    locate: Callable[[], Optional[Path]] = lambda: None
    repo_arg: Optional[str] = None
    manual: bool = False


def _mvv_notices(warnings: Sequence[str]) -> list[str]:
    """コメントに載せる注意のうち、公開済みかの比較に使うもの（MVV の記録の失敗）。"""
    return [w for w in drive_mvv.MVV_NOTICES if w in warnings]


def _require_target(ref: store.StateRef, data: Mapping[str, Any]) -> None:
    """元の PR のリポジトリを確かめられない状態なら、起票の候補が無くても、`--repo` が何であっても何も書かずに止める（#3780）。"""
    if not store.repo_of(data):
        raise ReportFailed(f"PR #{ref.current_pr} の記録を公開していない（{store.target_unknown(ref.path.parent)}）")


def _post_report(
    held: store.Held,
    state_dir: Path,
    final: Optional[str],
    warnings: Optional[Sequence[str]],
    hub_of: Callable[[], ReportHub],
    filer: Filer = Filer(),
) -> tuple[str, list[str]]:
    """指摘をインラインのスレッドにして閉じた指摘を resolve し、記録を今の PR 番号へコメントする（#3939）。

    直さずに残した指摘は、記録の前に起票する（`filer`）。
    返すのはコメントの URL とスレッドと起票の注意。コメントを書けなければ `ReportFailed`。済んだスレッドとコメントの URL は状態ファイルへ書く。
    `warnings` はコメントに載せる注意（None なら、公開のロックの中で読み直した状態ファイルから作る）。
    `hub_of` は PR へ書く口を返す（`run` は読むのに作った口を使い回し、認証を取り直さない）。`held` は入り口が取った状態のロックの文脈で、記録を書く PR は
    その元の番号の状態ファイルが決める（`state_dir` は PR の保存先）。
    """
    ref = store.state_pr(state_dir, held.origin_pr)
    if not ref.path.is_file():
        raise ReportFailed(f"PR #{held.origin_pr} の状態ファイルが {state_dir} に無い")
    # `--repo` が接続先を決めるので、状態の対象と違えば、どこへ書くより前に公開をまとめて中止する（#3780）
    state_repo = store.state_repo(ref)
    if filer.repo_arg and state_repo and filer.repo_arg.casefold() != state_repo.casefold():
        raise ReportFailed(
            f"PR #{ref.current_pr} の記録を公開していない（--repo の {filer.repo_arg} と状態ファイルの対象 {state_repo} が違う）"
        )
    _require_target(ref, store.read_state(ref))
    try:
        hub = hub_of()
        # 同じ PR の公開のロックの中で状態ファイルを読み直す（後から取った公開は先の記録を見て二重に書かない。#4016）
        with hub.publishing(ref.current_pr):
            return _publish(held, ref, final, warnings, hub, filer)
    except Exception as exc:
        raise ReportFailed(f"PR #{ref.current_pr} へ cross-review の記録を書けなかった: {type(exc).__name__}: {exc}") from exc


def _filing_target(data: Mapping[str, Any], main: Optional[Path]) -> tuple[Optional[str], Optional[str]]:
    """起票先の設定の値と、起票を見送る理由（見送らないか、起票先にしないと設定していれば None）。GitHub は呼ばない。"""
    primary, note = leftover.primary_of(main)
    if primary in leftover.FILING and main is not None:
        # 別のリポジトリの設定で起票を許可しない（許可する設定と起票先を同じリポジトリにする）
        note = leftover.unconfirmed_target(main, store.repo_of(data))
    return primary, note


def _file_leftovers(held: store.Held, ref: store.StateRef, data: dict[str, Any], hub: ReportHub, filer: Filer) -> list[str]:
    """直さずに残した指摘を起票し、注意を返す。起票の記録は元の PR に置くので、巻き直しの後は元の番号の公開のロックも取る。"""
    rows = leftover.candidates(data, manual=filer.manual) if hub.leftovers is not None else []
    if not rows and (hub.leftovers is None or not leftover.unrecorded_urls(data)):
        return []
    # 起票の前提は、公開のロックの待ちとスレッドの同期の後に読む。公開し直すかの判定の結果は使い回さない
    main = filer.locate()
    primary, note = _filing_target(data, main)
    port = hub.leftovers(ref.current_pr) if primary in leftover.FILING and note is None else None
    if primary == leftover.REDMINE and port is not None and main is not None:
        try:
            port = leftover.RedmineFiling(port, tickets.context_of(main))
        except tracker.ConfigError as exc:
            log.warning("Redmine の設定を読めない: %s", exc)
            port, note = None, REDMINE_UNREADABLE
    if port is None or note is not None:
        # 見送るときは元の PR のロックを取らない（取れなくても記録のコメントを書く）
        leftover.defer(data, rows, note)
        # 記録のコメントを書けずに止まっても、打ち直しが起票を試みるように残す
        store.write_locked(held, ref, data)
        return [note] if note else []
    data.pop(leftover.SKIPPED, None)
    origin = hub.publishing(ref.origin_pr) if ref.origin_pr != ref.current_pr else contextlib.nullcontext()
    with origin:
        save = lambda: store.write_locked(held, ref, data)  # noqa: E731
        filed = leftover.file_issues(data, ref, port, save, manual=filer.manual)
    return filed


def _publish(
    held: store.Held, ref: store.StateRef, final: Optional[str], warnings: Optional[Sequence[str]], hub: ReportHub, filer: Filer
) -> tuple[str, list[str]]:
    """同じ PR の公開のロックの中で、状態ファイルの読み取りから記録のコメントと状態の保存までを行う。"""
    data = store.read_state(ref)
    # ロックを待つ間に対象が消えうるので、書く前に読み直した状態で確かめ直す（#3780）
    _require_target(ref, data)
    # 接続先は公開のロックの前の状態で決めたので、読み直した状態の対象と違えば、何も書かずに止める（#3780）
    target, current = store.repo_of(data), data.get(store.CURRENT_KEY, ref.origin_pr)  # noqa: NDF502 ファイル: 巻き直していなければ今の番号は元の番号
    if (target and target.casefold() != hub.repo.casefold()) or current != ref.current_pr:
        raise ReportFailed(f"状態の対象 {target} の PR #{current} が接続先 {hub.repo} の PR #{ref.current_pr} と違う")
    if warnings is None:
        # ロックを待つ間に別の起動が MVV の記録を書けていれば、失敗の注意を載せない
        warnings = [drive_mvv.RECORDS_UNWRITTEN] if store.MVV_RECORD_ERROR in data else []
    # 巻き直しの後は旧 PR のコメントとスレッドを使わず、今の PR へ書き直す（PR 3944 の r4-5）
    report_decide.bind_pr(data, ref.current_pr, ref.origin_pr)
    if journal.with_occurrences(data):
        # スレッドを作る前に、本文に入れる発生の値を残す（作った直後に落ちた打ち直しが同じ値で PR から戻す）
        store.write_locked(held, ref, data)
    notes = threads.sync(data, hub.threads(ref.current_pr))
    store.write_locked(held, ref, data)
    filing = _file_leftovers(held, ref, data, hub, filer)
    body = report_decide.comment(ref.current_pr, data, final, (*warnings, *notes, *filing), hub.clean)
    previous = data.get(report_decide.COMMENT_KEY)
    url = hub.comment(ref.current_pr, body, previous if isinstance(previous, str) else None)
    # 1 つの PR の記録は 1 つのコメントに保つ（打ち直し・次の起動は同じコメントを書き換える）
    data[report_decide.COMMENT_KEY] = url
    # 公開できた状態を残す。スレッドを書き切れなかったときは残さず、打ち直しで書き直す（PR 3944 の r3-2）
    if notes:
        data.pop(report_decide.PUBLISHED_KEY, None)
    else:
        data[report_decide.PUBLISHED_KEY] = report_decide.published_state(ref.current_pr, data, final, _mvv_notices(warnings))
    store.write_locked(held, ref, data)
    return url, [*notes, *filing]


def _main_of_cwd() -> Optional[Path]:
    """打った場所のメインディレクトリ。決められなければ None（起票先の設定を読めないので起票しない）。"""
    try:
        return places.main_dir(Path.cwd())
    except (places.PlaceError, OSError):  # noqa: NDF401 外部コマンド: 決められなければ呼び手が起票を見送り、注意に出す
        return None


def _reusable_record(reused: bool, data: Mapping[str, Any], now: str, filer: Filer) -> tuple[bool, Optional[str]]:
    """公開済みの記録を再利用できるかと、再利用するときに注意へ足す起票の見送りの理由。"""
    previous = data.get(report_decide.COMMENT_KEY)
    if not (reused and isinstance(previous, str) and data.get(report_decide.PUBLISHED_KEY) == now):
        return False, None
    return _without_refiling(data, filer)


def _without_refiling(data: Mapping[str, Any], filer: Filer) -> tuple[bool, Optional[str]]:
    """公開済みの記録を、起票の打ち直しのために公開し直さずに使えるかと、起票の見送りの理由。"""
    # 起票に失敗するか起票を見送った指摘があれば、同じ状態でも公開し直して起票を打ち直す。今も同じ理由か同じ設定
    # （起票先が GitHub でない）で見送るだけなら、公開済みの記録を使う。リモートの確認は、起票先の設定が github で、
    # 前回の見送りが設定によるものでないときだけにする（ほかは公開の中で確認する。#3780）
    rows = leftover.candidates(data)
    if not (rows or leftover.unrecorded_urls(data)):
        return True, None
    if leftover.SKIPPED not in data:
        # 起票の記録へ書けていない URL があれば、行に失敗が無くても公開し直して書き直す
        return not (leftover.unrecorded_urls(data) or any(leftover_decide.Filed.ERROR in row for row in rows)), None
    skipped = data[leftover.SKIPPED]
    main = filer.locate()
    primary, note = leftover.primary_of(main)
    if primary not in leftover.FILING:
        return note == skipped, skipped
    # 設定が変わって起票できるようになった打ち直しは、確認せずに公開し直す
    return skipped not in (None, leftover.UNDECLARED) and _filing_target(data, main)[1] == skipped, skipped
