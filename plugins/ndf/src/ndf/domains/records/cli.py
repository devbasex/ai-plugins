"""`ndf records` のサブコマンド（記録: 確定仕様化・引継ぎ・用語集・使用量・MVV）。

    ndf records glossary render [--check]          # 用語集の文書をコンテキストごとのファイルと索引に作る
    ndf records glossary meanings                  # 意味の説明に残った廃止した語
    ndf records glossary sources                   # 出所が無いファイルを指す語
    ndf records docs build [--check]               # 文書の断片（docs/<対象>/fragments/）から文書を組み立て、断片の無いモジュール・工程を知らせる
    ndf records docs split <文書>...                # 組み立てた形の文書を断片へ分ける（断片の形へ移すとき）。元に戻らない文書は分けずに理由を出す
    ndf records docs guard --base <ref> --head <ブランチ>  # まとめの文書を版上げで組み立てる設定で、ふだんの PR がまとめの文書を変えたら止まる
    ndf records docs html <ディレクトリ> --out <出力> [--include <パターン>]... [--title <題>] [--version <値>]
                          [--source-url <URL>] [--mermaid <コマンド>] [--mermaid-store <保存先>]   # 文書を目次と図つきの HTML のサイトにする（#6172）
    ndf records spec finalize --spec <F>... [--remove <設計>...] [--source-of <語>=<F>...] [-m <件名>]
    ndf records handoff check <文書> [--trim --history <退避先>]   # 頭書き・セクションの形・run と supervisor の状態の写し・大きさを確かめる
    ndf records handoff list                       # 生きている引継ぎ文書（.ndf/handoff/ の直下）の目的・最後の更新を並べる
    ndf records theme check <パス>...              # テーマの文書（theme.md）を読み、欠けた部品・知らない見出し・重なった ID を返す（止めない）
    ndf records usage stop                         # SubagentStop の hook の入力（標準入力）を使用量ログへ 1 行書く
    ndf records usage report --since <日付> --until <日付>   # JST の日付の期間の合計と閉じた課題の数
    ndf records usage graphql [--hours <時間>]      # GitHub の GraphQL の点数の用途ごとの合計を、多い順に並べる（既定は直近 24 時間）
    ndf records mvv current --base <ブランチ> [--allow-mismatch]   # ベースブランチの承認済みの MVV を読み、本文をファイルに書く
    ndf records design check [--result <F>] (<ファイル>... | --base <ブランチ> [--remote <名前>])
                                                   # 番号の無い「人へ残す判断」の行を止める設計の検査（#2912）
    ndf records gws-check                          # gws の認証を確かめる
    ndf records reading prompt --file <JSON>       # 読み手役への指示

どのサブコマンドも今の位置（`--cwd`。既定はカレントディレクトリ）のリポジトリを対象にする。
"""

from __future__ import annotations

import argparse
import contextlib
import errno
import json
import os
import secrets
import shlex
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable


from ndf import cli
from ndf.adapters import github as github_mod
from ndf.adapters import github_points
from ndf.adapters.git import Git, GitError
from ndf.contracts import result
from ndf.domains.records import (
    assembled,
    design_check,
    doc_parts,
    doc_site,
    glossary,
    gws,
    handoff,
    issues_cmd,
    mvv,
    reading,
    spec,
    theme,
    usage,
)
from ndf.core import start_point
from ndf.domains.records import doc_parts_decide as dpd
from ndf.domains.records import doc_site_decide
from ndf.domains.records import glossary_decide as gd
from ndf.domains.records import spec_decide as sd
from ndf.domains.records.mvv_decide import State
from ndf.safe_read import open_regular

TOOL = cli.tool_of(__name__)


def _root(args: argparse.Namespace) -> Path:
    where = args.cwd if args.cwd is not None else Path.cwd()
    return Git(where).toplevel()


def _hub(root: Path, remote: str | None = None, repo: str | None = None) -> github_mod.GitHub:
    """`root` のリモート（`remote` を省けば解く）の GitHub。解き済みのリモート名を渡すと解き直さず、そのリモートの
    `<所有者>/<リポジトリ>`（`repo`）も渡すと URL を読み直さない。"""
    return _repo_hub(repo if repo is not None else Git(root).remote_repo(remote))


def _repo_hub(repo: str) -> github_mod.GitHub:
    return github_mod.GitHub(repo, github_mod.client())


