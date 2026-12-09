"""`ndf records requirements show`・`stamp`・`pr-body` のエントリポイント（#4735 の決定 2・決定 9・決定 10。詳細設計の「読むコマンド」と「工程へ渡す値の組み立て」）。

`show` は Issue の番号から要求仕様書を読み、要求仕様書 1 本につき 1 要素の結果 JSON を返す。読み先の順と検査は
`core.requirements_docs` が持つ。`--out` を渡すと本文を所有者だけが読める権限（0600）でそのディレクトリへ書き、本文の
代わりにパスを返す。要求の正を置くディレクトリ（作業場所とメインディレクトリの `issues/` と、Issue のディレクトリ
`issues/<番号>/`）へは書かない。

`stamp` は実装計画が指す受け入れ条件の番号を読み、要求仕様書を 1 回読んで、条件一覧のハッシュ値の行を実装計画へ書く。同じ
読み出しから、番号ごとの条件の文を返す（担当は番号が意図した条件を指すかを、この文で確かめる）。

`pr-body` は設計と実装のプランの PR を作るステップで `gh pr create` の直前に打つ。push した head の要求仕様書から PR の本文
（要求仕様書へのリンクと `Refs`）を作って本文のファイルを置き換え、`--` の後のコマンドへ置き換わる。打つたびにリモートの head
と `gh` の作り先を照会し、手元の HEAD・`--remote` のリポジトリと違えば PR を作らずに止まる。
"""

from __future__ import annotations

import argparse
import contextlib
import os
import posixpath
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any, NoReturn, Optional

from ndf import cli, identity
from ndf.adapters import github, github_pulls
from ndf.adapters.git import Git, GitError
from ndf.adapters.github import GitHubError
from ndf.contracts import result, worker_paths
from ndf.core import branch_strategy, issue_docs, places, requirements_docs, tracker
from ndf.core.plan import review_units_decide
from ndf.core.requirements_decide import Doc, RequirementsError, needs_requirements
from ndf.domains.release import acceptance_ensure, acceptance_record
from ndf.domains.release.acceptance_record_decide import AcceptanceError
from ndf.progress import issue_values

TOOL = cli.tool_of(f"{__package__}.cli")
# GitHub CLI の作り先を決める環境変数（あれば `gh repo view` を打たない。`gh repo view` はこの値を読まない）
GH_REPO = identity.env_name("gh-repo")


def add_parsers(sub: Any) -> None:
    """`records requirements show`・`stamp` の引数を登録する。"""
    r = sub.add_parser("requirements").add_subparsers(dest="action", required=True)
    show = r.add_parser("show")
    show.add_argument("--issue", type=int, action="append", required=True, help="要求仕様書を読む Issue の番号（繰り返せる）")
    where = show.add_mutually_exclusive_group()
    where.add_argument("--ref", default=None, help="そのコミットかブランチのツリーだけを読む")
    add_release_options(show, where, "その対応の記録が指す本番へ入れた内容を読む")
    show.add_argument("--base", default=None, help="起点のベースブランチ（既定は設定のスプリントの PR のマージ先）")
    show.add_argument(
        "--out",
        type=Path,
        default=None,
        help="要求仕様書の本文の出力先ディレクトリ。本文は issue-<番号>-requirements.md の名前で保存し、出力ファイルの権限を 0600 にする",
    )
    show.set_defaults(handler=_show)
    stamp = r.add_parser("stamp")
    stamp.add_argument("--plan", required=True, help="条件一覧のハッシュ値の行を書く実装計画（作業場所の issues/<番号>/plan.md）")
    stamp.add_argument("--base", default=None, help="起点のベースブランチ（既定は設定のスプリントの PR のマージ先）")
    stamp.set_defaults(handler=_stamp)
    body = r.add_parser("pr-body")
    body.add_argument(
        "--issue", type=int, action="append", default=[], help="PR の対象の Issue の番号（繰り返せる。無ければ本文を変えない）"
    )
    body.add_argument("--mode", default="", help="工程の入力のモード（legacy-refactor なら本文を変えない。空は要求仕様書を求める）")
    body.add_argument("--branch", required=True, help="PR の head にするブランチ")
    body.add_argument("--remote", required=True, help="head を照会し、リンクのリポジトリにする git のリモートの名前")
    body.add_argument("--out", type=Path, required=True, help="置き換える PR の本文のファイル")
    body.add_argument("command", nargs=argparse.REMAINDER, help="-- の後に、本文を作った後に置き換わるコマンド")
    body.set_defaults(handler=_pr_body)


