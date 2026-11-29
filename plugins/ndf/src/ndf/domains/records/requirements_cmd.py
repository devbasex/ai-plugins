"""`ndf records requirements show`・`stamp` のエントリポイント（#4735 の決定 2・決定 10。詳細設計の「読むコマンド」）。

`show` は Issue の番号から要求仕様書を読み、要求仕様書 1 本につき 1 要素の結果 JSON を返す。読み先の順と検査は
`core.requirements_docs` が持つ。`--out` を渡すと本文を所有者だけが読める権限（0600）でそのディレクトリへ書き、本文の
代わりにパスを返す。要求の正を置くディレクトリ（作業場所とメインディレクトリの `issues/`）へは書かない。

`stamp` は実装計画が指す受け入れ条件の番号を読み、要求仕様書を 1 回読んで、条件一覧のハッシュ値の行を実装計画へ書く。同じ
読み出しから、番号ごとの条件の文を返す（担当は番号が意図した条件を指すかを、この文で確かめる）。
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import os
import posixpath
import pwd
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any, NoReturn

from ndf import cli, identity
from ndf.adapters.git import Git
from ndf.contracts import result, worker_paths, worker_paths_swap
from ndf.core import branch_strategy, issue_docs, requirements_docs
from ndf.core.plan import review_units_decide
from ndf.core.requirements_decide import Doc, RequirementsError

TOOL = cli.tool_of(f"{__package__}.cli")
# 要求仕様書と実装計画を置くディレクトリ
_FOLDER = posixpath.dirname(issue_docs.requirements_path(1))


def add_parsers(sub: Any) -> None:
    """`records requirements show`・`stamp` の引数を登録する。"""
    r = sub.add_parser("requirements").add_subparsers(dest="action", required=True)
    show = r.add_parser("show")
    show.add_argument("--issue", type=int, action="append", required=True, help="要求仕様書を読む Issue の番号（繰り返せる）")
    where = show.add_mutually_exclusive_group()
    where.add_argument("--ref", default=None, help="そのコミットかブランチのツリーだけを読む")
    show.add_argument("--base", default=None, help="起点のベースブランチ（既定は設定のスプリントの PR のマージ先）")
    show.add_argument(
        "--out",
        type=Path,
        default=None,
        help="要求仕様書の本文の出力先ディレクトリ。本文は元と同じファイル名で保存し、出力ファイルの権限を 0600 にする",
    )
    show.set_defaults(handler=_show)
    stamp = r.add_parser("stamp")
    stamp.add_argument("--plan", required=True, help="条件一覧のハッシュ値の行を書く実装計画（作業場所の issues/ の issue-<番号>-plan.md）")
    stamp.add_argument("--base", default=None, help="起点のベースブランチ（既定は設定のスプリントの PR のマージ先）")
    stamp.set_defaults(handler=_stamp)


class _Stop(Exception):
    """結果 JSON の停止の種類と説明。"""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(detail)
        self.kind = kind
        self.detail = detail


def _place(args: argparse.Namespace, root: Path) -> tuple[dict[str, Any], Path]:
    """`requirements_docs.lookup` が受ける読む場所（`Place` の項目）と、メインディレクトリ。ベースブランチを省けば設定から読む。

    メインディレクトリはリモート名と一緒に Git アダプターから受け取り、`--out` の保護（`_requirement_folders`）にも使う。
    """
    git = Git(root)
    main, remote = git.main_and_remote()
    base = args.base
    if base is None:
        try:
            base = branch_strategy.load(root).pr_target("sprint")
        except branch_strategy.StrategyError as exc:
            raise _Stop("precondition", f"ベースブランチを決められない: {exc.reason}。--base を渡す") from None
    return {"root": root, "git": git, "repo": git.remote_repo(remote), "base": base, "remote": remote}, main


# 書き先の容量や大きさの上限で書けなかったことを示す errno と、そのときの案内
_SPACE_ERRNOS = frozenset({errno.ENOSPC, errno.EDQUOT, errno.EFBIG})
_SPACE_HINT = "保存先の空き容量と、ファイルの大きさの上限（クォータ・ulimit -f）を確かめて打ち直す"


@contextlib.contextmanager
def _stops() -> Iterator[None]:
    """読み書きの失敗を `_Stop` にする。要求仕様書の読み出しの失敗はそのまま通す。"""
    try:
        yield
    except worker_paths.EntryUnsafe as exc:
        raise _Stop("precondition", f"{exc.name} を安全に読み書きできない（{exc.kind}）。権限を直して打ち直す") from None
    except worker_paths_swap.RecordIncomplete as exc:
        # 短い書き込みは権限でなく、空き容量やファイルの大きさの上限で起きる。権限を直しても打ち直しは通らない
        raise _Stop("precondition", f"{exc.strerror}。記録を書き切れず、計画は更新していない。{_SPACE_HINT}{_left_note(exc)}") from None
    except OSError as exc:
        # 書き込みの失敗には、書けなかったファイルのパスが付く（`worker_paths_swap` が付ける）
        if exc.errno in _SPACE_ERRNOS:
            raise _Stop("precondition", f"書き切れない: {exc}。{_SPACE_HINT}{_left_note(exc)}") from None
        raise _Stop("precondition", f"読み書きできない: {exc}。権限を直して打ち直す{_left_note(exc)}") from None
    except worker_paths.EntryError as exc:
        raise _Stop("precondition", f"読み書きできない: {exc}。権限を直して打ち直す") from None


def _left_note(exc: OSError) -> str:
    """書き込みの失敗の後に片付けられず残った復旧用のディレクトリがあれば、その場所と片付けの失敗を知らせる文（無ければ空）。

    次の `stamp` が残りを片付けるので、利用者がするのは、そのディレクトリを消せる状態に戻すことだけである。
    """
    left = worker_paths_swap.left_behind(exc)
    if left is None:
        return ""
    return (
        f"。あわせて、復旧用のディレクトリ {left.path} を片付けられなかった（{left.error}）。"
        "打ち直すと NDF が片付けるので、そのディレクトリの中を消せる権限に戻してから打ち直す"
    )


def _stopped(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, RequirementsError):
        # 結果のコントラクトは、gaps を incomplete の停止にだけ許す
        gaps = {"gaps": exc.gaps} if exc.cause == "incomplete" else {}
        return result.stopped(TOOL, exc.cause, exc.detail, **gaps)
    assert isinstance(exc, _Stop)
    return result.stopped(TOOL, exc.kind, exc.detail)


def _item(doc: Doc, body_path: str | None) -> dict[str, Any]:
    item: dict[str, Any] = {"path": doc.path, "source": doc.source, "commit": doc.commit, "issue": doc.issue}
    item["criteria_digest"] = doc.criteria_digest
    if body_path is None:
        item["body"] = doc.body
    else:
        item["body_path"] = body_path
    return item


def _show(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    """読み先を選んで要求仕様書を読み、要求仕様書 1 本につき 1 要素の結果 JSON を返す。"""
    try:
        place, main = _place(args, root)
        docs = requirements_docs.find(args.issue, ref=args.ref, **place)
        written: dict[str, str] = {}
        if args.out is not None:
            with _stops():
                written = write_out(args.out, docs, _requirement_folders(root, main))
    except (RequirementsError, _Stop) as exc:
        return _stopped(exc)
    items = [_item(doc, written.get(doc.path)) for doc in docs]
    return result.result(TOOL, result.OK, f"要求仕様書を {len(items)} 本読んだ", items)


def _requirement_folders(root: Path, main: Path) -> list[Path]:
    """要求の正を置くディレクトリ（作業場所とメインディレクトリの `issues/`）のうち、あるもの。"""
    return [folder for folder in dict.fromkeys(top / _FOLDER for top in (root, main)) if folder.is_dir()]


def write_out(out: Path, docs: Sequence[Doc], sources: Sequence[Path]) -> dict[str, str]:
    """本文を `out` へ要求仕様書と同じファイル名で、所有者だけが読める権限（0600）で書き、パスごとの書いた先を返す。

    `out` は 1 回だけ開き、開いた記述子が `sources`（要求の正を置くディレクトリ）のどれかと同じディレクトリなら、1 本も
    書かずに止まる（過去の内容で未コミットの要求仕様書を置き換えないため）。ほかの利用者が中の名前を作れず差し替えられない
    ことと、すべての書き先がリンク・ディレクトリ・特殊ファイルでないことを、1 本目を書く前に確かめる。返す前に、書いた名前と
    祖先が差し替えられないことを確かめる（後の処理はパスから開き直すため）。
    """
    with worker_paths.open_workdir(out, create=True) as wd:
        here = worker_paths.dir_id(wd)
        for folder in sources:
            st = os.stat(folder)
            if (st.st_dev, st.st_ino) == here:
                raise _Stop("precondition", f"--out の {out} は要求仕様書を置くディレクトリ {folder} なので書かない。別の出力先を渡す")
        worker_paths.check_unshared(wd)
        names = {doc.path: posixpath.basename(doc.path) for doc in docs}
        for name in names.values():
            worker_paths.check_writable(wd, name)
        for doc in docs:
            worker_paths.write_file(wd, names[doc.path], doc.body, owner_only=True)
        for name in names.values():
            worker_paths.check_unshared(wd, name)
        return {path: str(wd.path / name) for path, name in names.items()}


def _stamp(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    """`stamp_plan` を呼び、番号ごとの条件の文を結果 JSON で返す。"""
    try:
        place, main = _place(args, root)
        del place["root"]
        _check_lock_place(root, main)
        items = stamp_plan(root, args.plan, **place)
    except (RequirementsError, _Stop) as exc:
        return _stopped(exc)
    return result.result(TOOL, result.OK, f"{args.plan} に受け入れ条件のハッシュ値を書いた（条件 {len(items)} 件）", items)


def _not_a_plan(detail: str) -> NoReturn:
    raise _Stop("invalid", f"{detail}。作業場所の issues/ の実装計画（issue-<番号>-plan.md）を渡す")


def _plan_name(root: Path, plan: str) -> str:
    """`plan`（作業場所の根からの相対か絶対のパス）が作業場所の `issues/` の直下を指せば、そのファイル名。違えば止まる。"""
    given = Path(plan) if Path(plan).is_absolute() else root / plan
    if os.path.realpath(given.parent) != os.path.realpath(root / _FOLDER):
        _not_a_plan(f"{plan} は作業場所 {root} の {_FOLDER}/ の直下に無い")
    if not issue_docs.plan_issues(f"{_FOLDER}/{given.name}"):
        _not_a_plan(f"{plan} は実装計画の名前でない")
    return given.name


def lock_place() -> Path:
    """`stamp` のロックのファイルの保存先。

    既定は、呼んだ利用者の OS のアカウント情報にあるホームの下の、状態の既定の保存先（`<ホーム>/.local/state/<プラグイン名>`）である。
    アカウント情報に実効 UID の項目が無い（任意の UID で動かすコンテナ）か、その保存先を作れない・書けない（読み取り専用の
    ホーム）ときは、UID ごとの共有の保存先 `/tmp/<プラグイン名>-stamp-<UID>` を使う。共有の保存先をほかの利用者が先に
    作っていれば、`swap_lock` の `check_unshared` が止める。
    同じ計画を書き換える実行がすべて同じロックを取るよう、どちらを選ぶかは UID のアカウント情報とホームの書き込みの可否だけで
    決め、環境変数（`NDF_STATE_HOME`・`XDG_STATE_HOME`・`HOME`・`TMPDIR`）を読まない。保存先が違う実行どうしが別々のロックを
    取ると、後の実行が先の実行の入れ替えの途中にある復旧用のディレクトリを、止まった残りと読み違えて消すためである。
    """
    uid = os.geteuid()
    name = identity.load().name
    try:
        home = Path(pwd.getpwuid(uid).pw_dir)
    except KeyError:  # アカウント情報に無い UID は、UID ごとの共有の保存先を使う
        return _SHARED_TMP / f"{name}-stamp-{uid}"
    place = home / ".local" / "state" / name
    return place if _can_create_in(place) else _SHARED_TMP / f"{name}-stamp-{uid}"


# アカウント情報のホームを使えないときの、UID ごとの保存先の親。環境変数（TMPDIR）を読まない（`adapters/write_gate.py` と同じ）
_SHARED_TMP = Path("/tmp")


def _can_create_in(place: Path) -> bool:
    """`place` か、その最も近いある祖先に、呼んだ利用者が書き込めるか（読み取り専用のファイルシステムでは偽）。"""
    effective = os.access in os.supports_effective_ids
    for at in (place, *place.parents):
        if os.path.lexists(at):
            return os.path.isdir(at) and os.access(at, os.W_OK | os.X_OK, effective_ids=effective)
    return False


def _check_lock_place(root: Path, main: Path) -> None:
    """ロックの保存先（`lock_place`）が作業場所 `root` かメインディレクトリ `main` の中にあれば、何も書かずに `precondition`。

    強制終了で消せなかったロックのファイルが、未追跡のファイルとして `git status` に出て、一括ステージの対象に入るためである。
    """
    locks = os.path.realpath(lock_place())
    for top in dict.fromkeys(os.path.realpath(t) for t in (root, main)):
        if os.path.commonpath([locks, top]) == top:
            raise _Stop(
                "precondition",
                f"stamp のロックの保存先 {locks} が作業場所 {top} の中にある。保存先が作業場所の外になるよう、作業場所の場所を変えてから打ち直す",
            )


def stamp_plan(root: Path, plan: str, *, git: Git, repo: str, base: str, remote: str) -> list[dict[str, Any]]:
    """実装計画 `plan` のハッシュ値の行を、1 回の読み出しから作った条件一覧のハッシュ値で書き直し、指す条件ごとの文を返す。

    実装計画は作業場所の `issues/` の通常ファイルで、名前が実装計画の形で「レビューの単位」のセクションを持つものだけを受ける。
    条件を指す Issue の番号がファイル名の番号と 1 つも重ならない計画も受けない（どれも `invalid`。何も書かない）。
    単位の表がどの条件も指さなければ、ファイル名の番号のハッシュ値を書く。条件の範囲は、要求仕様書を読んで端を条件の数に
    照らしてから展開する。書くときは `replace_unchanged` で、計画が最初に読んだ内容のままのときだけ置き換え、照らした後に
    保存された編集も上書きしない。変わっていれば何も書かずに `precondition` で止まる（並行して保存した編集を古い本文で
    置き換えないため）。入れ替えで外した計画を元の名前へ戻せなかったときも `precondition` で止まり、回収先のパスを
    知らせる。同じ計画への書き直しと前回の残りの片付けは、計画ごとの `swap_lock` で順に行い、別の計画は待たない。
    ロックを待つ間に計画が変わっていれば、ロックを取った後の照らし合わせで `precondition` で止まり、変わっていなければ
    残りの確かめと要る書き直しを続ける。ほかの実行が上限まで終わらなければ `precondition` で止まる。前回の書き直しが入れ替えた後に止まって
    外した計画が残っていれば（`interrupted_swap`）、ハッシュ値の行のほかが今の計画と同じときだけ消して続け、違えば
    （入れ替える直前に保存された編集を持ちうる）書かずに `precondition` で止まり、その場所を知らせる。入れ替えの前に
    止まった残りは `interrupted_swap` が自分で片付ける。変えるのはハッシュ値の行だけである。
    ロックは `lock_place` に置く。それが作業場所の外にあることは、呼び手（`_stamp`）が `_check_lock_place` で確かめる。
    """
    name = _plan_name(root, plan)
    path = f"{_FOLDER}/{name}"
    numbers = issue_docs.plan_issues(path)
    with _stops(), worker_paths.open_resolved(root) as top, worker_paths.open_existing_subdir(top, _FOLDER) as wd:
        worker_paths.check_unshared(wd)
        raw = worker_paths.read_bytes(wd, name, trusted=True)
        if raw is None:
            _not_a_plan(f"{plan} が無い")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            _not_a_plan(f"{plan} を UTF-8 で読めない")
        if not review_units_decide.has_units(text):
            _not_a_plan(f"{plan} に「{review_units_decide.UNITS_HEADING}」のセクションが無い")
        try:
            cited = review_units_decide.cited_criteria(review_units_decide.PlanDoc(path, numbers, text))
        except review_units_decide.UnitsUnreadable as exc:
            _not_a_plan("・".join(exc.reasons))
        issues = sorted({issue for issue, _ in cited}) or sorted(numbers)  # 範囲は展開しない
        if not numbers & set(issues):
            _not_a_plan(f"{plan} の単位の表は、ファイル名の Issue（#{'・#'.join(map(str, sorted(numbers)))}）の条件を指さない")
        docs = {doc.issue: doc for doc in requirements_docs.find(issues, root=root, git=git, repo=repo, base=base, remote=remote)}
        lacking = [_span_text(issue, span) for issue, span in cited if span.start < 1 or span.stop - 1 > len(docs[issue].criteria)]
        if lacking:
            _not_a_plan(f"{plan} が指す条件 {'・'.join(lacking)} は要求仕様書に無い")
        digests = {issue: docs[issue].criteria_digest for issue in issues}
        new = review_units_decide.stamped(text, digests)
        try:
            # ロックは作業場所の外の、環境変数で変わらない保存先に置く（強制終了で残っても `git status` に出さない）
            with worker_paths_swap.swap_lock(wd, name, lock_place()) as guard:
                _settle_leftover(wd, name, plan, lambda old: _decoded_stamped(old, digests) == new, guard)
                _put_stamped(wd, name, raw, new if new != text else None, plan, guard)
        except worker_paths_swap.SwapBusy:
            raise _Stop("precondition", f"{plan} をほかの実行が書き直していて終わらない。その実行が終わってから打ち直す") from None
    return [_criterion(docs[issue], n) for issue, n in review_units_decide.expand_spans(cited)]


def _span_text(issue: int, span: range) -> str:
    last = span.stop - 1
    return f"#{issue}:{span.start}" if last == span.start else f"#{issue}:{span.start}〜{last}"


def _decoded_stamped(old: bytes, digests: dict[int, str]) -> str | None:
    """残りの中身 `old` のハッシュ値の行を `digests` で書き直した文。UTF-8 で読めなければ None。"""
    try:
        return review_units_decide.stamped(old.decode("utf-8"), digests)
    except UnicodeDecodeError:  # noqa: NDF401 ファイル: UTF-8 で読めない残りは、今の計画と同じとみなさない（None は比べて偽）
        return None


def _settle_leftover(
    wd: worker_paths.WorkDir, name: str, plan: str, redundant: Callable[[bytes], bool], guard: worker_paths_swap.SwapGuard
) -> None:
    """前回の書き直しが入れ替えた後に止まった残りが、今の計画に無い編集を持たない（`redundant`）なら消し、持てば `precondition`。

    入れ替える直前に保存が入り、入れ替えた直後に強制終了すると、元のパスには保存より前の本文が残り、
    保存した本文は復旧用のディレクトリの側にある。照らさずに続けると、その保存を失ったまま計画を書き直す。
    NDF が作った形と確かめられないディレクトリは消さずに止まる。
    """
    left = worker_paths_swap.interrupted_swap(wd, name, guard=guard)
    if left is None:
        return
    if left.kind == "unknown":
        raise _Stop(
            "precondition",
            f"{plan} の書き直しに使う {left.path} に、NDF が作った形でないものがある。中を確かめて片付けてから打ち直す",
        )
    if left.data is not None and redundant(left.data):
        if worker_paths_swap.drop_interrupted(wd, left, guard=guard):
            return
        raise _Stop(
            "precondition",
            f"{plan} の前回の書き直しの残り {left.path} を照らした後に、その場所が変わったので片付けていない。"
            "中を確かめて、要る編集を計画へ移してから残りのディレクトリを消し、打ち直す",
        )
    raise _Stop(
        "precondition",
        f"{plan} の前回の書き直しが途中で止まり、今の計画と違う内容が {left.path} に残っている。"
        "見比べて、要る編集を計画へ移してから残りのディレクトリを消し、打ち直す",
    )


def _put_stamped(wd: worker_paths.WorkDir, name: str, raw: bytes, new: str | None, plan: str, guard: worker_paths_swap.SwapGuard) -> None:
    """計画 `name` が最初に読んだ `raw` のままなら `new` で置き換える（`new` が None なら確かめるだけ）。変わっていれば `precondition`。"""
    try:
        if new is not None:
            worker_paths_swap.replace_unchanged(wd, name, raw, new, guard=guard)
        elif worker_paths.read_bytes(wd, name, trusted=True) != raw:
            raise worker_paths_swap.ContentChanged(name)
    except worker_paths_swap.ContentChanged:
        raise _Stop("precondition", f"{plan} が読んだ後に変わったので書かない。打ち直す") from None
    except worker_paths.RetiredKept as exc:
        # 入れ替えた後に計画が別のファイルへ置き換わり、入れ替える前の内容を元の名前へ戻せなかった。どちらも上書きしない
        kept = "・".join(str(path) if path is not None else "回収先を確かめられない場所" for _, path in exc.left)
        raise _Stop(
            "precondition", f"{plan} が読んだ後に置き換わったので書かない。置き換わる前の計画は {kept} に残した。見比べてから打ち直す"
        ) from None


def _criterion(doc: Doc, number: int) -> dict[str, Any]:
    c = doc.criteria[number - 1]
    return {"issue": doc.issue, "number": c.number, "text": c.text, "path": doc.path, "criteria_digest": doc.criteria_digest}