def _stdin_json() -> Any:
    try:
        return json.loads(sys.stdin.read() or "null")
    except json.JSONDecodeError:  # noqa: NDF401 利用者の入力: 読めない入力は無いものとして呼び手が止める
        return None


def _glossary_meanings(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    found = glossary.check_meanings(root)
    if found:
        return result.stopped(TOOL, "check_failed", f"意味の説明に廃止した語が {len(found)} 件ある", items=found)
    return result.result(TOOL, result.OK, "意味の説明に廃止した語は無い")


def _glossary_sources(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    found = glossary.check_sources(root)
    if found:
        return result.stopped(TOOL, "check_failed", f"出所が無いファイルを指す語が {len(found)} 件ある", items=found)
    return result.result(TOOL, result.OK, "出所が無いファイルを指す語は無い")


def _glossary_render(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    try:
        differ = glossary.render(root, args.check)
    except gd.RenderError as exc:
        items = [{"context": cid, "lines": n} for cid, n in sorted(exc.over.items())]
        return result.stopped(TOOL, "check_failed", str(exc), items=items)
    if args.check and differ:
        return result.stopped(TOOL, "check_failed", f"用語集の文書が SSOT と違う: {len(differ)} 件", items=differ)
    verb = "今と違う" if args.check else "書いた"
    return result.result(TOOL, result.OK, f"用語集の文書: {verb}ファイル {len(differ)} 件", differ)


def _docs_build(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    built = doc_parts.build_docs(root, args.check)
    missing = doc_parts.uncovered(root)
    if missing:
        return result.stopped(TOOL, "check_failed", f"断片の無いモジュール・工程が {len(missing)} 件ある", items=missing)
    verb = "組み立てられる" if args.check else "組み立てた"
    return result.result(TOOL, result.OK, f"文書の断片から{verb}文書: {len(built)} 本", built)


def _docs_split(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    written: list[dict[str, str]] = []
    refused: list[dict[str, str]] = []
    for doc in args.documents:
        try:
            written += doc_parts.split_doc(root, doc)
        except dpd.PartsError as exc:  # 分けられない文書は理由を出し、ほかの文書は分ける
            refused.append({"path": doc, "reason": str(exc)})
    if refused:
        return result.stopped(
            TOOL, "check_failed", f"分けなかった文書が {len(refused)} 本ある（断片は {len(written)} 個書いた）", items=refused
        )
    return result.result(TOOL, result.OK, f"文書を断片へ分けた: {len(written)} 個", written)


def _docs_guard(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    found = assembled.guard(root, args.base, args.head)
    if found:
        return result.stopped(TOOL, "check_failed", f"ふだんの PR がまとめの文書を {len(found)} 本変えた", items=found)
    return result.result(TOOL, result.OK, "まとめの文書を変えていない（か、版上げの PR・戻す PR・まとめの文書を追跡しない設定）")


def _docs_html(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    diagrams = doc_site.Diagrams(tuple(shlex.split(args.mermaid)), args.mermaid_store)
    source = doc_site.Source(
        args.src if args.src.is_absolute() else Path.cwd() / args.src,
        tuple(args.include) if args.include else doc_site.DEFAULT_INCLUDE,
        diagrams,
    )
    stamp = doc_site_decide.Stamp(args.title, args.version, args.source_url)
    written = doc_site.build_site(root, source, args.out, stamp)
    summary = f"文書の HTML: {len(written)} ページを {args.out} へ書いた（図: 描いた {diagrams.drawn} 枚・使い回した {diagrams.reused} 枚）"
    return result.result(TOOL, result.OK, summary, written, {"drawn": diagrams.drawn, "reused": diagrams.reused})


def _spec(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    try:
        overrides = sd.parse_overrides(args.source_of)
        paths = spec.finalize(root, args.spec, args.remove, overrides)
    except sd.SourceError as exc:
        items = [{"term": t, "reason": "missing"} for t in exc.missing]
        items += [{"term": t, "reason": "ambiguous", "files": f} for t, f in exc.ambiguous.items()]
        return result.stopped(TOOL, "precondition", str(exc), items=items)
    except gd.RenderError as exc:
        return result.stopped(TOOL, "check_failed", str(exc))
    except (ValueError, OSError) as exc:
        return result.stopped(TOOL, "precondition", str(exc))
    items = [{"path": p} for p in paths]
    if args.message is None:
        return result.result(TOOL, result.OK, f"確定仕様化: コミットに入れるパス {len(paths)} 件", items)
    sha = spec.commit(root, paths, args.message)
    return result.result(TOOL, result.OK, f"確定仕様化をコミットした: {len(paths)} 件", items, {"commit": sha})


def _handoff(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    moved: list[str] = []
    # 相対パスは対象のリポジトリ（--cwd）の根から解く。呼び出し元の同名の文書を読み書きしない
    path = root / args.path.expanduser()
    try:
        if args.trim:
            if args.history is None:
                return result.stopped(TOOL, "invalid", "--trim には --history が要る")
            moved = handoff.trim_file(path, root / args.history.expanduser())
        report = handoff.check_file(path, root, handoff.body_limits())
    except OSError as exc:
        return result.stopped(TOOL, "precondition", f"引継ぎ文書を読み書きできない: {exc}")
    metrics = {"lines": report.lines, "bytes": report.bytes}
    items = [{"violation": v} for v in report.violations] + [{"missing_path": p} for p in report.missing_paths]
    items += [{"moved": h} for h in moved]
    if not report.passed:
        detail = f"引継ぎ文書が通らない: 違反 {len(report.violations)} 件・無いパス {len(report.missing_paths)} 件"
        return result.stopped(TOOL, "check_failed", detail, items=items, metrics=metrics)
    return result.result(TOOL, result.OK, "引継ぎ文書は通った", items, metrics)


def _handoff_list(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    folder = handoff.memo_folder(root)
    try:
        memos = handoff.list_memos(folder)
    except OSError as exc:
        return result.stopped(TOOL, "precondition", f"引継ぎ文書を読めない: {exc}")
    return result.result(TOOL, result.OK, f"生きている引継ぎ文書: {len(memos)} 本（{folder}）", memos)


def _theme_check(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    # 相対パスは対象のリポジトリ（--cwd）の根から解く（引継ぎ文書と同じ）
    try:
        themes = theme.check(root, [root / p.expanduser() for p in args.paths])
    except (OSError, UnicodeDecodeError) as exc:
        return result.stopped(TOOL, "precondition", f"テーマの文書を読めない: {exc}")
    gaps = sum(1 for t in themes if t.missing or t.unknown or t.invalid)
    dups = sum(1 for t in themes if t.duplicate_of is not None)
    detail = f"テーマ {len(themes)} 件: 形の違う文書 {gaps} 件・重なった ID {dups} 件"
    return result.result(TOOL, result.OK, detail, [t.as_item() for t in themes])


def _usage_stop(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    payload = _stdin_json()
    warnings: list[dict[str, Any]] = []
    row = usage.record_subagent(payload if isinstance(payload, dict) else {}, warnings=warnings)
    # hook を落とさない（書けなかった理由は標準エラーへ出した）
    summary = "使用量の使用量ログへ書いた" if row else "使用量の使用量ログへ書かなかった"
    return result.result(TOOL, result.OK, summary, ([row] if row else []) + warnings)


def _usage_report(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    try:
        path = usage.usage_log_path()
    except LookupError as exc:
        return result.stopped(TOOL, "precondition", str(exc))
    hub = _hub(root)
    got = usage.report(path, args.since, args.until, lambda q: usage.closed_count(hub, q))
    return result.result(TOOL, result.OK, f"使用量: {got['since']}..{got['until']}", [got])


def _usage_graphql(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    rows = github_points.totals(github_points.state_folder(), datetime.now(UTC) - timedelta(hours=args.hours))
    points, requests, refused = (sum(row[key] for row in rows) for key in ("points", "request_count", "refused"))
    summary = f"直近 {args.hours} 時間の GraphQL の点数: 合計 {points}（要求 {requests} 回、うち上限で断られた {refused} 回）"
    return result.result(TOOL, result.OK, summary, rows)


def _base_mvv(root: Path, base: str, allow_mismatch: bool = False) -> mvv.Snapshot:
    """ベースブランチ `base` を取得し、その MVV を読む（`mvv.current`）。取得できなければ `GitError`。"""
    g = Git(root)
    remote = g.remote()
    # 取得先の参照まで指定して取得する。別のブランチだけを clone した作業場所でも、直前にリモートで承認された MVV を読む
    g.fetch_branch_or_raise(remote, base)
    return mvv.current(root, f"refs/remotes/{remote}/{base}", allow_mismatch=allow_mismatch)


def _mvv_current(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    try:
        snap = _base_mvv(root, args.base, args.allow_mismatch)
    except GitError as exc:
        return result.stopped(TOOL, "precondition", f"MVV を読むベースブランチを取得できない: {exc}")
    except (mvv.MvvError, OSError) as exc:
        return result.stopped(TOOL, "precondition", str(exc))
    out: dict[str, Any] = {"state": snap.state}
    if snap.state == State.APPROVED:
        out |= {"version": snap.version, "sha256": snap.sha256, "path": str(snap.path)}
        out |= {"principles_path": str(snap.principles_path), "items": list(snap.items)}
    warnings = [mvv.mismatch_detail(snap.blobs)] if snap.state == State.MISMATCH else []
    return result.result(TOOL, result.OK, f"{args.base} の MVV: {snap.state}", outputs={"mvv": out}, warnings=warnings)


def _gws_check(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    try:
        status = gws.auth_status()
    except gws.GwsError as exc:
        return result.stopped(TOOL, "precondition", str(exc))
    if not gws.authenticated(status):
        return result.stopped(TOOL, "precondition", "gws は未認証（クライアントの設定だけがあり、トークンが無い）")
    return result.result(TOOL, result.OK, "gws は認証済み")


def _reading_prompt(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    try:
        # 相対パスは対象のリポジトリ（--cwd）の根から解く（引継ぎ文書と同じ）
        entry = json.loads((root / args.file.expanduser()).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return result.stopped(TOOL, "precondition", f"入力の JSON を読めない: {exc}")
    try:
        return result.result(TOOL, result.OK, "読み手役への指示を作った", metrics={"prompt": reading.prompt(entry)})
    except reading.ReadingInvalid as exc:
        return result.stopped(TOOL, "invalid", f"入力の形が違う: {exc}", items=[{"error": str(exc)}])


def _add_reading(sub: Any) -> None:
    r = sub.add_parser("reading").add_subparsers(dest="action", required=True)
    a = r.add_parser("prompt")
    a.add_argument("--file", type=Path, required=True, help="入力の JSON のファイル")
    a.set_defaults(handler=_reading_prompt)


def _add_spec(sub: Any) -> None:
    s = sub.add_parser("spec").add_subparsers(dest="action", required=True).add_parser("finalize")
    s.add_argument("--spec", action="append", default=[], required=True, help="溶かした先の確定仕様（複数可）")
    s.add_argument("--remove", action="append", default=[], help="消す設計（複数可）")
    s.add_argument("--source-of", action="append", default=[], help="<語>=<ファイル> で語の SSOT を明示する")
    s.add_argument("-m", "--message", default=None, help="コミットの件名。無ければコミットせずパスだけを出す")
    sub.choices["spec"].set_defaults(handler=_spec)


def _add_handoff(sub: Any) -> None:
    actions = sub.add_parser("handoff").add_subparsers(dest="action", required=True)
    h = actions.add_parser("check")
    h.add_argument("path", type=Path)
    h.add_argument("--trim", action="store_true", help="テンプレートに無いセクションを退避先へ移してから確かめる")
    h.add_argument("--history", type=Path, default=None, help="退避先（--trim のとき要る）")
    h.set_defaults(handler=_handoff)
    actions.add_parser("list", help="生きている引継ぎ文書の目的・最後の更新を並べる").set_defaults(handler=_handoff_list)


def _add_theme(sub: Any) -> None:
    t = sub.add_parser("theme").add_subparsers(dest="action", required=True).add_parser("check")
    t.add_argument("paths", nargs="+", type=Path, metavar="パス", help="theme.md かその上のディレクトリ（下の theme.md をすべて読む）")
    t.set_defaults(handler=_theme_check)


def _add_usage(sub: Any) -> None:
    u = sub.add_parser("usage").add_subparsers(dest="action", required=True)
    u.add_parser("stop").set_defaults(handler=_usage_stop)
    r = u.add_parser("report")
    r.add_argument("--since", type=date.fromisoformat, required=True)
    r.add_argument("--until", type=date.fromisoformat, required=True)
    r.set_defaults(handler=_usage_report)
    g = u.add_parser("graphql")
    g.add_argument("--hours", type=int, default=24, help="今からさかのぼって数える時間（既定は 24）")
    g.set_defaults(handler=_usage_graphql)


def _add_mvv(sub: Any) -> None:
    m = sub.add_parser("mvv").add_subparsers(dest="action", required=True)
    current = m.add_parser("current")
    current.add_argument("--base", required=True, help="ベースブランチ")
    current.add_argument("--allow-mismatch", action="store_true", help="本文が承認の記録と合わなくても止まらず、警告を付けて状態だけを返す")
    current.set_defaults(handler=_mvv_current)


def _write_result(dest: Path, root: Path, inputs: list[str], text: str) -> str | None:
    """`--result` の `dest` へ `text` を書く。書けないときは書かずに理由を返す（書けたら None）。

    親のディレクトリを 1 度だけ開いて記述子に固定し、以後の確かめと書き込みはすべてその記述子からの名前で行う（途中の階層が
    差し替えられても、確かめた場所と書く場所がずれない）。末尾の名前はリンクをたどらずに開き、開いた記述子で確かめる。
    シンボリックリンクと通常ファイルでないものは書かない。検査した文書と同じファイルは書かない（未コミットの本文を消さない）。
    既にあるファイルは、前の検査の結果（`tool` がこの CLI の結果 JSON）だけを置き換える（プランが同じ保存先を打ち直すため）。
    書き込みは、同じディレクトリに所有者だけが読める（0600）一時ファイルを排他的に作り、名前の置き換えで差し替える。既にある
    ファイルを切り詰めないので、確かめた後に名前が差し替えられても、別のファイルの中身は消えない。結果には設計文書の行の
    原文が入るので、置き換えた後のファイルも 0600 になる。
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    dfd = os.open(dest.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        refused = _existing_refusal(dfd, dest, root, inputs)
        if refused is not None:
            return refused
        tmp = f".{dest.name}.{secrets.token_hex(8)}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dfd)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                os.fchmod(f.fileno(), 0o600)
                f.write(text)
            os.replace(tmp, dest.name, src_dir_fd=dfd, dst_dir_fd=dfd)
        except BaseException:
            with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 書けなかった一時ファイルの後始末。元の失敗を上げる
                os.unlink(tmp, dir_fd=dfd)
            raise
        return None
    finally:
        os.close(dfd)


def _existing_refusal(dfd: int, dest: Path, root: Path, inputs: list[str]) -> str | None:
    """固定したディレクトリ `dfd` の `dest.name` が、置き換えてよいもの（無いか、前の検査の結果）か。開いた記述子で確かめる。"""
    try:
        fd = open_regular(dest.name, dir_fd=dfd)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無ければ置き換えてよい
        return None
    except OSError as exc:
        if exc.errno == errno.EINVAL:
            return f"--result の {dest} は通常ファイルでないので書かない"
        # ELOOP（シンボリックリンク）と、開けないもの
        return f"--result の {dest} はシンボリックリンクか開けないファイルなので書かない"
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        same = _same_input(root, inputs, st)
        if same is not None:
            return f"--result に検査する文書 {same} を指定した（検査結果で本文を上書きしない）"
        try:
            prev = json.loads(f.read().decode("utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            prev = None
    if not (isinstance(prev, dict) and prev.get("tool") == TOOL):
        return f"--result の {dest} は前の検査結果でない既存のファイルなので上書きしない"
    return None


def _same_input(root: Path, inputs: list[str], st: os.stat_result) -> str | None:
    """`inputs` のうち、`st` と同じファイル（デバイスと inode が一致）を指す最初のパス。無ければ None。"""
    for p in inputs:
        with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 調べられない文書は同じファイルとみなさない
            other = os.stat(root / p)
            if (other.st_dev, other.st_ino) == (st.st_dev, st.st_ino):
                return p
    return None


def _design_check(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    """ファイルか `--base` のどちらか一方で対象を集めて検査し、`--result` があれば同じ結果をそのファイルへも書く。"""
    if bool(args.files) == (args.base is not None):
        return result.stopped(TOOL, "invalid", "検査するファイルか --base のどちらか一方を渡す")
    try:
        if args.files:
            targets = design_check.from_files(root, args.files)
        else:
            targets = design_check.from_base(root, args.base, args.remote if args.remote is not None else Git(root).remote())
    except design_check.DesignCheckError as exc:
        targets = []
        out = result.stopped(TOOL, "precondition", str(exc))
    else:
        out = design_check.check(targets)
    if args.result is not None:
        inputs = [*args.files, *(t.path for t in targets)]
        refused = _write_result(args.result, root, inputs, json.dumps(out, ensure_ascii=False) + "\n")
        if refused is not None:
            return result.stopped(TOOL, "invalid", refused)
    return out


def _add_design(sub: Any) -> None:
    d = sub.add_parser("design").add_subparsers(dest="action", required=True)
    c = d.add_parser("check")
    c.add_argument("files", nargs="*", metavar="ファイル", help="全行を検査するファイル（名前を問わない。--base とどちらか一方）")
    c.add_argument("--base", default=None, help="マージ先のブランチ名。分岐点からの差分の設計成果物の、変えた行を検査する")
    c.add_argument(start_point.REMOTE_OPTION, default=None, help=f"起点のリモート名（既定は {start_point.WORKTREE_REMOTE}）")
    c.add_argument("--result", type=Path, default=None, help="標準出力と同じ結果を書くファイル")
    c.set_defaults(handler=_design_check)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=f"ndf {TOOL}")
    p.add_argument("--cwd", type=Path, default=None, help="対象のリポジトリの中の位置（既定はカレントディレクトリ）")
    sub = p.add_subparsers(dest="command", required=True)
    g = sub.add_parser("glossary").add_subparsers(dest="action", required=True)
    render = g.add_parser("render")
    render.add_argument("--check", action="store_true", help="書かずに、今と違うファイルを出す")
    render.set_defaults(handler=_glossary_render)
    g.add_parser("meanings").set_defaults(handler=_glossary_meanings)
    g.add_parser("sources").set_defaults(handler=_glossary_sources)
    d = sub.add_parser("docs").add_subparsers(dest="action", required=True)
    build = d.add_parser("build")
    build.add_argument("--check", action="store_true", help="書かずに、組み立てられるかと断片の無いモジュール・工程を見る")
    build.set_defaults(handler=_docs_build)
    split = d.add_parser("split")
    split.add_argument("documents", nargs="+", metavar="文書", help="分ける文書（docs/<対象>/<文書のパス>.md）")
    split.set_defaults(handler=_docs_split)
    guard = d.add_parser("guard")
    guard.add_argument("--base", required=True, help="PR のマージ先の ref（<リモート>/<マージ先のブランチ>）")
    guard.add_argument("--head", required=True, help="PR のブランチの名前（版上げの PR・戻す PR を見分ける）")
    guard.set_defaults(handler=_docs_guard)
    html = d.add_parser("html")
    html.add_argument("src", type=Path, metavar="ディレクトリ", help="文書（.md）を置いたディレクトリ")
    html.add_argument("--out", type=Path, required=True, help="HTML を書くディレクトリ")
    html.add_argument("--include", action="append", default=[], help="変換する文書の gitignore の形のパターン（何度でも。既定は **/*.md）")
    html.add_argument("--title", default="文書", help="サイトの題")
    html.add_argument("--version", default="", help="見出しの帯に出すバージョン（コミットなど）")
    html.add_argument(
        "--source-url",
        default="",
        help="SSOT のパスと入力の外へのリンクの前に付ける URL（例 https://github.com/<所有者>/<名前>/blob/<コミット>）",
    )
    html.add_argument("--mermaid", default="", help="mermaid の図を SVG に描くコマンド（-i・-o・-I を足して打つ。省けば図の元を残す）")
    html.add_argument(
        "--mermaid-store",
        type=Path,
        help="描いた SVG の保存先。図の元・図の id・描くコマンド（package.json で分かるバージョンを含む）が同じ図は描かずに使い回す（省けば毎回描く）。"
        "コマンドに渡す設定ファイルの中身は見ないので、中身を変えたら保存先を変える",
    )
    html.set_defaults(handler=_docs_html)
    _add_spec(sub)
    _add_handoff(sub)
    _add_theme(sub)
    _add_usage(sub)
    _add_mvv(sub)
    _add_design(sub)
    _add_reading(sub)
    issues_cmd.add_parsers(sub)
    sub.add_parser("gws-check").set_defaults(handler=_gws_check)
    return p


def _run(args: argparse.Namespace) -> dict[str, Any]:
    try:
        root = _root(args)
        handler: Callable[[argparse.Namespace, Path], dict[str, Any]] = args.handler
        return handler(args, root)
    except GitError as exc:
        return result.stopped(TOOL, "precondition", f"リポジトリを読めない: {exc}")
    except glossary.GlossaryError as exc:
        return result.stopped(TOOL, "precondition", str(exc))
    except dpd.PartsError as exc:
        return result.stopped(TOOL, "precondition", str(exc))
    except doc_site.SiteError as exc:
        return result.stopped(TOOL, "precondition", str(exc))
    except github_mod.GitHubError as exc:
        return result.stopped(TOOL, "transient", f"GitHub を読めない: {exc}")


def main(argv: list[str]) -> int:
    return result.emit(_run(_parser().parse_args(argv)))