def add_release_options(p: argparse.ArgumentParser, where: Any, what: str) -> None:
    """`--release`（`where` の排他のグループに）・`--version`・`--unit` を登録する（`acceptance show` と共有する）。"""
    where.add_argument("--release", type=int, default=None, help=f"リリース記録の PR。{what}（--version と一緒に）")
    p.add_argument("--version", default=None, help="--release のリリース記録の値")
    p.add_argument("--unit", default=None, help="--release のリリースの単位の名前（単位が 2 つ以上のときだけ）")


class Stop(Exception):
    """結果 JSON の停止の種類と説明。"""

    def __init__(self, kind: str, detail: str, command: Optional[dict[str, Any]] = None) -> None:
        super().__init__(detail)
        self.kind = kind
        self.detail = detail
        # 打てば先へ進めるコマンド（結果の `next`。無ければ None）
        self.command = command


def _place(args: argparse.Namespace, root: Path) -> tuple[dict[str, Any], Path]:
    """`requirements_docs.lookup` が受ける読む場所（`Place` の項目）と、メインディレクトリ。ベースブランチを省けば設定から読む。

    メインディレクトリはリモート名と一緒に Git アダプターから受け取り、`--out` の保護（`requirement_folders`）にも使う。
    `--ref` と `--release` は起点のベースブランチを使わないので、設定を読まない（設定が無くても読める）。
    """
    git = Git(root)
    main, remote = git.main_and_remote()
    base = args.base
    if base is None and getattr(args, "ref", None) is None and getattr(args, "release", None) is None:
        try:
            base = branch_strategy.load(root).pr_target("sprint")
        except branch_strategy.StrategyError as exc:
            raise Stop("precondition", f"ベースブランチを決められない: {exc.reason}。--base を渡す") from None
    return {"root": root, "git": git, "repo": git.remote_repo(remote), "base": base, "remote": remote}, main


@contextlib.contextmanager
def _stops() -> Iterator[None]:
    """読み書きの失敗を `Stop` にする。要求仕様書の読み出しの失敗はそのまま通す。"""
    try:
        yield
    except worker_paths.EntryUnsafe as exc:
        raise Stop("precondition", f"{exc.name} を安全に読み書きできない（{exc.kind}）。権限を直して打ち直す") from None
    except (worker_paths.EntryError, OSError) as exc:
        raise Stop("precondition", f"読み書きできない: {exc}。権限を直して打ち直す") from None


def _stopped(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, RequirementsError):
        # 結果のコントラクトは、gaps を incomplete の停止にだけ許す
        gaps = {"gaps": exc.gaps} if exc.cause == "incomplete" else {}
        return result.stopped(TOOL, exc.cause, exc.detail, **gaps)
    assert isinstance(exc, Stop)
    return result.stopped(TOOL, exc.kind, exc.detail, next=exc.command)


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
        # 新旧の形が並んで残っていて新しい形を採った、などの注意。結果の `warnings` に載せ、どの照会が旧い形を無視したかを示す
        warnings: list[str] = []
        if args.release is not None:
            docs = release_requirements(args, place, warnings)
        else:
            got = requirements_docs.lookup(args.issue, ref=args.ref, **place)
            docs = requirements_docs.found_docs(args.issue, got)
            warnings.extend(got.warnings)
        written: dict[str, str] = {}
        if args.out is not None:
            with _stops():
                written = write_out(args.out, docs, requirement_folders(root, main, [doc.issue for doc in docs]))
    except (RequirementsError, Stop) as exc:
        return _stopped(exc)
    items = [_item(doc, written.get(doc.path)) for doc in docs]
    return result.result(TOOL, result.OK, f"要求仕様書を {len(items)} 本読んだ", items, warnings=list(dict.fromkeys(warnings)))


def hub_of(repo: str) -> github.GitHub:
    """`repo` の GitHub。テストが差し替える。"""
    return github.GitHub(repo, github.client())


def release_requirements(args: argparse.Namespace, place: dict[str, Any], warnings: Optional[list[str]] = None) -> list[Doc]:
    """リリース記録の PR `--release` の値 `--version`（・単位 `--unit`）の対応の記録が指す、本番へ入れた要求仕様書。

    `--version` が無い・記録が無いか編集されている・GitHub を読めないときは止まる。新旧の形を選んだ注意は `warnings` へ足す。"""
    if args.version is None:
        raise Stop("invalid", "--release には --version が要る")
    try:
        hub = hub_of(place["repo"])
        ensure = acceptance_ensure.ensure_of(place["root"], hub)
        mapped = acceptance_record.read_map(hub, args.release, args.version, args.unit, ensure)
    except AcceptanceError as exc:
        raise Stop("precondition", str(exc), exc.command) from None
    except GitHubError as exc:
        raise Stop("precondition", f"#{args.release} のリリース記録を読めない: {exc}") from None
    return acceptance_record.released_docs(place["git"], place["remote"], mapped, args.issue, place["repo"], warnings)


def requirement_folders(root: Path, main: Path, numbers: Sequence[int] = ()) -> list[Path]:
    """要求の正を置くディレクトリのうち、あるもの。

    作業場所とメインディレクトリの `issues/` と、`numbers` の Issue のディレクトリ（新しい形の要求仕様書の保存先
    `issues/<番号>/`）である。過去のバージョンを書き出して、利用者が保存した未コミットの要求仕様書を置き換えないため。
    """
    places = [issue_docs.folder(), *(posixpath.dirname(issue_docs.requirements_pair(n)[0]) for n in dict.fromkeys(numbers))]
    return [folder for folder in dict.fromkeys(top / place for top in (root, main) for place in places) if folder.is_dir()]


def out_name(doc: Doc) -> str:
    """`--out` へ書く名前。新しい形の要求仕様書はどれも `requirements.md` なので、番号を含む旧い形の名前にそろえる。"""
    return posixpath.basename(issue_docs.requirements_pair(doc.issue)[1])


def write_out(out: Path, docs: Sequence[Doc], sources: Sequence[Path]) -> dict[str, str]:
    """本文を `out` へ番号を含む名前（`out_name`）で、所有者だけが読める権限（0600）で書き、パスごとの書いた先を返す。

    2 本以上が同じ名前になるなら、1 本も書かずに止まる（後の本文が先の本文を上書きしないため）。

    `out` は信頼できる祖先のリンク（macOS の `/var`→`/private/var` など）を解いて 1 回だけ開き（`open_or_create`）、開いた記述子が `sources`（要求の正を置くディレクトリ）のどれかと同じディレクトリなら、1 本も
    書かずに止まる（過去の内容で未コミットの要求仕様書を置き換えないため）。ほかの利用者が中の名前を作れず差し替えられない
    ことと、すべての書き先がリンク・ディレクトリ・特殊ファイルでないことを、1 本目を書く前に確かめる。返す前に、書いた名前と
    祖先が差し替えられないことを確かめる（後の処理はパスから開き直すため）。
    """
    with worker_paths.open_or_create(out) as wd:
        here = worker_paths.dir_id(wd)
        for folder in sources:
            st = os.stat(folder)
            if (st.st_dev, st.st_ino) == here:
                raise Stop("precondition", f"--out の {out} は要求仕様書を置くディレクトリ {folder} なので書かない。別の出力先を渡す")
        worker_paths.check_unshared(wd)
        names = {doc.path: out_name(doc) for doc in docs}
        if len(set(names.values())) != len(names) or len(names) != len(docs):
            raise Stop("invalid", f"--out へ書く名前が重なる（{'・'.join(sorted(names.values()))}）。番号を 1 回ずつ渡して実行する")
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
        place, _ = _place(args, root)
        del place["root"]
        items = stamp_plan(root, args.plan, **place)
    except (RequirementsError, Stop) as exc:
        return _stopped(exc)
    return result.result(TOOL, result.OK, f"{args.plan} に受け入れ条件のハッシュ値を書いた（条件 {len(items)} 件）", items)


def _not_a_plan(detail: str) -> NoReturn:
    raise Stop("invalid", f"{detail}。作業場所の issues/<番号>/ の実装計画（plan.md）を渡す")


def _plan_name(root: Path, plan: str) -> tuple[Path, str, str]:
    """`plan`（作業場所の根からの相対か絶対のパス）の親のディレクトリ・親の名前（Issue のディレクトリ）・実装計画の形のファイル名。形が違えば止まる。

    親が作業場所の `issues/<親の名前>/` かは、`_check_parent` が開いた Issue のディレクトリの記述子と突き合わせて確かめる。
    """
    given = Path(plan) if Path(plan).is_absolute() else root / plan
    if not issue_docs.plan_issues(f"{issue_docs.folder()}/{given.parent.name}/{given.name}"):
        _not_a_plan(f"{plan} は実装計画の名前でない")
    return given.parent, given.parent.name, given.name


def _check_parent(root: Path, plan: str, parent: Path, wd: worker_paths.WorkDir) -> None:
    """渡したパスの親を OS に引かせ、開いた作業場所の Issue のディレクトリ（`wd`）と同じディレクトリでなければ止まる。

    文字列の上で `..` を打ち消さないので、無いディレクトリを経たパス（`no-such-parent/../issues/7/...`）は受けない。
    """
    try:
        st = os.stat(parent)
    except OSError:
        _not_a_plan(f"{plan} の親のディレクトリを開けない")
    if (st.st_dev, st.st_ino) != worker_paths.dir_id(wd):
        _not_a_plan(f"{plan} は作業場所 {root} の {issue_docs.folder()}/{parent.name}/ の直下に無い")


def stamp_plan(root: Path, plan: str, *, git: Git, repo: str, base: str, remote: str) -> list[dict[str, Any]]:
    """実装計画 `plan` のハッシュ値の行を、1 回の読み出しから作った条件一覧のハッシュ値で書き直し、指す条件ごとの文を返す。

    実装計画は作業場所の `issues/<番号の並び>/` の通常ファイルで、パスが実装計画の形で「レビューの単位」のセクションを持つものだけを受ける。
    条件を指す Issue の番号がディレクトリの番号と 1 つも重ならない計画も受けない（どれも `invalid`。何も書かない）。
    単位の表がどの条件も指さなければ、ディレクトリの番号のハッシュ値を書く。条件の範囲は、要求仕様書を読んで端を条件の数に
    照らしてから展開する。置き換える直前に読み直し、最初に読んだ内容と違えば何も書かずに `precondition` で止まる。
    置き換えは `write_file`（同じディレクトリの一時ファイルから `os.replace`）で行う。変えるのはハッシュ値の行だけである。
    """
    parent, issue_dir, name = _plan_name(root, plan)
    path = f"{issue_docs.folder()}/{issue_dir}/{name}"
    numbers = issue_docs.plan_issues(path)
    with (
        _stops(),
        worker_paths.open_resolved(root) as top,
        worker_paths.open_existing_subdir(top, issue_docs.folder()) as issues,
        worker_paths.open_existing_subdir(issues, issue_dir) as wd,
    ):
        _check_parent(root, plan, parent, wd)
        worker_paths.check_unshared(issues)
        worker_paths.check_unshared(wd)
        raw = worker_paths.read_bytes(wd, name, trusted=True)
        if raw is None:
            _not_a_plan(f"{plan} が無い")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            _not_a_plan(f"{plan} を UTF-8 で読めない")
        # 見出しの確かめ・表の読み出し・ハッシュ値の行の置き換えは、この 1 回の解析を使い回す
        parsed = review_units_decide.parse_plan(text)
        try:
            cited = review_units_decide.cited_criteria(review_units_decide.PlanDoc(path, numbers, text), parsed)
        except review_units_decide.UnitsUnreadable as exc:
            _not_a_plan("・".join(exc.reasons))
        issues = sorted({issue for issue, _ in cited}) or sorted(numbers)  # 範囲は展開しない
        if not numbers & set(issues):
            _not_a_plan(f"{plan} の単位の表は、ディレクトリの Issue（#{'・#'.join(map(str, sorted(numbers)))}）の条件を指さない")
        docs = {doc.issue: doc for doc in requirements_docs.find(issues, root=root, git=git, repo=repo, base=base, remote=remote)}
        lacking = [_span_text(issue, span) for issue, span in cited if span.start < 1 or span.stop - 1 > len(docs[issue].criteria)]
        if lacking:
            _not_a_plan(f"{plan} が指す条件 {'・'.join(lacking)} は要求仕様書に無い")
        new = review_units_decide.stamped(text, {issue: docs[issue].criteria_digest for issue in issues}, parsed)
        if worker_paths.read_bytes(wd, name, trusted=True) != raw:
            raise Stop("precondition", f"{plan} が読んだ後に変わったので書かない。打ち直す")
        if new != text:
            worker_paths.write_file(wd, name, new)
    return [_criterion(docs[issue], n) for issue, n in review_units_decide.expand_spans(cited)]


def _span_text(issue: int, span: range) -> str:
    last = span.stop - 1
    return f"#{issue}:{span.start}" if last == span.start else f"#{issue}:{span.start}〜{last}"


def _criterion(doc: Doc, number: int) -> dict[str, Any]:
    c = doc.criteria[number - 1]
    return {"issue": doc.issue, "number": c.number, "text": c.text, "path": doc.path, "criteria_digest": doc.criteria_digest}


def remote_head(git: Git, remote: str, branch: str) -> Optional[str]:
    """リモートのブランチの head（`Git.remote_head`。ブランチが無ければ None）。照会できなければ止まる。テストが差し替える。"""
    try:
        return git.remote_head(remote, branch)
    except GitError as exc:
        raise Stop("precondition", f"{exc}。リモートに届くか確かめて打ち直す") from None


def gh_repo_view(root: Path) -> str:
    """GitHub CLI の既定の作り先（`github_pulls.default_repo`）。調べられなければ止まる。テストが差し替える。"""
    try:
        return github_pulls.default_repo(root, GitHubError)
    except GitHubError as exc:
        raise Stop("precondition", f"{exc}。`gh repo set-default` で設定して打ち直す") from None


def exec_next(argv: Sequence[str]) -> None:
    """続きのコマンドへ置き換わる（戻らない）。テストが差し替える。"""
    os.execvp(argv[0], list(argv))


def _repo_name(value: str) -> str:
    """`[<ホスト>/]<所有者>/<リポジトリ>` の所有者とリポジトリ（大文字と小文字を区別しない比較のため小文字）。"""
    return "/".join(value.strip().lower().split("/")[-2:])


def _checked_docs(args: argparse.Namespace, root: Path, issues: Sequence[int]) -> tuple[list[Doc], str]:
    """push した head の要求仕様書と、リンクのリポジトリ。head・作り先・作業場所が食い違えば止まる。"""
    git = Git(root)
    repo = git.remote_repo(args.remote)
    head = git.rev_parse("HEAD")
    tip = remote_head(git, args.remote, args.branch)
    if tip != head:
        detail = f"{args.remote} の {args.branch} の head（{tip or '無し'}）が作業場所の HEAD（{head}）と違う。手元とリモートをそろえて push してから打ち直す"
        raise Stop("precondition", detail)
    target = os.environ.get(GH_REPO) or gh_repo_view(root)
    if _repo_name(target) != _repo_name(repo):
        detail = f"gh の作り先 {target} が {args.remote} のリポジトリ {repo} と違う。`gh repo set-default {repo}` か {GH_REPO} でそろえて打ち直す"
        raise Stop("precondition", detail)
    docs = requirements_docs.find(issues, ref=head, root=root, git=git, repo=repo, base="", remote=args.remote)
    held = requirements_docs.worktree_candidates(root, frozenset(issues))
    changed = [doc.path for doc in docs if held.get(doc.path) != doc.body.encode("utf-8")]
    if changed:
        raise Stop("precondition", f"作業場所の {'・'.join(changed)} が head（{head}）の内容と違う。コミットして push してから打ち直す")
    return docs, repo


def _redmine_cfg(root: Path) -> Optional[tracker.RedmineConfig]:
    """作業場所のメインディレクトリの設定が `redmine` ならその設定、ほかは None。設定の誤りは `Stop`（invalid。#5418）。

    メインディレクトリは `.git` の配置から求め、git を起動しない（`places.layout_main_dir`）。"""
    try:
        main = places.layout_main_dir(root)
    except places.PlaceError as exc:
        raise Stop("precondition", f"メインディレクトリを求められない: {exc}") from None
    if tracker.kind_of(main) != tracker.REDMINE:
        return None
    try:
        return tracker.redmine_config(main, os.environ)
    except tracker.ConfigError as exc:
        raise Stop("invalid", f"Redmine の設定の誤り: {exc}。設定を直して、もう一度実行する") from None


def _pr_body(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    """push した head の要求仕様書から PR の本文を作って `--out` を置き換え、`--` の後のコマンドへ置き換わる。

    `--issue` が無いか `--mode` が `legacy-refactor` なら、何も読まず書かない。止まるときは `--out` を書かず、続きを打たない。
    """
    issues = list(dict.fromkeys(args.issue))
    rest = args.command[1:] if args.command[:1] == ["--"] else args.command
    wrote = bool(issues) and needs_requirements(args.mode)
    if wrote:
        try:
            docs, repo = _checked_docs(args, root, issues)
            cfg = _redmine_cfg(root)
            with _stops(), worker_paths.open_or_create(args.out.parent) as wd:
                worker_paths.check_writable(wd, args.out.name)
                worker_paths.write_file(wd, args.out.name, issue_values.requirements_refs(docs, issues, repo, cfg), private=True)
                worker_paths.check_unshared(wd, args.out.name)
        except (RequirementsError, Stop) as exc:
            return _stopped(exc)
    if rest:
        try:
            exec_next(rest)
        except OSError as exc:
            return result.stopped(TOOL, "precondition", f"続きのコマンド {rest[0]} へ置き換われなかった（{exc}）")
    summary = (
        f"{args.out} を要求仕様書の参照にした"
        if wrote
        else f"{args.out} を変えなかった（対象の Issue が無いか、要求仕様書を持たないモード）"
    )
    return result.result(TOOL, result.OK, summary)
